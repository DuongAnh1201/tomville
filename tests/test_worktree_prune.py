"""Tests for #222: merged worktree detection, safe pruning, watch hints, doctor, and office dialog."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess

import pytest

from tomville import cli
from tomville.core import doctor, ville, watch, worktrees
from tomville.core.models import Card, CardChanged, Column
from tomville.core.settings import OfficeSettings, load_settings, settings_from_data
from tomville.tui.app import AttentionPanel as ClassicAttention, TomvilleApp
from tomville.tui.workspace import WorkspaceApp
from tomville.tui.workspace.panels import AttentionPanel as WorkspaceAttention
from tomville.tui.worktree_dialog import WorktreePruneDialog

FIXTURES = Path(__file__).parent / 'fixtures'


def git(root: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=root, text=True, capture_output=True, check=True).stdout.strip()


@dataclass
class RepoHarness:
    project: Path
    remote: Path
    merged_prs: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    offline: bool = False
    commands: list[list[str]] = field(default_factory=list)


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RepoHarness:
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'settings.toml'))
    project, remote = tmp_path / 'repo', tmp_path / 'remote.git'
    project.mkdir()
    git(project, 'init', '-b', 'main')
    git(project, 'config', 'user.name', 'Fixture')
    git(project, 'config', 'user.email', 'fixture@example.test')
    (project / '.gitignore').write_text('.tomville/\nnotes/\n')
    git(project, 'add', '.gitignore')
    git(project, 'commit', '-m', 'initial')
    git(project, 'init', '--bare', str(remote))
    git(project, 'remote', 'add', 'origin', str(remote))
    git(project, 'push', 'origin', 'main')
    ville.write_ville(project, {'board': {'source': 'github', 'repo': 'fixture/repo'},
                               'team': {'lead': 'claude'},
                               'agents': {'claude': {'kind': 'claude', 'place': 'here'},
                                          'agy1': {'kind': 'agy', 'place': 'worktree'}}})
    h = RepoHarness(project, remote)
    original = worktrees.run_command

    def fake_run(args: list[str], cwd: Path, *, timeout: float = 30) -> str:
        h.commands.append(args)
        if args[0] == 'git':
            assert '--force' not in args and '-f' not in args
            return original(args, cwd, timeout=timeout)
        if args[0] == 'gh':
            if h.offline:
                raise OSError('fixture GitHub offline')
            if args[1:3] == ['pr', 'list']:
                head = args[args.index('--head') + 1] if '--head' in args else ''
                return json.dumps(h.merged_prs.get(head, []))
        raise AssertionError(f'unexpected command: {args}')

    monkeypatch.setattr(worktrees, 'run_command', fake_run)
    return h


def add_squash_merged_worktree(h: RepoHarness, path: Path, branch: str, pr_number: int,
                               *, extra_commit: bool = False, dirty: bool = False) -> str:
    git(h.project, 'worktree', 'add', str(path), '-b', branch, 'origin/main')
    (path / f'{branch}.txt').write_text(f'work for {branch}\n')
    git(path, 'add', f'{branch}.txt')
    git(path, 'commit', '-m', f'feat: {branch}')
    head_oid = git(path, 'rev-parse', 'HEAD')
    # Squash-merge onto main and push origin/main so branch SHA is NOT an ancestor of origin/main.
    (h.project / f'{branch}-squashed.txt').write_text(f'squashed {branch}\n')
    git(h.project, 'add', f'{branch}-squashed.txt')
    git(h.project, 'commit', '-m', f'Squash PR #{pr_number} ({branch})')
    git(h.project, 'push', 'origin', 'main')
    h.merged_prs[branch] = [{
        'number': pr_number,
        'headRefName': branch,
        'headRefOid': head_oid,
        'mergedAt': '2026-12-22T12:00:00Z',
        'url': f'https://github.com/fixture/repo/pull/{pr_number}',
    }]
    if extra_commit:
        (path / f'{branch}-unpushed.txt').write_text('after merge\n')
        git(path, 'add', f'{branch}-unpushed.txt')
        git(path, 'commit', '-m', 'unpushed work after merge')
    if dirty:
        (path / 'uncommitted.txt').write_text('dirty work\n')
    return head_oid


def test_clean_squash_merged_worktree_offered_and_removed(harness: RepoHarness) -> None:
    wt = harness.project.parent / 'tomville-196'
    add_squash_merged_worktree(harness, wt, 'fix-196-worker-worktrees', 203)
    settings = load_settings(harness.project)

    dry = worktrees.prune_worktrees(harness.project, settings, dry_run=True)
    assert [r['action'] for r in dry['worktrees']] == ['would_remove']
    assert wt.exists()

    asked: list[str] = []
    declined = worktrees.prune_worktrees(harness.project, settings, confirm=lambda q: asked.append(q) or False)
    assert asked == ['Remove worktree ' + str(wt) + ' and branch fix-196-worker-worktrees (PR #203 merged)? [y/N]']
    assert declined['removed'] == [] and wt.exists()
    assert 'fix-196-worker-worktrees' in git(harness.project, 'branch')

    approved = worktrees.prune_worktrees(harness.project, settings, confirm=lambda q: True)
    assert approved['removed'] == [str(wt)]
    assert not wt.exists()
    assert 'fix-196-worker-worktrees' not in git(harness.project, 'branch')
    assert not any(cmd[:3] == ['git', 'worktree', 'remove'] and ('--force' in cmd or '-f' in cmd)
                   for cmd in harness.commands)


def test_protected_worktrees_never_removed_and_reasons_shown(
        harness: RepoHarness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    clean_wt = harness.project.parent / 'wt-clean'
    dirty_wt = harness.project.parent / 'wt-dirty'
    unpushed_wt = harness.project.parent / 'wt-unpushed'
    current_wt = harness.project.parent / 'wt-current'
    agent_wt = harness.project / '.tomville/worktrees/agy1'

    add_squash_merged_worktree(harness, clean_wt, 'br-clean', 101)
    add_squash_merged_worktree(harness, dirty_wt, 'br-dirty', 102, dirty=True)
    add_squash_merged_worktree(harness, unpushed_wt, 'br-unpushed', 103, extra_commit=True)
    add_squash_merged_worktree(harness, current_wt, 'br-current', 104)
    add_squash_merged_worktree(harness, agent_wt, 'br-agent', 105)

    monkeypatch.chdir(current_wt)
    assert cli.main(['worktree', 'prune', '--yes', '--json', '-C', str(harness.project)]) == 0
    result = json.loads(capsys.readouterr().out)

    assert result['removed'] == [str(clean_wt)]
    assert not clean_wt.exists()
    assert dirty_wt.exists() and unpushed_wt.exists() and current_wt.exists() and agent_wt.exists()

    by_path = {row['path']: row for row in result['worktrees']}
    assert 'uncommitted changes' in by_path[str(dirty_wt)]['reason']
    assert 'unpushed commits' in by_path[str(unpushed_wt)]['reason']
    assert 'current folder' in by_path[str(current_wt)]['reason']
    assert 'next issue' in by_path[str(agent_wt)]['reason']
    assert str(harness.project.resolve()) not in by_path


def test_offline_and_tasks_md_fallback_uses_origin_main_ancestry(harness: RepoHarness) -> None:
    wt = harness.project.parent / 'wt-merged'
    unmerged_wt = harness.project.parent / 'wt-unmerged'
    git(harness.project, 'worktree', 'add', str(wt), '-b', 'merged-ff', 'origin/main')
    (wt / 'done.txt').write_text('done\n')
    git(wt, 'add', 'done.txt')
    git(wt, 'commit', '-m', 'done')
    git(harness.project, 'merge', '--ff-only', 'merged-ff')
    git(harness.project, 'push', 'origin', 'main')

    git(harness.project, 'worktree', 'add', str(unmerged_wt), '-b', 'wip-local', 'origin/main')
    (unmerged_wt / 'wip.txt').write_text('wip\n')
    git(unmerged_wt, 'add', 'wip.txt')
    git(unmerged_wt, 'commit', '-m', 'wip')

    harness.offline = True
    found = worktrees.find_worktrees(harness.project, load_settings(harness.project))
    by_branch = {w.branch: w for w in found}
    assert by_branch['merged-ff'].merged and by_branch['merged-ff'].removable
    assert not by_branch['wip-local'].merged and not by_branch['wip-local'].removable

    tasks_settings = OfficeSettings(source='tasks-md')
    found_tasks = worktrees.find_worktrees(harness.project, tasks_settings)
    assert {w.branch for w in found_tasks if w.merged and w.removable} == {'merged-ff'}


def test_prune_setting_validation_and_config_set(harness: RepoHarness, capsys: pytest.CaptureFixture[str]) -> None:
    assert settings_from_data({}).worktrees_prune == 'ask'
    for value in ('ask', 'auto', 'never'):
        assert settings_from_data({'worktrees': {'prune': value}}).worktrees_prune == value
        assert cli.main(['-C', str(harness.project), 'config', 'set', 'worktrees.prune', value]) == 0
        capsys.readouterr()
        assert load_settings(harness.project).worktrees_prune == value
    with pytest.raises(ValueError, match='worktrees.prune'):
        settings_from_data({'worktrees': {'prune': 'always'}})


def test_watch_prints_hint_and_respects_prune_setting(harness: RepoHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = harness.project.parent / 'tomville-196'
    add_squash_merged_worktree(harness, wt, 'fix-196-worker-worktrees', 203)
    recorded = json.loads((FIXTURES / 'github_watch.json').read_text())
    scenarios = json.loads((FIXTURES / 'github_watch_changes.json').read_text())
    baseline_pr = deepcopy(scenarios['baseline_pr'])
    baseline_pr.update(number=203, headRefName='fix-196-worker-worktrees',
                       headRefOid=git(wt, 'rev-parse', 'HEAD'), state='OPEN')
    first = {'pr:203': watch.normalize(baseline_pr, 'pr', 'fixture/repo')}
    merged_pr = deepcopy(baseline_pr)
    merged_pr['state'] = 'MERGED'
    second = {'pr:203': watch.normalize(merged_pr, 'pr', 'fixture/repo')}

    # ask (default): watch returns merged PR + worktree hint line
    snapshots = iter([first, second])
    monkeypatch.setattr(watch, 'fetch', lambda *a: next(snapshots))
    found = watch.run(harness.project, OfficeSettings(repo='fixture/repo', check_seconds=10, worktrees_prune='ask'),
                      sleep=lambda s: None, clock=lambda: 0)
    lines = [watch.format_change(c) for c in found]
    assert f'Worktree {wt} is on merged branch fix-196-worker-worktrees: tmv worktree prune' in lines
    assert wt.exists()

    # never: no hint, worktree kept
    (harness.project / watch.STATE).unlink()
    snapshots = iter([first, second])
    found_never = watch.run(harness.project, OfficeSettings(repo='fixture/repo', check_seconds=10, worktrees_prune='never'),
                            sleep=lambda s: None, clock=lambda: 0)
    assert all(c['kind'] != 'worktree' for c in found_never)
    assert wt.exists()

    # auto: safe worktree removed automatically after merge
    (harness.project / watch.STATE).unlink()
    snapshots = iter([first, second])
    found_auto = watch.run(harness.project, OfficeSettings(repo='fixture/repo', check_seconds=10, worktrees_prune='auto'),
                           sleep=lambda s: None, clock=lambda: 0)
    assert any(c['kind'] == 'worktree' and c['action'] == 'pruned' for c in found_auto)
    assert not wt.exists()
    assert 'fix-196-worker-worktrees' not in git(harness.project, 'branch')


@pytest.mark.parametrize(('kind', 'panel_type'), [(TomvilleApp, ClassicAttention), (WorkspaceApp, WorkspaceAttention)])
def test_office_attention_dialog_removes_worktree_on_yes_in_both_uis(
        harness: RepoHarness, kind: type[TomvilleApp], panel_type: type[object]) -> None:
    wt = harness.project.parent / 'tomville-196'
    dirty_wt = harness.project.parent / 'tomville-dirty'
    add_squash_merged_worktree(harness, wt, 'fix-196-worker-worktrees', 203)
    add_squash_merged_worktree(harness, dirty_wt, 'fix-dirty', 204, dirty=True)
    settings = load_settings(harness.project)

    async def run() -> None:
        app = kind(project=harness.project, settings=settings, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            for _ in range(50):
                await pilot.pause(0.02)
                panel = app.query_one(panel_type)
                if getattr(panel, 'items', []):
                    break
            panel = app.query_one(panel_type)
            assert [item.reason for item in panel.items] == ['Merged: remove worktree tomville-196?']
            await pilot.press('enter')
            await pilot.pause()
            assert isinstance(app.screen, WorktreePruneDialog)
            await pilot.press('n')
            await pilot.pause()
            assert wt.exists() and panel.items == []
            # A subsequent merge event or refresh won't re-add dismissed item; reset dismissal to test yes.
            app._dismissed_worktrees.clear()
            app.handle_event(CardChanged(Card('#203', 'Merge 196', Column.DONE), Column.REVIEW))
            for _ in range(50):
                await pilot.pause(0.02)
                if getattr(panel, 'items', []):
                    break
            assert len(panel.items) == 1
            await pilot.press('enter')
            await pilot.pause()
            assert isinstance(app.screen, WorktreePruneDialog)
            await pilot.press('y')
            await pilot.pause()
            assert not wt.exists()
            assert dirty_wt.exists()
            assert 'fix-196-worker-worktrees' not in git(harness.project, 'branch')
            assert panel.items == []

    asyncio.run(run())


def test_office_auto_and_never_prune_settings(harness: RepoHarness) -> None:
    wt = harness.project.parent / 'tomville-auto'
    add_squash_merged_worktree(harness, wt, 'fix-auto', 205)

    async def run_never() -> None:
        app = TomvilleApp(project=harness.project, settings=OfficeSettings(repo='fixture/repo', worktrees_prune='never'), live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            assert app.query_one(ClassicAttention).items == []
            assert wt.exists()

    asyncio.run(run_never())

    async def run_auto() -> None:
        app = TomvilleApp(project=harness.project, settings=OfficeSettings(repo='fixture/repo', worktrees_prune='auto'), live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            for _ in range(50):
                await pilot.pause(0.02)
                if not wt.exists():
                    break
            assert not wt.exists()
            assert app.query_one(ClassicAttention).items == []

    asyncio.run(run_auto())


def test_doctor_reports_merged_worktrees_and_rules_include_prune(
        harness: RepoHarness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    wt = harness.project.parent / 'tomville-196'
    add_squash_merged_worktree(harness, wt, 'fix-196-worker-worktrees', 203)
    monkeypatch.setenv('HERDR_ENV', '1')

    async def agents() -> list[object]:
        return []

    monkeypatch.setattr(doctor, 'agent_list', agents)
    monkeypatch.setattr(doctor.shutil, 'which', lambda name: '/fixture/herdr' if name == 'herdr' else None)
    monkeypatch.setattr(doctor, 'run_command', lambda args, project, **kw: 'herdr 0.9.5' if '--version' in args else '[]')
    monkeypatch.setattr(doctor.EventReader, 'update_board', lambda self: [])
    monkeypatch.setattr(cli, 'dependency_checks', lambda: [])

    assert cli.main(['doctor', '--json', '-C', str(harness.project)]) == 0
    report = json.loads(capsys.readouterr().out)
    check = next(row for row in report['checks'] if row['name'] == 'Merged worktrees')
    assert not check['ok'] and not check['required'] and report['problems'] == 0
    assert 'tmv worktree prune' in check['fix']
    assert 'fix-196-worker-worktrees' in check['detail']

    rules = ville.rules_text(load_settings(harness.project))
    assert 'tmv worktree prune --dry-run' in rules
    assert 'prune = "auto"' in rules
