"""Team deletion Check: real temporary Git checkouts, recorded herdr and offline gh."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tarfile

import pytest

from test_agent_removal import Harness, git, h  # reuse the removal fixture's recorded services
from tomville import cli
from tomville.core import agent_removal, ignore, leads, team, team_delete as deletion, ville
from tomville.core.settings import load_settings, read_toml


@pytest.fixture
def clean(h: Harness, monkeypatch: pytest.MonkeyPatch) -> Harness:
    monkeypatch.setattr(deletion, 'run_command', agent_removal.run_command)
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(h.project.parent / 'claude-config'))
    monkeypatch.setenv('CODEX_HOME', str(h.project.parent / 'codex-config'))
    # Disable background git housekeeping so auto-gc/maintenance cannot race with snapshot().
    git(h.project, 'config', 'maintenance.auto', 'false')
    git(h.project, 'config', 'gc.auto', '0')
    # The Check requires two worker worktrees, not just the removal fixture's one.
    git(h.project, 'worktree', 'add', str(team.worktree_path(h.project, 'w1')), '-b', 'w1')
    git(h.project, 'push', 'origin', 'w1')
    data = read_toml(ville.ville_path(h.project))
    data['name'] = 'Fixture Ville'
    ville.write_ville(h.project, data)
    (h.project / '.gitignore').write_text('manual-ignore\n')
    ignore.install(h.project)
    (h.project / 'CLAUDE.md').write_text('@AGENTS.md\n')
    (h.project / 'notes/plan.md').write_bytes(b'private notes\x00unchanged\r\n')
    (h.project / '.tomville/doc-versions').mkdir()
    (h.project / '.tomville/doc-versions/notes-history').write_text('saved edit history')
    user = Path.home() / '.config/tomville/settings.toml'
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('# user settings stay\n')
    for path in (ville.claude_settings_path(), ville.codex_hooks_path()):
        ville.install_hook(path, 'codex' if path.name == 'hooks.json' else 'claude')
        deletion.register_hooks(h.project, path)
    leads.register(h.project, 'claude-pane')
    return h


def _is_git_housekeeping(rel: Path) -> bool:
    """Exclude git's internal object store and lock files from project snapshots."""
    parts = rel.parts
    if not parts or parts[0] != '.git':
        return False
    return parts[:2] == ('.git', 'objects') or rel.suffix == '.lock'


def hashes(root: Path) -> dict[str, str]:
    return {
        str(rel): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob('*')
        if not _is_git_housekeeping(rel := p.relative_to(root)) and p.is_file()
    }


def snapshot(h: Harness) -> tuple[dict[str, str], list[dict[str, object]], list[dict[str, object]]]:
    return hashes(h.project), deepcopy(h.live), deepcopy(h.panes)


def run(h: Harness, name: str = 'Fixture Ville', **kwargs: object) -> int:
    return deletion.delete(h.project, terminal=True, ask_name=lambda _: name,
                           confirm_hooks=lambda _: False, **kwargs)


