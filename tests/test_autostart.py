"""Interactive team-start offers with recorded agent lists and no live herdr."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import pytest

from tomville import cli
from tomville.core import team
from tomville.core.models import Agent, AgentAppeared, AgentLeft, Status
from tomville.core.settings import AgentSpec, OfficeSettings, load_settings, write_config_value
from tomville.tui import app as office
from tomville.tui.workspace import WorkspaceApp
from tomville.tui.workspace.panels import AttentionPanel as WorkspaceAttention
from textual.widgets import Static


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude'))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'codex'))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.delenv('HERDR_PANE_ID', raising=False)
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    monkeypatch.setattr('sys.stdout.isatty', lambda: True)
    (tmp_path / '.tomville').mkdir()
    (tmp_path / '.tomville/ville.toml').write_text('[board]\nsource="tasks-md"\n[team]\nlead="claude"\n[agents.claude]\nkind="claude"\n[agents.codex1]\nkind="codex"\n')
    return tmp_path


@pytest.mark.parametrize(('running', 'answer', 'starts', 'question'), [
    ([], '', True, "The team isn't running (claude, codex1)"),
    ([], 'n', False, "The team isn't running"),
    (['claude'], 'yes', True, 'Start the missing ones (codex1)?'),
    (['claude', 'codex1'], '', False, None),
])
def test_bare_cli_offer_then_office(
        project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        running: list[str], answer: str, starts: bool, question: str | None) -> None:
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    monkeypatch.setattr('sys.stdout.isatty', lambda: True)
    recorded = json.loads((Path(__file__).parent / 'fixtures/herdr_named_agents.json').read_text())
    recorded['result']['agents'] = [a for a in recorded['result']['agents'] if team.agent_name(a) in running]
    events: list[str] = []
    questions: list[str] = []

    def herdr(root: Path, *args: str, timeout: int = 30) -> dict[str, object]:
        assert args == ('agent', 'list') and timeout == 5
        return recorded['result']

    def up(root: Path, settings: OfficeSettings, *, open_office: bool = True) -> list[dict[str, object]]:
        assert not open_office
        events.append('up')
        return [{'agent': 'codex1', 'place': 'worktree', 'pane': 'fixture', 'result': 'started'}]

    def ask(text: str) -> str:
        questions.append(text)
        return answer

    class FakeOffice:
        def __init__(self, **kwargs: object) -> None:
            events.append('office')

        def run(self) -> None:
            events.append('run')

    monkeypatch.setattr(team, 'herdr', herdr)
    monkeypatch.setattr(team, 'up', up)
    monkeypatch.setattr('builtins.input', ask)
    monkeypatch.setattr(office, 'TomvilleApp', FakeOffice)
    assert cli.main(['-C', str(project)]) == 0
    assert events == (['up'] if starts else []) + ['office', 'run']
    assert len(questions) == (0 if question is None else 1)
    if question:
        assert question in questions[0] and questions[0].endswith('[Y/n] ')
    if starts:
        assert 'codex1 · worktree · fixture · started' in capsys.readouterr().out


@pytest.mark.parametrize('mode', ['demo', 'stdin', 'stdout', 'empty', 'pipeline', 'unreachable', 'no', 'yes', 'outside-herdr'])
def test_offer_guards_and_modes(project: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    settings = load_settings(project)
    if mode in ('no', 'yes'):
        settings.autostart = mode
    if mode == 'demo':
        settings.demo = True
    if mode == 'empty':
        settings.agents = {}
    if mode == 'pipeline':
        settings.team = 'pipeline'
    if mode in ('stdin', 'stdout'):
        monkeypatch.setattr(f'sys.{mode}.isatty', lambda: False)
    if mode == 'outside-herdr':
        monkeypatch.delenv('HERDR_ENV')
    starts: list[str] = []
    queries: list[str] = []

    def no_question(text: str) -> str:
        pytest.fail('must not prompt')

    def herdr(root: Path, *args: str, timeout: int = 30) -> dict[str, object]:
        queries.append('list')
        if mode == 'unreachable':
            raise OSError('fixture offline')
        return {'agents': []}

    def start(args: argparse.Namespace, root: Path, settings: OfficeSettings, command: str, *, open_office: bool = True) -> int:
        assert command == 'up' and not open_office
        starts.append(command)
        return 0

    def outside(root: Path, settings: OfficeSettings) -> str:
        starts.append('herdr')  # #243: a normal terminal brings herdr and the team back (tests/test_launch.py)
        return ''

    monkeypatch.setattr('builtins.input', no_question)
    monkeypatch.setattr(team, 'herdr', herdr)
    monkeypatch.setattr(cli, 'team_command', start)
    monkeypatch.setattr(cli, 'offer_herdr_start', outside)
    cli.offer_team_start(argparse.Namespace(), project, settings)
    assert starts == (['up'] if mode == 'yes' else ['herdr'] if mode == 'outside-herdr' else [])
    assert queries == (['list'] if mode in ('unreachable', 'yes') else [])


@pytest.mark.parametrize('value', ['ask', 'yes', 'no'])
def test_autostart_config(project: Path, value: str) -> None:
    path = project / '.tomville/ville.toml'
    assert load_settings(project).autostart == 'ask'
    write_config_value(path, 'team.autostart', value)
    assert load_settings(project).autostart == value


@pytest.mark.parametrize('value', ['maybe', 'true', '3', '[]'])
def test_invalid_autostart_refused(project: Path, value: str) -> None:
    with pytest.raises(ValueError, match='team.autostart'):
        write_config_value(project / '.tomville/ville.toml', 'team.autostart', value)


@pytest.mark.parametrize('ui', ['classic', 'workspace'])
def test_attention_hint_follows_configured_agents(project: Path, ui: str) -> None:
    async def run() -> None:
        app_type = WorkspaceApp if ui == 'workspace' else office.TomvilleApp
        app = app_type(project=project, settings=load_settings(project), live=False)
        async with app.run_test() as pilot:
            await pilot.pause()
            panel = app.query_one(WorkspaceAttention).query_one('#panel-content', Static) if ui == 'workspace' else app.query_one(office.AttentionPanel)
            assert 'Team not running: run tmv up' in str(panel.render())
            app.handle_event(AgentAppeared(Agent('other', 'claude', Status.IDLE, 'other-pane')))
            assert 'Team not running' in str(panel.render())
            app.handle_event(AgentAppeared(Agent('codex1', 'codex', Status.IDLE, 'worker-pane')))
            assert 'Team not running' not in str(panel.render())
            app.handle_event(AgentLeft('codex1'))
            assert 'Team not running: run tmv up' in str(panel.render())
    asyncio.run(run())


def test_config_command_accepts_autostart(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(['config', 'set', 'team.autostart', 'no', '--config', str(project / '.tomville/ville.toml')]) == 0
    assert 'team.autostart = no' in capsys.readouterr().out
    assert load_settings(project).autostart == 'no'


def test_new_wizard_does_not_get_a_second_start_offer(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tomville.tui import switch

    opened: list[bool] = []

    def created(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> bool:
        return True  # tmv new already asked "Start the team now?"

    def forbidden(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> bool:
        pytest.fail('new wizard must not be followed by a second startup offer')

    def office(root: Path, settings: OfficeSettings, *, live: bool, config: Path | None = None) -> None:
        opened.append(True)

    monkeypatch.setattr(cli, 'offer_new', created)
    monkeypatch.setattr(cli, 'offer_team_start', forbidden)
    monkeypatch.setattr(switch, 'run_office', office)
    assert cli.main(['-C', str(project)]) == 0
    assert opened == [True]
