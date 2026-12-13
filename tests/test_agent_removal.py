"""Removal guards with real Git worktrees and replayed/offline service boundaries."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess

import pytest

from tomville import cli
from tomville.core import agent_removal as removal, messages, team, ville
from tomville.core.settings import load_settings, read_toml

FIXTURES = Path(__file__).parent / 'fixtures'


def git(root: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=root, text=True, capture_output=True, check=True).stdout.strip()


@dataclass
class Harness:
    project: Path
    remote: Path
    live: list[dict[str, object]]
    panes: list[dict[str, object]]
    issues: list[dict[str, object]] = field(default_factory=list)
    prs: list[dict[str, object]] = field(default_factory=list)
    commands: list[list[str]] = field(default_factory=list)
    offline: str = ''
    status: str = 'fixture herdr status unavailable'  # what `herdr status server` fails with


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'settings.toml'))
    monkeypatch.delenv('HERDR_ENV', raising=False)
    monkeypatch.delenv('HERDR_PANE_ID', raising=False)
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
    path = team.worktree_path(project, 'w2')
    git(project, 'worktree', 'add', str(path), '-b', 'w2')
    git(project, 'push', 'origin', 'main', 'w2')
    ville.write_ville(project, {'team': {'lead': 'claude'}, 'board': {'source': 'github', 'repo': 'fixture/repo'},
                               'agents': {'claude': {'kind': 'claude', 'place': 'here'},
                                          'w1': {'kind': 'codex', 'place': 'worktree'},
                                          'w2': {'kind': 'codex', 'place': 'worktree'}},
                               'pets': {'w1': {'sprite': 'cat'}, 'w2': {'sprite': 'dog'}},
                               'clis': {'codex': {'start_args': ['--fixture']}},
                               'telegram': {'from': ['claude', 'w1', 'w2']}})
    (project / 'AGENTS.md').write_text('Hand-written rules stay.\n')
    ville.install_rules(project, load_settings(project))
    (project / 'notes/timeline').mkdir(parents=True)
    (project / 'notes/timeline/history.md').write_text('keep history\n')
    (project / '.tomville/messages.jsonl').write_text('keep messages\n')
    fixture = json.loads((FIXTURES / 'herdr_named_agents.json').read_text())['result']['agents']
    live = []
    records = {}
    for name, kind in [('claude', 'claude'), ('w1', 'codex'), ('w2', 'codex')]:
        agent = deepcopy(fixture[0 if kind == 'claude' else 1])
        agent.update(name=name, agent=kind, agent_status='idle', pane_id=name + '-pane', terminal_id=name + '-terminal',
                     cwd=str(path if name == 'w2' else project))
        live.append(agent)
        records[name] = {'pane': name + '-pane', 'terminal': name + '-terminal', 'kind': kind, 'place': 'here' if name == 'claude' else 'worktree'}
    team.save_state(project, {'agents': records, 'lead_pane': 'claude-pane', 'lead_terminal': 'claude-terminal',
                              'lead_kind': 'claude', 'lead_spec': 'claude'})
    harness = Harness(project, remote, live, deepcopy(live))
    original = removal.run_command

    def command(args: list[str], root: Path, *, timeout: float = 30) -> str:
        harness.commands.append(args)
        if args[0] == 'git':
            return original(args, root, timeout=timeout)
        assert args[0] == 'gh'
        if harness.offline == 'github':
            raise OSError('fixture GitHub unavailable')
        if args[1:3] == ['issue', 'list']:
            assert '--state' in args and args[args.index('--state') + 1] == 'open'
            return json.dumps(harness.issues)
        if args[1:3] == ['pr', 'list']:
            return json.dumps(harness.prs)
        if args[1] == 'api':
            sha = args[2].rsplit('/', 1)[-1]
            published = subprocess.run(['git', '--git-dir', str(remote), 'cat-file', '-e', sha + '^{commit}'], capture_output=True)
            if published.returncode:
                raise OSError('fixture commit not on GitHub (HTTP 422)')
            return json.dumps({'sha': sha})
        if args[1:3] == ['label', 'delete']:
            return ''
        pytest.fail(f'unexpected command: {args}')

    def herdr(root: Path, *args: str, timeout: float = 30) -> dict[str, object]:
        harness.commands.append(['herdr', *args])
        if harness.offline == 'herdr':
            raise OSError('fixture herdr unavailable')
        if args == ('agent', 'list'):
            return {'agents': deepcopy(harness.live)}
        if args == ('pane', 'list'):
            return {'panes': deepcopy(harness.panes)}
        if args[:2] in (('agent', 'prompt'), ('agent', 'send-keys')):
            pane = args[2]
            harness.live[:] = [a for a in harness.live if a['pane_id'] != pane]
            for p in harness.panes:
                if p['pane_id'] == pane:
                    p.pop('agent', None)
                    p.pop('agent_session', None)
            return {}
        if args[:2] == ('pane', 'process-info'):
            return json.loads((FIXTURES / 'herdr_shell_process.json').read_text())['result']
        if args[:2] == ('pane', 'close'):
            harness.panes[:] = [p for p in harness.panes if p['pane_id'] != args[2]]
            return {}
        pytest.fail(f'unexpected herdr command: {args}')

    def status(args: list[str], root: Path, *, timeout: float = 30) -> str:
        harness.commands.append(args)
        if args[1:3] == ['status', 'server']:
            raise OSError('herdr status server: ' + harness.status)
        pytest.fail(f'unexpected command: {args}')

    monkeypatch.setattr(removal, 'run_command', command)
    monkeypatch.setattr(team, 'herdr', herdr)
    monkeypatch.setattr(team, 'run_command', status)
    return harness


def preserved(root: Path) -> dict[str, bytes]:
    return {name: (root / name).read_bytes() for name in ['.tomville/ville.toml', '.tomville/team.json', 'AGENTS.md',
                                                        '.tomville/messages.jsonl', 'notes/timeline/history.md']}


def test_clean_removal_cli_keeps_branches_notes_hooks_and_profiles(h: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    root = h.project
    keep = preserved(root)
    hooks = root / 'shared-hooks.json'
    hooks.write_text('unrelated shared hook config')
    assert cli.main(['remove', 'w2', '--yes', '-C', str(root)]) == 0
    text = capsys.readouterr().out
    assert 'agent: stopped' in text and 'worktree: removed' in text and 'branches kept' in text
    assert not team.worktree_path(root, 'w2').exists()
    git(root, 'show-ref', '--verify', 'refs/heads/w2')
    data = read_toml(ville.ville_path(root))
    assert 'w2' not in data['agents'] and 'w2' not in data['pets'] and 'w2' not in data['telegram']['from']
    assert data['clis']['codex']['start_args'] == ['--fixture']
    assert 'w2' not in team.load_state(root)['agents']
    assert '| w2 |' not in (root / 'AGENTS.md').read_text() and 'Hand-written rules stay.' in (root / 'AGENTS.md').read_text()
    for name in ['.tomville/messages.jsonl', 'notes/timeline/history.md']:
        assert (root / name).read_bytes() == keep[name]
    assert hooks.read_text() == 'unrelated shared hook config'
    assert not any(cmd[1:3] == ['label', 'delete'] or '--force' in cmd for cmd in h.commands)
    with pytest.raises(SystemExit) as error:
        cli.main(['remove', 'w2', '--yes', '-C', str(root)])
    assert error.value.code == 2 and "isn't in the ville" in capsys.readouterr().err


def test_all_jobs_are_listed_and_nothing_changes(h: Harness) -> None:
    fixture = json.loads((FIXTURES / 'github_watch.json').read_text())
    h.issues = [fixture['issues'][0]]
    h.prs = deepcopy(json.loads((FIXTURES / 'agent_remove_prs.json').read_text()))
    h.prs[0]['headRefName'] = 'w2'
    for agent in h.live:
        if agent['name'] == 'w2':
            agent['agent_status'] = 'blocked'
    path = team.worktree_path(h.project, 'w2')
    (path / 'local.txt').write_text('local only')
    git(path, 'add', 'local.txt')
    git(path, 'commit', '-m', 'not published')
    (path / 'dirty.txt').write_text('unfinished')
    before = preserved(h.project)
    with pytest.raises(ValueError) as error:
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    for expected in ['open issue #', 'open PR #', 'herdr reports blocked', 'uncommitted changes', 'unpublished']:
        assert expected in str(error.value)
    assert preserved(h.project) == before and path.exists()
    assert not any(cmd[1:3] in (['pane', 'close'], ['agent', 'prompt'], ['worktree', 'remove']) for cmd in h.commands)


@pytest.mark.parametrize('status', ['working', 'blocked', 'unknown'])
def test_busy_or_unreadable_status_refused(h: Harness, status: str) -> None:
    next(a for a in h.live if a['name'] == 'w2')['agent_status'] = status
    before = preserved(h.project)
    with pytest.raises(ValueError, match='herdr'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before


@pytest.mark.parametrize('service', ['github', 'herdr'])
def test_offline_refuses_even_with_yes(h: Harness, service: str) -> None:
    h.offline = service
    before = preserved(h.project)
    with pytest.raises(ValueError, match='cannot check'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before and team.worktree_path(h.project, 'w2').exists()


def test_herdr_clearly_stopped_removes_worktree_and_settings(h: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    """After `tmv down` quit herdr nothing can run or be busy: no pane to stop, the rest as usual (#242)."""
    h.offline = 'herdr'
    h.status = (FIXTURES / 'herdr_status_server_stopped.txt').read_text().strip()
    assert cli.main(['remove', 'w2', '--yes', '-C', str(h.project)]) == 0
    text = capsys.readouterr().out
    assert 'agent: not running (herdr is not running)' in text and 'worktree: removed' in text
    assert not team.worktree_path(h.project, 'w2').exists()
    git(h.project, 'show-ref', '--verify', 'refs/heads/w2')
    assert 'w2' not in read_toml(ville.ville_path(h.project))['agents']
    assert 'w2' not in team.load_state(h.project)['agents']
    assert not any(cmd[:1] == ['herdr'] and cmd[1:3] not in (['agent', 'list'], ['pane', 'list'], ['status', 'server'])
                   for cmd in h.commands)


@pytest.mark.parametrize('reply', ['herdr server is not running or cannot be reached at /tmp/herdr.sock',
                                   'permission denied', 'fixture herdr status unavailable'])
def test_other_herdr_errors_still_refuse_removal(h: Harness, reply: str) -> None:
    h.offline = 'herdr'
    h.status = reply
    before = preserved(h.project)
    with pytest.raises(ValueError, match='cannot check herdr/team ownership'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before and team.worktree_path(h.project, 'w2').exists()


def test_no_keeps_everything_and_confirmation_rechecks_jobs(h: Harness) -> None:
    before = preserved(h.project)

    def no(name: str) -> bool:
        return False

    assert removal.remove(h.project, load_settings(h.project), 'w2', confirm=no) == 0
    assert preserved(h.project) == before and team.worktree_path(h.project, 'w2').exists()

    def changed(name: str) -> bool:
        (team.worktree_path(h.project, name) / 'changed.txt').write_text('changed while answering')
        return True

    with pytest.raises(ValueError, match='uncommitted changes'):
        removal.remove(h.project, load_settings(h.project), 'w2', confirm=changed)
    assert preserved(h.project) == before
    assert not any(cmd[1:3] == ['agent', 'prompt'] for cmd in h.commands)


@pytest.mark.parametrize('caller', ['w1', 'secretary'])
def test_worker_or_secretary_cannot_remove(h: Harness, monkeypatch: pytest.MonkeyPatch, caller: str) -> None:
    if caller == 'secretary':
        data = read_toml(ville.ville_path(h.project))
        data['agents']['w1']['role'] = 'secretary'
        ville.write_ville(h.project, data)
    monkeypatch.setenv('HERDR_PANE_ID', 'w1-pane')
    before = preserved(h.project)
    with pytest.raises(ValueError, match='only the lead pane or a human'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before


def test_current_lead_refused_then_old_lead_removable_after_handoff(h: Harness) -> None:
    before = preserved(h.project)
    with pytest.raises(ValueError, match='claude is the lead; give the lead role to another agent first'):
        removal.remove(h.project, load_settings(h.project), 'claude', yes=True)
    assert preserved(h.project) == before
    data = read_toml(ville.ville_path(h.project))
    data['team']['lead'] = 'w1'
    ville.write_ville(h.project, data)
    assert removal.remove(h.project, load_settings(h.project), 'claude', yes=True) == 0
    assert 'claude' not in load_settings(h.project).agents
    assert load_settings(h.project).lead == 'w1'
    assert git(h.project, 'branch', '--show-current') == 'main'


def test_label_deletion_and_lead_caller_suppresses_notice(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setenv('HERDR_PANE_ID', 'claude-pane')

    def forbidden(root: Path, to: str, text: str, **kwargs: object) -> str:
        pytest.fail('caller lead must not be notified')

    monkeypatch.setattr(messages, 'send', forbidden)
    assert removal.remove(h.project, load_settings(h.project), 'w2', yes=True, delete_label=True) == 0
    assert any(cmd[1:4] == ['label', 'delete', 'agent:w2'] for cmd in h.commands)


def test_human_notice_targets_own_recorded_lead(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setenv('HERDR_PANE_ID', 'human-shell')
    notices: list[tuple[str, str, str]] = []

    def send(root: Path, to: str, text: str, *, target: str, process_timeout: int) -> str:
        notices.append((to, text, target))
        return ''

    monkeypatch.setattr(messages, 'send', send)
    assert removal.remove(h.project, load_settings(h.project), 'w2', yes=True) == 0
    assert notices == [('claude', 'w2 left the team.', 'claude-pane')]


def test_open_pr_on_previous_worktree_branch_refuses(h: Harness) -> None:
    path = team.worktree_path(h.project, 'w2')
    git(path, 'switch', '-c', 'earlier-issue')
    git(path, 'switch', '-c', 'current-issue')
    h.prs = deepcopy(json.loads((FIXTURES / 'agent_remove_prs.json').read_text()))
    h.prs[0]['headRefName'] = 'earlier-issue'
    before = preserved(h.project)
    with pytest.raises(ValueError, match='earlier-issue'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before


def test_assignment_issue_cli_refuses_w1(h: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    h.issues = [json.loads((FIXTURES / 'github_watch.json').read_text())['issues'][0]]
    before = preserved(h.project)
    with pytest.raises(SystemExit) as error:
        cli.main(['remove', 'w1', '--yes', '-C', str(h.project)])
    assert error.value.code == 2 and 'open issue #' in capsys.readouterr().err
    assert preserved(h.project) == before


def test_pipeline_and_noninteractive_confirmation_refuse(h: Harness) -> None:
    data = read_toml(ville.ville_path(h.project))
    data['team']['shape'] = 'pipeline'
    data['team']['stages'] = ['w2']
    ville.write_ville(h.project, data)
    before = preserved(h.project)
    with pytest.raises(ValueError, match='#212'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before
    data['team']['shape'] = 'lead'
    data['team'].pop('stages')
    ville.write_ville(h.project, data)
    before = preserved(h.project)
    with pytest.raises(SystemExit) as error:
        cli.main(['remove', 'w2', '-C', str(h.project)])
    assert error.value.code == 2 and preserved(h.project) == before


def test_removing_secretary_refreshes_only_generated_section(h: Harness) -> None:
    data = read_toml(ville.ville_path(h.project))
    data['agents']['w2']['role'] = 'secretary'
    ville.write_ville(h.project, data)
    ville.install_rules(h.project, load_settings(h.project))
    assert '### Secretary' in (h.project / 'AGENTS.md').read_text()
    assert removal.remove(h.project, load_settings(h.project), 'w2', yes=True) == 0
    assert '### Secretary' not in (h.project / 'AGENTS.md').read_text()
    assert 'Hand-written rules stay.' in (h.project / 'AGENTS.md').read_text()


def test_stale_identity_is_refused(h: Harness) -> None:
    next(a for a in h.live if a['name'] == 'w2')['terminal_id'] = 'another-terminal'
    before = preserved(h.project)
    with pytest.raises(ValueError, match='identity'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before


def test_preexisting_agent_and_foreign_same_name_are_not_stopped(h: Harness) -> None:
    state = team.load_state(h.project)
    state['agents'].pop('w2')
    team.save_state(h.project, state)
    foreign = deepcopy(next(a for a in h.live if a['name'] == 'w2'))
    foreign.update(pane_id='foreign-pane', terminal_id='foreign-terminal', cwd=str(h.project.parent / 'other-ville'))
    h.live[:] = [a for a in h.live if a['name'] != 'w2'] + [foreign]
    h.panes[:] = [p for p in h.panes if p['name'] != 'w2'] + [deepcopy(foreign)]
    assert removal.remove(h.project, load_settings(h.project), 'w2', yes=True) == 0
    assert foreign in h.live
    assert not any(cmd[1:3] in (['agent', 'prompt'], ['pane', 'close']) for cmd in h.commands)


def test_changed_commit_during_confirmation_refuses(h: Harness) -> None:
    before = preserved(h.project)

    def changed(name: str) -> bool:
        path = team.worktree_path(h.project, name)
        (path / 'new.txt').write_text('unpublished after the first check')
        git(path, 'add', 'new.txt')
        git(path, 'commit', '-m', 'new work')
        return True

    with pytest.raises(ValueError, match='unpublished'):
        removal.remove(h.project, load_settings(h.project), 'w2', confirm=changed)
    assert preserved(h.project) == before and team.worktree_path(h.project, 'w2').exists()
    assert not any(cmd[1:3] == ['agent', 'prompt'] for cmd in h.commands)


def test_unpublished_commit_on_previous_branch_is_a_job(h: Harness) -> None:
    path = team.worktree_path(h.project, 'w2')
    git(path, 'switch', '-c', 'unpublished-earlier')
    (path / 'old-work.txt').write_text('not on GitHub')
    git(path, 'add', 'old-work.txt')
    git(path, 'commit', '-m', 'earlier unpublished work')
    git(path, 'switch', 'w2')
    before = preserved(h.project)
    with pytest.raises(ValueError, match='unpublished'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before and path.exists()


def test_local_task_and_unreadable_local_board_refuse(h: Harness) -> None:
    data = read_toml(ville.ville_path(h.project))
    data['board']['source'] = 'tasks-md'
    ville.write_ville(h.project, data)
    path = h.project / 'TASKS.md'
    path.write_text('| id | title | status | agent |\n| --- | --- | --- | --- |\n| T1 | assigned | todo | w2 |\n')
    before = preserved(h.project)
    with pytest.raises(ValueError, match='open task T1'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before
    path.unlink()
    with pytest.raises(ValueError, match='cannot check local task jobs'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before


def test_handoff_keeps_new_lead_record_when_old_lead_was_not_owned(h: Harness) -> None:
    data = read_toml(ville.ville_path(h.project))
    data['team']['lead'] = 'w1'
    ville.write_ville(h.project, data)
    state = team.load_state(h.project)
    state['agents'].pop('claude')
    state.update(lead_pane='w1-pane', lead_terminal='w1-terminal', lead_kind='codex')
    team.save_state(h.project, state)
    assert removal.remove(h.project, load_settings(h.project), 'claude', yes=True) == 0
    assert team.load_state(h.project)['lead_pane'] == 'w1-pane'
    assert any(a['name'] == 'claude' for a in h.live)
    assert not any(cmd[1:3] == ['agent', 'prompt'] for cmd in h.commands)


def test_activity_started_during_remote_checks_refuses(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    original = removal.run_command

    def command(args: list[str], root: Path, *, timeout: float = 30) -> str:
        value = original(args, root, timeout=timeout)
        if args[:2] == ['gh', 'api']:
            next(a for a in h.live if a['name'] == 'w2')['agent_status'] = 'working'
        return value

    monkeypatch.setattr(removal, 'run_command', command)
    before = preserved(h.project)
    with pytest.raises(ValueError, match='herdr reports working'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before
    assert not any(cmd[1:3] == ['agent', 'prompt'] for cmd in h.commands)


def test_inherited_agent_cannot_silently_reappear(h: Harness) -> None:
    data = read_toml(ville.ville_path(h.project))
    data['agents'].pop('w2')
    ville.write_ville(h.project, data)
    (h.project.parent / 'settings.toml').write_text('[agents.w2]\nkind="codex"\nplace="worktree"\n')
    assert 'w2' in load_settings(h.project).agents
    before = preserved(h.project)
    with pytest.raises(ValueError, match='inherited from user settings'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before


def test_undetected_worker_is_not_treated_as_a_human(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HERDR_PANE_ID', 'w1-pane')
    h.live[:] = [a for a in h.live if a['name'] != 'w1']
    before = preserved(h.project)
    with pytest.raises(ValueError, match='only the lead pane or a human'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before


@pytest.mark.parametrize('source', ['flag', 'environment'])
def test_ephemeral_lead_override_cannot_authorize_worker(h: Harness, monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    monkeypatch.setenv('HERDR_PANE_ID', 'w1-pane')
    args = ['remove', 'w2', '--yes', '-C', str(h.project)]
    if source == 'flag':
        args += ['--lead', 'w1']
    else:
        monkeypatch.setenv('TOMVILLE_LEAD', 'w1')
    before = preserved(h.project)
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2 and preserved(h.project) == before


def test_unpublished_detached_history_is_not_discarded(h: Harness) -> None:
    path = team.worktree_path(h.project, 'w2')
    git(path, 'switch', '--detach')
    (path / 'detached.txt').write_text('only in this worktree reflog')
    git(path, 'add', 'detached.txt')
    git(path, 'commit', '-m', 'detached unpublished work')
    git(path, 'switch', 'w2')
    before = preserved(h.project)
    with pytest.raises(ValueError, match='unpublished'):
        removal.remove(h.project, load_settings(h.project), 'w2', yes=True)
    assert preserved(h.project) == before and path.exists()