def test_scratch_check_backup_notes_branches_and_fresh_ville(
        clean: Harness, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    root = clean.project
    before = hashes(root / 'notes')
    old_rules = (root / 'AGENTS.md').read_bytes()
    user = Path.home() / '.config/tomville/settings.toml'
    user_bytes = user.read_bytes()
    assert run(clean) == 0
    text = capsys.readouterr().out
    assert 'backup:' in text and 'tmv new' in text
    assert 'worktrees/w1/.git' in text and 'worktrees/w2/.git' in text
    assert not (root / '.tomville').exists()
    assert hashes(root / 'notes') == before
    assert (root / 'AGENTS.md').read_text() == 'Hand-written rules stay.\n\n'
    assert not (root / 'CLAUDE.md').exists()
    assert user.read_bytes() == user_bytes
    assert '/.tomville/' not in (root / '.gitignore').read_text()
    assert 'manual-ignore' in (root / '.gitignore').read_text()
    assert git(root, 'check-ignore', '--no-index', 'notes/timeline/history.md') == 'notes/timeline/history.md'
    for branch in ('main', 'w1', 'w2'):
        git(root, 'show-ref', '--verify', f'refs/heads/{branch}')
    assert len(git(root, 'worktree', 'list', '--porcelain').split('worktree ')) == 2
    archives = list((Path.home() / '.config/tomville/backups').glob('Fixture_Ville-*.tar.gz'))
    assert len(archives) == 1 and archives[0].stat().st_mode & 0o777 == 0o600
    with tarfile.open(archives[0]) as archive:
        assert archive.extractfile('.tomville/doc-versions/notes-history').read() == b'saved edit history'
        assert '.tomville/worktrees/w2/.git' in archive.getnames()
    assert leads.read() == {}
    assert not any(c[:2] == ['gh', 'label'] for c in clean.commands)
    assert ville.RULES_START in old_rules.decode()
    # Exercise the actual wizard entry point to start fresh, without network or live startup.
    original = ville.ask_answers
    def answers(project: Path, name: str | None, ask: ville.Ask) -> ville.Answers:
        result = original(project, name, ask)
        result.source = 'tasks-md'
        return result
    monkeypatch.setattr(ville, 'ask_answers', answers)
    assert cli.main(['new', '--yes', '-C', str(root)]) == 0
    assert ville.has_ville(root)
    assert hashes(root / 'notes') == before


@pytest.mark.parametrize('stream', ['stdin', 'stdout'])
def test_no_terminal_even_with_yes(clean: Harness, monkeypatch: pytest.MonkeyPatch, stream: str) -> None:
    before = snapshot(clean)
    monkeypatch.setattr(cli.sys.stdin, 'isatty', lambda: stream != 'stdin')
    monkeypatch.setattr(cli.sys.stdout, 'isatty', lambda: stream != 'stdout')
    with pytest.raises(SystemExit) as exc:
        cli.main(['team', 'delete', '--yes', '-C', str(clean.project)])
    assert exc.value.code == 2
    assert snapshot(clean) == before


@pytest.mark.parametrize('caller', ['claude-pane', 'w1-pane', 'w2-pane'])
def test_every_recorded_agent_is_refused(clean: Harness, monkeypatch: pytest.MonkeyPatch, caller: str) -> None:
    before = snapshot(clean)
    monkeypatch.setenv('HERDR_PANE_ID', caller)
    with pytest.raises(ValueError, match='human only'):
        run(clean)
    assert snapshot(clean) == before


def test_wrong_name_changes_nothing(clean: Harness) -> None:
    before = snapshot(clean)
    assert run(clean, 'wrong') == 0
    assert snapshot(clean) == before
    assert not (Path.home() / '.config/tomville/backups').exists()


@pytest.mark.parametrize('status', ['doing', 'review'])
def test_active_issues_refused_todo_allowed(clean: Harness, status: str) -> None:
    before = snapshot(clean)
    clean.issues = [{'number': 42, 'title': 'unfinished task', 'labels': [{'name': 'status:' + status}]}]
    with pytest.raises(ValueError, match='open issue #42'):
        run(clean)
    assert snapshot(clean) == before
    clean.issues[0]['labels'] = [{'name': 'status:todo'}]
    assert run(clean) == 0


@pytest.mark.parametrize('job', ['working', 'blocked', 'dirty', 'unpublished', 'pr', 'github', 'herdr'])
def test_job_checks_fail_closed(clean: Harness, job: str) -> None:
    if job in ('working', 'blocked'):
        clean.live[1]['agent_status'] = job
    elif job == 'dirty':
        (team.worktree_path(clean.project, 'w1') / 'unfinished').write_text('work')
    elif job == 'unpublished':
        git(team.worktree_path(clean.project, 'w1'), 'commit', '--allow-empty', '-m', 'not pushed')
    elif job == 'pr':
        clean.prs = [{'number': 8, 'title': 'PR', 'headRefName': 'w1', 'labels': []}]
    else:
        clean.offline = job
    before = snapshot(clean)
    with pytest.raises((ValueError, OSError)):
        run(clean)
    assert snapshot(clean) == before


def test_confirmed_stopped_server_still_deletes(clean: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    clean.offline = 'herdr'
    monkeypatch.setattr(team, 'server_stopped', lambda _: True)
    assert run(clean) == 0


def test_backup_failure_prevents_stopping_or_deleting(clean: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    before = snapshot(clean)
    def fail(project: Path, name: str) -> Path:
        raise OSError('fixture backup disk full')
    monkeypatch.setattr(deletion, 'backup', fail)
    with pytest.raises(OSError, match='disk full'):
        run(clean)
    assert snapshot(clean) == before


def test_stop_failure_reports_remaining_and_keeps_state(clean: Harness, monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    notes = hashes(clean.project / 'notes')
    original = team.herdr
    def herdr(project: Path, *args: str, timeout: float = 30) -> dict[str, object]:
        if args[:2] == ('agent', 'prompt'):
            raise OSError('fixture stop failure')
        return original(project, *args, timeout=timeout)
    monkeypatch.setattr(team, 'herdr', herdr)
    assert run(clean) == 1
    assert ville.has_ville(clean.project)
    assert team.worktree_path(clean.project, 'w1').exists()
    assert hashes(clean.project / 'notes') == notes
    assert 'remaining: stop team and apps, remove worktrees' in capsys.readouterr().out


def test_changes_during_confirmation_refused(clean: Harness) -> None:
    def answer(_: str) -> str:
        clean.issues = [{'number': 9, 'title': 'new job', 'labels': [{'name': 'status:doing'}]}]
        return 'Fixture Ville'
    with pytest.raises(ValueError, match='new job'):
        deletion.delete(clean.project, terminal=True, ask_name=answer, confirm_hooks=lambda _: False)
    assert not (Path.home() / '.config/tomville/backups').exists()


def test_other_villes_same_names_are_untouched(clean: Harness) -> None:
    other = deepcopy(clean.live[0])
    other.update(pane_id='other-pane', terminal_id='other-terminal', cwd='/another/ville', agent_status='working')
    clean.live.append(other)
    clean.panes.append(deepcopy(other))
    assert run(clean) == 0
    assert clean.live == [other]
    assert not any(c[:3] == ['herdr', 'agent', 'prompt'] and c[3] == 'other-pane' for c in clean.commands)


def test_shared_hooks_registry_includes_dormant_villes(clean: Harness) -> None:
    other = clean.project.parent / 'dormant'
    other.mkdir()
    ville.write_ville(other, {'team': {'lead': 'claude'}, 'agents': {'claude': {'kind': 'claude', 'place': 'here'}}})
    paths = [ville.claude_settings_path(), ville.codex_hooks_path()]
    before = {p: p.read_bytes() for p in paths}
    for path in paths:
        deletion.register_hooks(other, path)
    asked = []
    assert deletion.delete(clean.project, terminal=True, ask_name=lambda _: 'Fixture Ville',
                           confirm_hooks=lambda q: asked.append(q) or True) == 0
    assert not asked and {p: p.read_bytes() for p in paths} == before


def test_last_ville_hook_prompt_removes_only_exact_tomville_commands(clean: Harness) -> None:
    path = ville.codex_hooks_path()
    data = json.loads(path.read_text())
    custom = {'type': 'command', 'command': 'echo tmv hook stop'}
    data['hooks']['Stop'][0]['hooks'].append(custom)
    data['unrelated'] = 'keep me'
    path.write_text(json.dumps(data))
    config = path.parent / 'config.toml'
    config.write_text('trust stays byte for byte')
    asked = []
    assert deletion.delete(clean.project, terminal=True, ask_name=lambda _: 'Fixture Ville',
                           confirm_hooks=lambda q: asked.append(q) or True) == 0
    result = json.loads(path.read_text())
    assert result['hooks']['Stop'][0]['hooks'] == [custom]
    assert result['unrelated'] == 'keep me'
    assert config.read_text() == 'trust stays byte for byte'
    assert len(asked) == 2


@pytest.mark.parametrize('target', ['.tomville', 'AGENTS.md', '.gitignore'])
def test_symlink_targets_cannot_change_notes(clean: Harness, target: str) -> None:
    root = clean.project
    notes = hashes(root / 'notes')
    path = root / target
    if path.is_dir():
        # A symlink root must be refused before walking anything underneath it.
        path.rename(root / 'notes/saved-state')
        path.symlink_to(root / 'notes/saved-state', target_is_directory=True)
        notes = hashes(root / 'notes')
    else:
        path.unlink()
        path.symlink_to(root / 'notes/plan.md')
    with pytest.raises((ValueError, UnicodeDecodeError)):
        run(clean)
    assert hashes(root / 'notes') == notes


def test_notes_alias_into_state_refused(clean: Harness) -> None:
    (clean.project / 'notes/edit-history').symlink_to(clean.project / '.tomville/doc-versions/notes-history')
    with pytest.raises(ValueError, match='links to a deletion target'):
        run(clean)


def test_backup_collision_keeps_both_archives(clean: Harness) -> None:
    first = deletion.backup(clean.project, 'Fixture Ville')
    before = first.read_bytes()
    second = deletion.backup(clean.project, 'Fixture Ville')
    assert first != second and first.read_bytes() == before


def test_cli_yes_still_asks_for_exact_name(clean: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    before = snapshot(clean)
    monkeypatch.setattr(cli.sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr(cli.sys.stdout, 'isatty', lambda: True)
    questions: list[str] = []
    def answer(question: str) -> str:
        questions.append(question)
        return 'wrong'
    monkeypatch.setattr('builtins.input', answer)
    assert cli.main(['team', 'delete', '--yes', '-C', str(clean.project)]) == 0
    assert len(questions) == 1 and 'Fixture Ville' in questions[0]
    assert snapshot(clean) == before


def test_token_and_registry_cleanup_are_scoped(clean: Harness) -> None:
    data = read_toml(ville.ville_path(clean.project))
    data['telegram']['id'] = 'fixture_id'
    ville.write_ville(clean.project, data)
    folder = Path.home() / '.config/tomville/telegram'
    folder.mkdir(parents=True)
    (folder / 'fixture_id.toml').write_text('our token')
    (folder / 'other_id.toml').write_text('another token')
    other = clean.project.parent / 'other-ville'
    other.mkdir()
    leads.register(other, 'other-pane')
    assert run(clean) == 0
    assert not (folder / 'fixture_id.toml').exists()
    assert (folder / 'other_id.toml').read_text() == 'another token'
    assert leads.read() == {'other-pane': str(other.resolve())}


def test_optional_agent_labels_only(clean: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    original = deletion.run_command
    deleted: list[str] = []
    def command(args: list[str], root: Path, *, timeout: float = 30) -> str:
        if args[:3] == ['gh', 'label', 'list']:
            return json.dumps([{'name': 'agent:w1'}, {'name': 'agent:old'}, {'name': 'status:todo'}, {'name': 'bug'}])
        if args[:3] == ['gh', 'label', 'delete']:
            deleted.append(args[3])
            return ''
        return original(args, root, timeout=timeout)
    monkeypatch.setattr(deletion, 'run_command', command)
    assert run(clean, delete_labels=True) == 0
    assert deleted == ['agent:w1', 'agent:old']


def test_worktree_remove_failure_stops_before_state_deletion(clean: Harness, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    before = hashes(clean.project / 'notes')
    original = deletion.run_command
    def command(args: list[str], root: Path, *, timeout: float = 30) -> str:
        if args[:3] == ['git', 'worktree', 'remove']:
            raise OSError('fixture worktree failure')
        return original(args, root, timeout=timeout)
    monkeypatch.setattr(deletion, 'run_command', command)
    assert run(clean) == 1
    assert not clean.live
    assert ville.has_ville(clean.project)
    assert hashes(clean.project / 'notes') == before
    assert 'remaining: remove worktrees, delete .tomville' in capsys.readouterr().out


def test_unconfigured_state_agent_refused(clean: Harness) -> None:
    state = team.load_state(clean.project)
    state['agents']['forgotten'] = {'pane': 'forgotten-pane'}
    team.save_state(clean.project, state)
    with pytest.raises(ValueError, match='unconfigured agents'):
        run(clean)


def test_shared_hooks_from_legacy_lead_registry_are_kept(clean: Harness) -> None:
    other = clean.project.parent / 'legacy'
    other.mkdir()
    ville.write_ville(other, {'team': {'lead': 'claude'}})
    leads.register(other, 'legacy-lead-pane')
    asked: list[str] = []
    assert deletion.delete(clean.project, terminal=True, ask_name=lambda _: 'Fixture Ville',
                           confirm_hooks=lambda q: asked.append(q) or True) == 0
    assert not asked


def test_generated_blocks_removed_manual_claude_text_kept(clean: Harness) -> None:
    path = clean.project / 'CLAUDE.md'
    path.write_bytes(b'My manual instructions\r\n<!-- tomville:start -->\r\nGenerated\r\n<!-- tomville:end -->\r\n@AGENTS.md\r\n')
    assert run(clean) == 0
    assert path.read_bytes() == b'My manual instructions\r\n@AGENTS.md\r\n'


def test_custom_hook_file_registered_at_setup_is_cleaned(clean: Harness) -> None:
    custom = clean.project.parent / 'custom-cli/settings.json'
    ville.install_hook(custom)
    deletion.register_hooks(clean.project, custom)
    assert deletion.delete(clean.project, terminal=True, ask_name=lambda _: 'Fixture Ville',
                           confirm_hooks=lambda _: True) == 0
    assert not any(entry for entries in json.loads(custom.read_text())['hooks'].values() for entry in entries)


def test_probe_hooks_removed_only_when_command_is_tomvilles(clean: Harness) -> None:
    path = ville.codex_hooks_path()
    data = json.loads(path.read_text())
    probe = 'tmv hook probe-record --probe-project /tmp/old --probe-marker tomville-probe-record-only'
    other = {'type': 'command', 'command': 'echo tomville-probe-record-only'}
    data['hooks']['Stop'][0]['hooks'] += [{'type': 'command', 'command': probe}, other]
    path.write_text(json.dumps(data))
    assert deletion.delete(clean.project, terminal=True, ask_name=lambda _: 'Fixture Ville',
                           confirm_hooks=lambda _: True) == 0
    assert json.loads(path.read_text())['hooks']['Stop'][0]['hooks'] == [other]



def test_notes_directory_alias_of_config_is_refused(clean: Harness) -> None:
    (clean.project / 'notes/config-alias').symlink_to(ville.codex_hooks_path().parent, target_is_directory=True)
    with pytest.raises(ValueError, match='links to a deletion target'):
        run(clean)



def test_display_metadata_changes_during_confirmation_allow_delete(clean: Harness) -> None:
    before = hashes(clean.project / 'notes')
    def answer(_: str) -> str:
        for agent in clean.live:
            agent['revision'] = int(agent.get('revision', 0)) + 1
            agent['focused'] = not agent.get('focused', False)
            agent['terminal_title'] = 'A refreshed title'
        return 'Fixture Ville'
    assert deletion.delete(clean.project, terminal=True, ask_name=answer, confirm_hooks=lambda _: False) == 0
    assert not ville.has_ville(clean.project)
    assert hashes(clean.project / 'notes') == before


def test_agent_becoming_working_during_confirmation_refuses_delete(clean: Harness) -> None:
    before = hashes(clean.project)
    def answer(_: str) -> str:
        clean.live[1]['agent_status'] = 'working'
        return 'Fixture Ville'
    with pytest.raises(ValueError, match='herdr reports working'):
        deletion.delete(clean.project, terminal=True, ask_name=answer, confirm_hooks=lambda _: False)
    assert hashes(clean.project) == before
    assert not (Path.home() / '.config/tomville/backups').exists()
    assert not any(c[:3] in (['herdr', 'agent', 'prompt'], ['herdr', 'pane', 'close']) for c in clean.commands)
