"""Agent management with temporary config/hook paths and offline command boundaries."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess

import pytest

from tomville import cli
from tomville.core import agents, messages, team, ville
from tomville.core.settings import OfficeSettings, load_settings, read_toml

FIXTURES = Path(__file__).parent / 'fixtures'


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'global.toml'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude'))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'codex'))
    monkeypatch.delenv('HERDR_ENV', raising=False)
    monkeypatch.delenv('HERDR_PANE_ID', raising=False)
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    ville.write_ville(tmp_path, {'name': 'Test ville', 'team': {'lead': 'boss'},
                               'board': {'source': 'github', 'repo': 'fixture/repo', 'check_seconds': 120},
                               'agents': {'boss': {'kind': 'claude', 'place': 'here', 'model': 'lead-model'}},
                               'pets': {'boss': {'sprite': 'cat', 'color': '#123456'}}, 'timeline': {'markdown': False}})

    def gh(args: list[str], project: Path, **kwargs: object) -> str:
        if args[:3] == ['gh', 'label', 'list']:
            return (FIXTURES / 'agent_add_labels.json').read_text()
        if args[:3] == ['gh', 'label', 'create']:
            return ''
        pytest.fail(f'unexpected setup command: {args}')

    def offline(project: Path, *args: str, timeout: float = 30) -> dict[str, object]:
        raise OSError('fixture offline')

    monkeypatch.setattr(ville, 'run_command', gh)
    monkeypatch.setattr(team, 'herdr', offline)
    return tmp_path


def default(question: str, value: str) -> str:
    return value


def test_scratch_add_list_and_duplicate_check(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (project / 'AGENTS.md').write_text('# Hand-written rules\n\nKeep this.\n')
    (project / 'CLAUDE.md').write_text('# Notes\nKeep these too.\n')
    argv = ['agent', 'add', 'w3', '--kind', 'codex', '--place', 'worktree', '--yes', '--no-start', '-C', str(project)]
    before = read_toml(ville.ville_path(project))
    assert cli.main(argv) == 0
    output = capsys.readouterr().out
    assert 'agent:w3' in output and 'hook: added' in output and 'rules: written' in output
    saved = read_toml(ville.ville_path(project))
    assert saved['board'] == before['board'] and saved['timeline'] == before['timeline']
    assert saved['agents']['boss'] == before['agents']['boss']
    assert saved['agents']['w3'] == {'kind': 'codex', 'model': '', 'place': 'worktree'}
    rules = (project / 'AGENTS.md').read_text()
    assert rules.startswith('# Hand-written rules\n\nKeep this.')
    assert '### Team' in rules and '| w3 | codex | CLI default | worker | .tomville/worktrees/w3 |' in rules
    assert '| boss | claude | lead-model | lead |' in rules
    assert 'Keep these too.' in (project / 'CLAUDE.md').read_text()
    assert (Path(os.environ['CODEX_HOME']) / 'hooks.json').exists()
    snapshots = {p: p.read_bytes() for p in project.rglob('*') if p.is_file() and '.git' not in p.parts}
    with pytest.raises(SystemExit) as refused:
        cli.main(argv)
    assert refused.value.code == 2
    capsys.readouterr()
    assert {p: p.read_bytes() for p in snapshots} == snapshots
    assert cli.main(['agent', 'list', '--json', '-C', str(project)]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[-1] == {'name': 'w3', 'kind': 'codex', 'model': 'CLI default', 'role': 'worker', 'place': 'worktree', 'status': 'unknown'}
    assert cli.main(['agent', 'list', '-C', str(project)]) == 0
    assert 'w3 · codex · CLI default · worker · worktree · unknown' in capsys.readouterr().out


@pytest.mark.parametrize(('options', 'error'), [
    (agents.AddOptions('boss'), 'already in the team'),
    (agents.AddOptions('bad/name'), 'agent name'),
    (agents.AddOptions('new', role='secretary'), 'already has a secretary'),
    (agents.AddOptions('new', color='red'), '#RRGGBB'),
    (agents.AddOptions('new', pet='missing'), 'pet must'),
    (agents.AddOptions('new', kind='bad kind'), 'kind must'),
])
def test_refused_add_leaves_everything_unchanged(project: Path, options: agents.AddOptions, error: str) -> None:
    data = read_toml(ville.ville_path(project))
    data['agents']['sec'] = {'kind': 'claude', 'role': 'secretary', 'place': 'tab'}
    ville.write_ville(project, data)
    options.yes = True
    before = ville.ville_path(project).read_bytes()
    with pytest.raises(ValueError, match=error):
        agents.add(project, load_settings(project), options, default)
    assert ville.ville_path(project).read_bytes() == before
    assert not (project / 'AGENTS.md').exists()


def test_pipeline_refused_before_writes(project: Path) -> None:
    settings = load_settings(project)
    settings.team = 'pipeline'
    before = ville.ville_path(project).read_bytes()
    with pytest.raises(ValueError, match='#212'):
        agents.add(project, settings, agents.AddOptions('w3', yes=True), default)
    assert ville.ville_path(project).read_bytes() == before


def test_unknown_kind_questions_once_and_hook_only_for_new_kind(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    questions: list[str] = []
    steps: list[list[str]] = []
    original = ville.run_steps

    def ask(question: str, value: str) -> str:
        questions.append(question)
        if question.startswith('Extra start options'):
            return '--one "two words"'
        if question.startswith('Does fixture take'):
            return 'yes'
        return value

    def run(project: Path, settings: OfficeSettings, chosen: list[str], path: Path, say: Callable[[str], None]) -> int:
        steps.append(chosen)
        return original(project, settings, chosen, path, say)

    monkeypatch.setattr(ville, 'run_steps', run)
    for name in ['w1', 'w2']:
        assert agents.add(project, load_settings(project), agents.AddOptions(name, kind='fixture', no_start=True), ask) == 0
    assert sum(q.startswith('Extra start options') for q in questions) == 1
    assert read_toml(ville.ville_path(project))['clis']['fixture'] == {'start_args': ['--one', 'two words'], 'model_flag': '--model'}
    assert steps == [['labels', 'rules', 'hook'], ['labels', 'rules']]


def test_status_from_recorded_herdr_and_start_notify(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = deepcopy(json.loads((FIXTURES / 'herdr_named_agents.json').read_text())['result'])
    data['agents'] = [data['agents'][0]]
    data['agents'][0]['name'] = 'boss'
    starts: list[str] = []
    notices: list[tuple[str, str, str]] = []
    record = data['agents'][0]
    team.save_state(project, {'agents': {}, 'lead_pane': record['pane_id'],
                              'lead_terminal': record['terminal_id'], 'lead_kind': 'claude'})

    def herdr(project: Path, *args: str, timeout: float = 30) -> dict[str, object]:
        return data

    def up(project: Path, settings: OfficeSettings, *, open_office: bool = True, only: str | None = None) -> list[dict[str, str]]:
        assert not open_office and only == 'new'
        starts.append(only)
        return [{'agent': only, 'result': 'started'}]

    def send(project: Path, to: str, text: str, *, target: str, process_timeout: int) -> str:
        assert process_timeout == 10
        notices.append((to, target, text))
        return ''

    def approve(name: str) -> bool:
        assert name == 'new'
        return True

    monkeypatch.setattr(team, 'herdr', herdr)
    assert agents.list_agents(project, load_settings(project))[0]['status'] == 'working'
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setattr(team, 'up', up)
    monkeypatch.setattr(messages, 'send', send)
    assert agents.add(project, load_settings(project), agents.AddOptions('new', kind='codex'), default,
                      interactive=True, confirm_start=approve) == 0
    assert starts == ['new']
    assert len(notices) == 1 and notices[0][:2] == ('boss', record['pane_id'])
    assert 'New agent new (codex, worker)' in notices[0][-1]


def test_setup_refreshes_team_table_and_preserves_manual_text(project: Path) -> None:
    (project / 'AGENTS.md').write_text('Manual.\n')
    ville.install_rules(project, load_settings(project))
    data = read_toml(ville.ville_path(project))
    data['agents']['boss']['model'] = 'new|model\nline'
    ville.write_ville(project, data)
    assert ville.run_steps(project, load_settings(project), ['rules'], ville.claude_settings_path()) == 0
    text = (project / 'AGENTS.md').read_text()
    assert text.startswith('Manual.\n') and 'new\\|model line' in text
    assert text.count('### Team') == 1


def test_script_flags_skip_questions(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_input(question: str) -> str:
        pytest.fail('scripted add must not ask questions')

    monkeypatch.setattr('builtins.input', no_input)
    assert cli.main(['agent', 'add', 'worker_1', '--kind', 'codex', '--model', 'fixture-model', '--place', 'pane',
                     '--role', 'worker', '--pet', 'dog', '--color', '#abcdef', '--yes', '--no-start', '-C', str(project)]) == 0
    data = read_toml(ville.ville_path(project))
    assert data['agents']['worker_1']['model'] == 'fixture-model'
    assert data['agents']['worker_1']['place'] == 'pane'
    assert data['pets']['worker_1'] == {'sprite': 'dog', 'color': '#ABCDEF'}


@pytest.mark.parametrize(('interactive', 'in_herdr', 'no_start', 'approve'), [
    (True, True, True, True), (False, True, False, True), (True, False, False, True), (True, True, False, False),
])
def test_start_offer_guards(project: Path, monkeypatch: pytest.MonkeyPatch,
                           interactive: bool, in_herdr: bool, no_start: bool, approve: bool) -> None:
    offers: list[str] = []
    if in_herdr:
        monkeypatch.setenv('HERDR_ENV', '1')

    def confirm(name: str) -> bool:
        offers.append(name)
        return approve

    def forbidden(project: Path, settings: OfficeSettings, **kwargs: object) -> list[dict[str, object]]:
        pytest.fail('must not start agents')

    monkeypatch.setattr(team, 'up', forbidden)
    assert agents.add(project, load_settings(project), agents.AddOptions('new', no_start=no_start), default,
                      interactive=interactive, confirm_start=confirm) == 0
    assert offers == (['new'] if interactive and in_herdr and not no_start else [])


def test_new_secretary_and_invalid_proposed_ville(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def email(project: Path) -> str:
        return 'secretary@example.test'

    monkeypatch.setattr(ville, 'git_email', email)
    assert agents.add(project, load_settings(project), agents.AddOptions('helper', role='secretary', yes=True, no_start=True), default) == 0
    assert read_toml(ville.ville_path(project))['agents']['helper']['email'] == 'secretary@example.test'
    assert f'| helper | claude | {ville.SECRETARY_MODEL} | secretary | .tomville/worktrees/helper |' in (project / 'AGENTS.md').read_text()
    before = ville.ville_path(project).read_bytes()

    def invalid(data: dict[str, object]) -> OfficeSettings:
        raise ValueError('fixture proposed ville invalid')

    monkeypatch.setattr(agents, 'settings_from_data', invalid)
    with pytest.raises(ValueError, match='proposed ville invalid'):
        agents.add(project, load_settings(project), agents.AddOptions('new', yes=True, no_start=True), default)
    assert ville.ville_path(project).read_bytes() == before


def test_scratch_second_secretary_cli_is_refused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = read_toml(ville.ville_path(project))
    data['agents']['secretary'] = {'kind': 'claude', 'place': 'tab', 'role': 'secretary'}
    ville.write_ville(project, data)
    before = ville.ville_path(project).read_bytes()
    with pytest.raises(SystemExit) as error:
        cli.main(['agent', 'add', 'sec2', '--role', 'secretary', '--yes', '-C', str(project)])
    assert error.value.code == 2 and 'already has a secretary' in capsys.readouterr().err
    assert ville.ville_path(project).read_bytes() == before


def test_asks_for_name_and_reserves_lead_and_stages(project: Path) -> None:
    def ask(question: str, value: str) -> str:
        return 'asked-name' if question == 'Name of the new agent' else value

    assert agents.add(project, load_settings(project), agents.AddOptions(no_start=True), ask) == 0
    assert 'asked-name' in load_settings(project).agents
    for name in ['old-lead', 'stage']:
        settings = load_settings(project)
        settings.lead = 'old-lead'
        settings.stages = ('stage',)
        before = ville.ville_path(project).read_bytes()
        with pytest.raises(ValueError, match='already in the team'):
            agents.add(project, settings, agents.AddOptions(name, yes=True), default)
        assert ville.ville_path(project).read_bytes() == before


def test_complete_flags_work_noninteractively_without_yes(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('sys.stdin.isatty', lambda: False)
    monkeypatch.setattr('sys.stdout.isatty', lambda: False)
    assert cli.main(['agent', 'add', 'complete', '--kind', 'codex', '--model', '', '--place', 'worktree',
                     '--role', 'worker', '--pet', 'cat', '--color', '#123456', '--no-start', '-C', str(project)]) == 0
    assert 'complete' in load_settings(project).agents
    before = ville.ville_path(project).read_bytes()
    with pytest.raises(SystemExit) as error:
        cli.main(['agent', 'add', 'incomplete', '--kind', 'codex', '--no-start', '-C', str(project)])
    assert error.value.code == 2
    assert ville.ville_path(project).read_bytes() == before


@pytest.mark.parametrize('mode', ['outside-herdr', 'caller-lead', 'worker'])
def test_two_villes_with_same_names_never_share_status_or_notices(
        project: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    other = project.parent / (project.name + '-other')
    data = read_toml(ville.ville_path(project))
    data['team']['lead'] = 'claude'
    data['agents'] = {'claude': {'kind': 'claude', 'place': 'here'},
                      'codex1': {'kind': 'codex', 'place': 'worktree'}}
    ville.write_ville(project, data)
    ville.write_ville(other, data)
    fixture = json.loads((FIXTURES / 'herdr_named_agents.json').read_text())['result']['agents']

    def city_live(root: Path, prefix: str) -> list[dict[str, object]]:
        lead, worker = deepcopy(fixture[:2])
        lead.update(name='claude', pane_id=f'{prefix}:lead', terminal_id=f'{prefix}:lead-terminal', cwd=str(root))
        worker.update(name='codex1', pane_id=f'{prefix}:worker', terminal_id=f'{prefix}:worker-terminal', cwd=str(root), agent_status='idle')
        team.save_state(root, {'lead_pane': lead['pane_id'], 'lead_terminal': lead['terminal_id'], 'lead_kind': 'claude',
                               'agents': {'codex1': {'pane': worker['pane_id'], 'terminal': worker['terminal_id'], 'kind': 'codex'}}})
        return [lead, worker]

    a_live, b_live = city_live(project, 'a'), city_live(other, 'b')
    live = a_live
    sent: list[tuple[Path, str, str]] = []

    def snapshot(root: Path, *args: str, timeout: float = 30) -> dict[str, object]:
        return {'agents': live}

    def send(root: Path, to: str, text: str, *, target: str, process_timeout: int) -> str:
        sent.append((root, to, target))
        return ''

    monkeypatch.setattr(team, 'herdr', snapshot)
    monkeypatch.setattr(messages, 'send', send)
    if mode != 'outside-herdr':
        monkeypatch.setenv('HERDR_ENV', '1')
        monkeypatch.setenv('HERDR_PANE_ID', 'a:lead' if mode == 'caller-lead' else 'a:caller')
    assert [row['status'] for row in agents.list_agents(project, load_settings(project))] == ['working', 'idle']
    assert [row['status'] for row in agents.list_agents(other, load_settings(other))] == ['unknown', 'unknown']
    output: list[str] = []
    assert agents.add(other, load_settings(other), agents.AddOptions('w3', kind='codex', yes=True, no_start=True), default, say=output.append) == 0
    assert sent == [] and 'lead: not notified (no running lead for this ville)' in output
    assert agents.add(project, load_settings(project), agents.AddOptions('w3', kind='codex', yes=True, no_start=True), default) == 0
    assert sent == ([(project, 'claude', 'a:lead')] if mode == 'worker' else [])
    # After the globally named agents belong to B instead, A must not see or notify them.
    live = b_live
    assert all(row['status'] == 'unknown' for row in agents.list_agents(project, load_settings(project)))
    assert [row['status'] for row in agents.list_agents(other, load_settings(other))][:2] == ['working', 'idle']
    sent.clear()
    assert agents.add(project, load_settings(project), agents.AddOptions('w4', kind='codex', yes=True, no_start=True), default) == 0
    assert sent == []


@pytest.mark.parametrize('mismatch', ['terminal', 'kind', 'name', 'missing', 'invalid'])
def test_unverified_pane_identity_has_unknown_status_and_no_notice(
        project: Path, monkeypatch: pytest.MonkeyPatch, mismatch: str) -> None:
    lead = deepcopy(json.loads((FIXTURES / 'herdr_named_agents.json').read_text())['result']['agents'][0])
    lead['name'] = 'boss'
    team.save_state(project, {'agents': {}, 'lead_pane': lead['pane_id'], 'lead_terminal': lead['terminal_id'], 'lead_kind': 'claude'})
    if mismatch == 'terminal':
        lead['terminal_id'] = 'replacement-terminal'
    elif mismatch == 'kind':
        lead['agent'] = 'codex'
    elif mismatch == 'name':
        lead['name'] = 'other-agent'
    elif mismatch == 'missing':
        (project / team.STATE).unlink()
    else:
        (project / team.STATE).write_text('[]')

    def snapshot(root: Path, *args: str, timeout: float = 30) -> dict[str, object]:
        return {'agents': [lead]}

    def forbidden(root: Path, to: str, text: str, **kwargs: object) -> str:
        pytest.fail('must never send to an unverified lead')

    monkeypatch.setattr(team, 'herdr', snapshot)
    monkeypatch.setattr(messages, 'send', forbidden)
    monkeypatch.setenv('HERDR_ENV', '1')
    assert agents.list_agents(project, load_settings(project))[0]['status'] == 'unknown'
    assert agents.add(project, load_settings(project), agents.AddOptions('new', kind='codex', yes=True, no_start=True), default) == 0
