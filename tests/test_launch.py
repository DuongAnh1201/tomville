"""Plain `tmv` in a normal terminal brings herdr and the team back (#243).

Recorded herdr JSON in tests/fixtures; every herdr call, the server spawn and the final
exec are stubbed. No live herdr, no network.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tomville import cli
from tomville.core import launch, team
from tomville.tui import switch

FIXTURES = Path(__file__).parent / 'fixtures'
VILLE = '''name = "Launch ville"
[board]
source = "tasks-md"
[team]
lead = "claude"
autostart = "AUTOSTART"
[agents.claude]
kind = "claude"
place = "here"
[agents.codex1]
kind = "codex"
'''


def recorded(name: str, project: Path) -> dict[str, object]:
    return json.loads((FIXTURES / name).read_text().replace('PROJECT_LABEL', 'Launch ville').replace('PROJECT', str(project)))


class Herdr:
    """A herdr server in a box: answers from the recordings and keeps every call in order."""

    def __init__(self, project: Path, *, server: bool = False, workspaces: bool = False) -> None:
        self.project = project
        self.server = server
        self.workspaces = recorded('herdr_workspace_list.json', project)['result']['workspaces'] if workspaces else []
        self.panes = recorded('herdr_workspace_panes.json', project)['result']['panes'] if workspaces else []
        self.agents: list[dict[str, object]] = []
        self.calls: list[str] = []

    def __call__(self, args: list[str], project: Path, **kwargs: object) -> str:
        if args[0] != 'herdr':
            pytest.fail(f'unexpected command: {args}')
        self.calls.append(' '.join(args[1:]))
        if args[1:3] == ['status', 'server']:
            if not self.server:
                raise OSError('herdr status server: herdr server is not running or cannot be reached at /tmp/herdr.sock')
            return (FIXTURES / 'herdr_status_server.json').read_text()
        if not self.server:
            raise OSError('herdr: no server running')
        command = args[1:3]
        if command == ['workspace', 'list']:
            return json.dumps({'result': {'type': 'workspace_list', 'workspaces': self.workspaces}})
        if command == ['pane', 'list']:
            return json.dumps({'result': {'type': 'pane_list', 'panes': self.panes}})
        if command == ['agent', 'list']:
            return json.dumps({'result': {'agents': self.agents}})
        if command == ['workspace', 'create']:
            data = recorded('herdr_workspace_create.json', self.project)
            assert args[args.index('--cwd') + 1] == str(self.project)
            self.workspaces.append(data['result']['workspace'])
            self.panes.append(data['result']['root_pane'])
            return json.dumps(data)
        if command == ['tab', 'create']:
            data = json.loads((FIXTURES / 'herdr_tab_create.json').read_text())
            pane = data['result']['root_pane']
            pane.update(workspace_id=args[args.index('--workspace') + 1], cwd=args[args.index('--cwd') + 1])
            self.panes.append(pane)
            return json.dumps(data)
        if command == ['pane', 'process-info']:
            return (FIXTURES / 'herdr_shell_process.json').read_text()
        return json.dumps({'result': {}})

    def spawn(self, command: list[str], **kwargs: object) -> object:
        assert command == ['herdr', 'server'] and kwargs['start_new_session'] is True
        self.calls.append('SPAWN server')
        self.server = True
        return object()

    def exec(self, file: str, args: list[str]) -> None:
        assert file == 'herdr' and args == ['herdr']
        self.calls.append('EXEC herdr')


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, pytest.MonkeyPatch, list[str]]:
    project = tmp_path / 'project'
    subprocess.run(['git', 'init', '-q', str(project)], check=True)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.delenv('HERDR_ENV', raising=False)
    monkeypatch.delenv('HERDR_PANE_ID', raising=False)
    monkeypatch.setattr(launch, 'tmv_command', lambda: ['/fixture/bin/tmv'])
    monkeypatch.setattr(launch, 'installed', lambda: True)  # the fake below is herdr, wherever the suite runs
    opened: list[str] = []
    monkeypatch.setattr(switch, 'run_office', lambda *args, **kwargs: opened.append('office'))
    return project, monkeypatch, opened


def ville(project: Path, autostart: str = 'ask') -> bytes:
    (project / '.tomville').mkdir(exist_ok=True)
    (project / '.tomville/ville.toml').write_text(VILLE.replace('AUTOSTART', autostart))
    return (project / '.tomville/ville.toml').read_bytes()


def run(setup: tuple[Path, pytest.MonkeyPatch, list[str]], fake: Herdr, answers: list[str] | None = None,
        argv: list[str] | None = None, *, tty: bool = True) -> tuple[int, list[str]]:
    project, monkeypatch, _ = setup
    monkeypatch.setattr('sys.stdin.isatty', lambda: tty)  # here: capsys has replaced sys.stdout by now
    monkeypatch.setattr('sys.stdout.isatty', lambda: tty)
    asked: list[str] = []
    replies = list(answers or [])

    def ask(question: str) -> str:
        asked.append(question)
        return replies.pop(0) if replies else ''

    monkeypatch.setattr(launch, 'run_command', fake)
    monkeypatch.setattr(team, 'run_command', fake)
    monkeypatch.setattr(launch.subprocess, 'Popen', fake.spawn)
    monkeypatch.setattr(launch.os, 'execvp', fake.exec)
    monkeypatch.setattr(launch.time, 'sleep', lambda seconds: None)
    monkeypatch.setattr('builtins.input', ask)
    return cli.main([*(argv or []), '-C', str(project)]), asked


def test_herdr_not_running_starts_it_then_the_team_then_attaches(setup: tuple[Path, pytest.MonkeyPatch, list[str]],
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    project, _, opened = setup
    before = ville(project)
    (project / '.tomville/last-down.json').write_text(json.dumps(
        {'time': '2026-12-12T18:04:31-08:00', 'stopped': ['claude', 'codex1', 'codex2', 'secretary'], 'herdr': 'closed'}))
    fake = Herdr(project)
    code, asked = run(setup, fake, ['y'])
    assert code == 0 and opened == []
    assert asked == ["herdr isn't running. Start herdr and the team? [Y/n] "]
    up = f"pane run wN:p1 /fixture/bin/tmv -C {project} up"
    assert fake.calls == ['status server --json', 'SPAWN server', 'status server --json',
                          'workspace list', 'pane list', f'workspace create --cwd {project} --label Launch ville --no-focus',
                          'pane process-info --pane wN:p1', up, 'workspace focus wN', 'EXEC herdr']
    assert (project / '.tomville/ville.toml').read_bytes() == before
    assert not (project / 'AGENTS.md').exists()
    assert team.load_state(project)['workspace'] == 'wN'
    out = capsys.readouterr().out
    assert out.startswith('Last shutdown: 2026-12-12 18:04, 4 agents stopped, herdr closed\n')
    assert 'herdr: created workspace wN (Launch ville)' in out and 'herdr: attaching' in out


def test_another_projects_workspace_is_left_alone(setup: tuple[Path, pytest.MonkeyPatch, list[str]]) -> None:
    project, _, _ = setup
    ville(project)
    fake = Herdr(project, server=True, workspaces=True)
    fake.workspaces = [w for w in fake.workspaces if w['workspace_id'] == 'wO']
    fake.panes = [p for p in fake.panes if p['workspace_id'] == 'wO']
    code, asked = run(setup, fake)
    assert code == 0 and asked == ["The team isn't running in herdr. Open the team in herdr? [Y/n] "]
    assert 'SPAWN server' not in fake.calls
    assert any(c.startswith('workspace create') for c in fake.calls)
    assert not any('wO' in c for c in fake.calls)  # never focused, run in or closed
    assert fake.calls[-2:] == ['workspace focus wN', 'EXEC herdr']


def test_this_villes_workspace_is_reused_not_duplicated(setup: tuple[Path, pytest.MonkeyPatch, list[str]]) -> None:
    project, _, _ = setup
    ville(project)
    team.save_state(project, {'agents': {}, 'office': None, 'workspace': 'wV'})
    fake = Herdr(project, server=True, workspaces=True)
    assert run(setup, fake)[0] == 0
    assert not any(c.startswith(('workspace create', 'tab create')) for c in fake.calls)
    assert f'pane run wV:p2 /fixture/bin/tmv -C {project} up' in fake.calls  # its shell pane, not the agent's
    assert fake.calls[-2:] == ['workspace focus wV', 'EXEC herdr']


def test_without_a_record_the_workspace_is_found_by_its_folder(setup: tuple[Path, pytest.MonkeyPatch, list[str]]) -> None:
    project, _, _ = setup
    ville(project)
    fake = Herdr(project, server=True, workspaces=True)
    assert run(setup, fake)[0] == 0
    assert team.load_state(project)['workspace'] == 'wV'
    assert not any(c.startswith('workspace create') for c in fake.calls)


def test_a_reused_workspace_with_no_free_shell_gets_a_tab(setup: tuple[Path, pytest.MonkeyPatch, list[str]]) -> None:
    project, _, _ = setup
    ville(project)
    fake = Herdr(project, server=True, workspaces=True)
    fake.panes = [p for p in fake.panes if p['pane_id'] != 'wV:p2']
    assert run(setup, fake)[0] == 0
    assert f'tab create --workspace wV --cwd {project} --label tmv --no-focus' in fake.calls
    assert f'pane run wC:pA /fixture/bin/tmv -C {project} up' in fake.calls


def test_autostart_yes_skips_the_question(setup: tuple[Path, pytest.MonkeyPatch, list[str]]) -> None:
    project, _, _ = setup
    ville(project, 'yes')
    fake = Herdr(project)
    code, asked = run(setup, fake)
    assert code == 0 and asked == [] and fake.calls[-1] == 'EXEC herdr'


@pytest.mark.parametrize('case', ['autostart-no', 'not-a-tty', 'answer-no'])
def test_nothing_starts_without_consent_or_a_terminal(setup: tuple[Path, pytest.MonkeyPatch, list[str]],
                                                      capsys: pytest.CaptureFixture[str], case: str) -> None:
    project, _, opened = setup
    before = ville(project, 'no' if case == 'autostart-no' else 'ask')
    fake = Herdr(project)
    code, asked = run(setup, fake, ['n'], tty=case != 'not-a-tty')
    assert code == 0 and opened == ['office']  # today's offline office
    assert fake.calls == ['status server --json']
    assert asked == ([] if case != 'answer-no' else ["herdr isn't running. Start herdr and the team? [Y/n] "])
    err = capsys.readouterr().err
    if case != 'answer-no':
        assert err.strip().splitlines()[-1] == f"tomville: the team isn't running; {launch.HINT}"
    assert (project / '.tomville/ville.toml').read_bytes() == before


@pytest.mark.parametrize('tty', [True, False])
def test_herdr_not_installed_asks_nothing_and_opens_the_office(setup: tuple[Path, pytest.MonkeyPatch, list[str]],
                                                               capsys: pytest.CaptureFixture[str], tty: bool) -> None:
    project, monkeypatch, opened = setup
    before = ville(project)
    monkeypatch.setattr(launch, 'installed', lambda: False)
    fake = Herdr(project)
    code, asked = run(setup, fake, tty=tty)
    assert code == 0 and asked == [] and fake.calls == [] and opened == ['office']
    assert capsys.readouterr().err.strip().splitlines()[-1] == f'tomville: {launch.MISSING}'
    assert (project / '.tomville/ville.toml').read_bytes() == before


def test_installed_looks_for_herdr_on_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv('PATH', str(tmp_path))
    assert not launch.installed()
    (tmp_path / 'herdr').write_text('#!/bin/sh\n')
    (tmp_path / 'herdr').chmod(0o755)
    assert launch.installed()


def test_a_running_team_opens_todays_office(setup: tuple[Path, pytest.MonkeyPatch, list[str]]) -> None:
    project, _, opened = setup
    ville(project)
    team.save_state(project, {'agents': {}, 'office': None, 'lead_pane': 'wV:p1', 'lead_terminal': 'term_wV_p1', 'lead_kind': 'claude'})
    fake = Herdr(project, server=True, workspaces=True)
    fake.agents = [{'name': 'claude', 'agent': 'claude', 'pane_id': 'wV:p1', 'terminal_id': 'term_wV_p1', 'agent_status': 'idle'}]
    code, asked = run(setup, fake)
    assert code == 0 and asked == [] and opened == ['office']
    assert fake.calls == ['status server --json', 'agent list']


@pytest.mark.parametrize('case', ['demo', 'no-ville', 'pipeline', 'inside-herdr'])
def test_demo_no_ville_pipeline_and_inside_herdr_are_unchanged(setup: tuple[Path, pytest.MonkeyPatch, list[str]], case: str) -> None:
    project, monkeypatch, opened = setup
    if case != 'no-ville':
        ville(project)
    if case == 'pipeline':
        text = (project / '.tomville/ville.toml').read_text().replace('lead = "claude"', 'shape = "pipeline"\nstages = ["claude", "codex1"]')
        (project / '.tomville/ville.toml').write_text(text)
    if case == 'inside-herdr':
        monkeypatch.setenv('HERDR_ENV', '1')
    fake = Herdr(project)
    code, asked = run(setup, fake, ['n'], ['--demo'] if case == 'demo' else [])
    assert code == 0 and opened == ['office']
    assert not any(c.startswith(('status server', 'workspace')) or c[:5] in ('SPAWN', 'EXEC ') for c in fake.calls)


def test_a_server_that_never_answers_is_reported(setup: tuple[Path, pytest.MonkeyPatch, list[str]],
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    project, monkeypatch, _ = setup
    ville(project, 'yes')
    fake = Herdr(project)
    fake.spawn = lambda command, **kwargs: fake.calls.append('SPAWN server')  # type: ignore[method-assign]
    clock = iter([0.0, 1.0, 100.0])
    monkeypatch.setattr(launch.time, 'monotonic', lambda: next(clock, 100.0))
    code, _ = run(setup, fake)
    assert code == 1 and 'herdr server did not answer within 15 s' in capsys.readouterr().err
    assert 'EXEC herdr' not in fake.calls and not any(c.startswith('workspace') for c in fake.calls)


@pytest.mark.parametrize(('data', 'line'), [
    ({'time': '2026-12-12T18:04:00', 'stopped': 1, 'herdr': 'kept'}, 'Last shutdown: 2026-12-12 18:04, 1 agent stopped, herdr kept open'),
    ({'time': '2026-12-12T18:04:00', 'agents_stopped': 3, 'herdr_closed': True}, 'Last shutdown: 2026-12-12 18:04, 3 agents stopped, herdr closed'),
    ({'other': 1}, None),
    ([], None),
])
def test_the_last_shutdown_line(tmp_path: Path, data: object, line: str | None) -> None:
    (tmp_path / '.tomville').mkdir()
    (tmp_path / '.tomville/last-down.json').write_text(json.dumps(data))
    assert launch.last_down(tmp_path) == line
    assert launch.last_down(tmp_path / 'missing') is None
