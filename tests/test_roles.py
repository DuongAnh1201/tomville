"""`tmv role NAME lead|worker|secretary` (#238): recorded herdr and gh JSON, temporary HOME and config dirs.

The ville: lead claude, workers w1 and w2, secretary s. No herdr, no network.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tomville import cli
from tomville.core import doctor, leads, messages, roles, team, ville
from tomville.core.roles import RoleOptions
from tomville.core.settings import load_settings, read_toml

FIXTURES = Path(__file__).parent / 'fixtures'
PANES = {'claude': 'w1:p1', 'w1': 'w2:p1', 'w2': 'w3:p1', 's': 'w1:p2'}


class Herdr:
    """Replays tests/fixtures/herdr_role_agents.json and records every herdr call."""

    def __init__(self, project: Path) -> None:
        text = (FIXTURES / 'herdr_role_agents.json').read_text().replace('PROJECT', str(project))
        self.agents: list[dict[str, object]] = json.loads(text)['result']['agents']
        self.panes: list[dict[str, object]] = [dict(pane_id=a['pane_id'], terminal_id=a['terminal_id'], cwd=a['cwd'])
                                               for a in self.agents]
        self.calls: list[list[str]] = []
        self.offline = False
        self.stopped = False  # with offline: `status server` clearly says no server runs (after tmv down)

    def status(self, name: str, value: str) -> None:
        next(a for a in self.agents if a['name'] == name)['agent_status'] = value

    def __call__(self, args: list[str], project: Path, **kwargs: object) -> str:
        self.calls.append(args)
        if args[0] in ('tmv', 'git'):
            return ''
        if self.offline and self.stopped and args[1:3] == ['status', 'server']:
            raise OSError('herdr status server: ' + (FIXTURES / 'herdr_status_server_stopped.txt').read_text().strip())
        if self.offline:
            raise OSError('herdr: no server running')
        command = args[1:3]
        if command == ['agent', 'list']:
            return json.dumps({'result': {'agents': self.agents}})
        if command == ['pane', 'list']:
            return json.dumps({'result': {'panes': self.panes}})
        if command == ['tab', 'list']:
            return json.dumps({'result': {'tabs': []}})
        if command == ['pane', 'process-info']:
            return (FIXTURES / 'herdr_shell_process.json').read_text()
        if command == ['pane', 'close']:
            self.agents = [a for a in self.agents if a['pane_id'] != args[3]]
            self.panes = [p for p in self.panes if p['pane_id'] != args[3]]
            return json.dumps({'result': {}})
        if command == ['agent', 'start']:
            data = json.loads((FIXTURES / 'herdr_agent_start.json').read_text())
            agent = data['result']['agent']
            agent.update(name=args[3], pane_id=args[args.index('--pane') + 1], agent_status='idle')
            self.agents.append(agent)
            return json.dumps(data)
        if command in (['tab', 'create'], ['worktree', 'create'], ['worktree', 'open']):
            file = 'herdr_tab_create.json' if command == ['tab', 'create'] else f'herdr_worktree_{args[2]}.json'
            data = json.loads((FIXTURES / file).read_text())
            result = data['result']
            pane = result.get('root_pane') or result.get('pane') or result['open_result']['root_pane']
            self.panes.append(pane)
            return json.dumps(data)
        return json.dumps({'result': {}})


@pytest.fixture
def herdr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Herdr:
    for name in list(os.environ):
        if name.startswith('TOMVILLE_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'global.toml'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude-config'))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'codex-home'))
    monkeypatch.delenv('HERDR_ENV', raising=False)
    monkeypatch.delenv('HERDR_PANE_ID', raising=False)
    project = tmp_path / 'project'
    subprocess.run(['git', 'init', '-q', str(project)], check=True)
    ville.write_ville(project, {
        'name': 'Role ville', 'team': {'lead': 'claude'}, 'timeline': {'markdown': False},
        'board': {'source': 'github', 'repo': 'fixture/repo', 'check_seconds': 120},
        'telegram': {'from': ['s', 'lead']},
        'agents': {'claude': {'kind': 'claude', 'place': 'here'},
                   'w1': {'kind': 'codex', 'place': 'worktree'},
                   'w2': {'kind': 'codex', 'place': 'worktree'},
                   's': {'kind': 'claude', 'place': 'tab', 'role': 'secretary', 'email': 'tom@example.com'}}})
    records = {name: dict(pane=PANES[name], terminal=f'term_role_{name}', place=place, kind=kind, prompt_sent=True)
               for name, place, kind in (('w1', 'worktree', 'codex'), ('w2', 'worktree', 'codex'), ('s', 'tab', 'claude'))}
    team.save_state(project, {'agents': records, 'office': None, 'lead_pane': 'w1:p1', 'lead_terminal': 'term_role_lead',
                              'lead_kind': 'claude', 'lead_session_id': 'lead-session', 'lead_spec': 'claude'})
    leads.register(project, 'w1:p1')
    fake = Herdr(project)
    monkeypatch.setattr(team, 'run_command', fake)

    def gh(args: list[str], project: Path, **kwargs: object) -> str:
        if args[:3] == ['gh', 'label', 'list']:
            return (FIXTURES / 'agent_add_labels.json').read_text()
        if args[:3] == ['gh', 'label', 'create']:
            return ''
        if args == ['git', 'config', 'user.email']:
            return 'git@example.com\n'
        pytest.fail(f'unexpected command: {args}')

    monkeypatch.setattr(ville, 'run_command', gh)
    fake.sent = []  # type: ignore[attr-defined]

    def send(project: Path, to: str, text: str, *args: object, target: str | None = None, sender: str | None = None,
             **kwargs: object) -> str:
        fake.sent.append((to, text, target, sender))  # type: ignore[attr-defined]
        return ''

    monkeypatch.setattr(messages, 'send', send)
    fake.project = project  # type: ignore[attr-defined]
    return fake


def run(herdr: Herdr, name: str, role: str, options: RoleOptions | None = None, *, terminal: bool = True,
        answer: bool = True, ask: str | None = None) -> tuple[int, list[str]]:
    lines: list[str] = []
    project: Path = herdr.project  # type: ignore[attr-defined]

    def asked(question: str, default: str) -> str:
        lines.append(f'asked: {question} [{default}]')
        return ask if ask is not None else default

    code = roles.change(project, load_settings(project), name, role, options or RoleOptions(yes=True),
                        terminal=terminal, ask=asked, confirm=lambda question: answer, say=lines.append)
    return code, lines


def snapshot(project: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in project.rglob('*') if p.is_file() and '.git' not in p.parts}


def agents_md(herdr: Herdr) -> str:
    return (herdr.project / 'AGENTS.md').read_text()  # type: ignore[attr-defined]


# --- tmv role NAME lead ----------------------------------------------------------------------------

@pytest.mark.parametrize(('pane', 'terminal'), [(None, False), ('w2:p1', True), ('w1:p1', True), ('w1:p2', True)])
def test_the_lead_role_is_refused_without_a_terminal_or_from_an_agents_pane(
        herdr: Herdr, monkeypatch: pytest.MonkeyPatch, pane: str | None, terminal: bool) -> None:
    if pane:
        monkeypatch.setenv('HERDR_PANE_ID', pane)  # w1's own pane, the lead's, the secretary's
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match='only Tom can move the lead role'):
        run(herdr, 'w1', 'lead', terminal=terminal)
    assert snapshot(herdr.project) == before and herdr.sent == []  # type: ignore[attr-defined]


def test_the_cli_refuses_the_lead_role_without_a_terminal(herdr: Herdr, capsys: pytest.CaptureFixture[str]) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    with pytest.raises(SystemExit) as stop:
        cli.main(['role', 'w1', 'lead', '--yes', '-C', str(project)])
    assert stop.value.code == 2 and 'only Tom' in capsys.readouterr().err
    assert load_settings(project).lead == 'claude'


def test_tom_makes_w1_the_lead(herdr: Herdr, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    monkeypatch.setattr(cli, 'in_terminal', lambda: True)
    assert cli.main(['role', 'w1', 'lead', '--yes', '-C', str(project)]) == 0
    out = capsys.readouterr().out
    saved = read_toml(ville.ville_path(project))
    assert saved['team']['lead'] == 'w1'
    assert saved['agents']['claude'] == {'kind': 'claude', 'place': 'worktree'}
    assert saved['agents']['w1'] == {'kind': 'codex', 'place': 'here'}
    assert saved['agents']['s']['role'] == 'secretary' and saved['telegram'] == {'from': ['s', 'lead']}
    rules = agents_md(herdr)
    assert '| w1 | codex | CLI default | lead | lead\'s folder |' in rules
    assert '| claude | claude | CLI default | worker | .tomville/worktrees/claude |' in rules
    assert 'Only the lead (`w1`) sends it work' in rules and 'Only the lead (`claude`)' not in rules
    notice = "Tom made w1 the lead; claude is now a worker. You'll be restarted with your new instructions."
    assert herdr.sent == [('claude', notice, 'w1:p1', None), ('w1', notice, 'w2:p1', None)]  # type: ignore[attr-defined]
    state = team.load_state(project)
    assert not {'lead_pane', 'lead_terminal', 'lead_kind', 'lead_session_id', 'lead_spec'} & set(state)
    assert state['role_change'] == {'restart': ['claude', 'w1']}
    assert leads.read() == {}
    assert 'ville: w1 is now the lead' in out and 'rules: written to AGENTS.md' in out and 'hook:' in out
    assert 'restart: role change pending: restart claude and w1 (tmv up)' in out
    check = roles.pending_check(project)
    assert check is not None and check['detail'] == 'role change pending: restart claude and w1 (tmv up)'


def test_doctor_warns_until_both_are_restarted(herdr: Herdr, monkeypatch: pytest.MonkeyPatch) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    run(herdr, 'w1', 'lead')

    async def no_agents() -> list:
        return []

    monkeypatch.setattr(doctor, 'agent_list', no_agents)
    monkeypatch.setattr(doctor, 'run_command', lambda *args: '')
    monkeypatch.setattr(doctor.shutil, 'which', lambda kind: None)
    settings = load_settings(project)
    settings.source = 'tasks-md'
    (project / 'TASKS.md').write_text('| id | title | status | agent |\n')

    def roles_check() -> list[dict[str, object]]:
        return [c for c in doctor.diagnose(project, settings)['checks'] if c['name'] == 'Roles']

    assert roles_check()[0]['detail'] == 'role change pending: restart claude and w1 (tmv up)'
    state = team.load_state(project)
    team.restarted(state, 'w1')
    team.save_state(project, state)
    assert roles_check()[0]['detail'] == 'role change pending: restart claude (tmv up)'
    team.restarted(state, 'claude')
    team.save_state(project, state)
    assert roles_check() == [] and 'role_change' not in team.load_state(project)


@pytest.mark.parametrize(('agent', 'status'), [('w1', 'working'), ('claude', 'blocked'), ('w1', 'blocked')])
def test_a_busy_old_or_new_lead_is_refused(herdr: Herdr, agent: str, status: str) -> None:
    herdr.status(agent, status)
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match=f'{agent} is {status} in herdr'):
        run(herdr, 'w1', 'lead')
    assert snapshot(herdr.project) == before  # type: ignore[attr-defined]


def test_a_busy_agent_named_in_this_project_counts_even_without_a_record(herdr: Herdr) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    team.save_state(project, {'agents': {}, 'office': None})
    herdr.status('claude', 'working')
    with pytest.raises(ValueError, match='claude is working'):
        run(herdr, 'w1', 'lead')


@pytest.mark.parametrize(('name', 'error'), [('nobody', 'not in this ville'), ('claude', 'already the lead')])
def test_unknown_agents_and_the_current_lead_are_refused(herdr: Herdr, name: str, error: str) -> None:
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match=error):
        run(herdr, name, 'lead')
    assert snapshot(herdr.project) == before  # type: ignore[attr-defined]


def test_unreadable_herdr_refuses_the_lead_role(herdr: Herdr) -> None:
    herdr.offline = True
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="herdr can't be read"):
        run(herdr, 'w1', 'lead')
    assert snapshot(herdr.project) == before  # type: ignore[attr-defined]


def test_a_lead_change_goes_on_when_herdr_is_clearly_stopped(herdr: Herdr) -> None:
    """After `tmv down` quit herdr nobody can be busy: the lead moves, and nobody needs a restart (#242)."""
    herdr.offline = herdr.stopped = True
    code, lines = run(herdr, 'w1', 'lead')
    assert code == 0 and 'restart: not needed (no running agent concerned)' in lines
    assert read_toml(ville.ville_path(herdr.project))['team']['lead'] == 'w1'  # type: ignore[attr-defined]
    calls = [c[1:3] for c in herdr.calls if c[0] == 'herdr']
    assert calls[:2] == [['agent', 'list'], ['status', 'server']]
    assert all(c in (['agent', 'list'], ['status', 'server']) for c in calls)  # reads only: nothing to stop
    assert herdr.sent == []  # type: ignore[attr-defined]


@pytest.mark.parametrize('reply', ['herdr status server: herdr server is not running or cannot be reached at /tmp/herdr.sock',
                                   'herdr status server: permission denied', 'timeout'])
def test_a_lead_change_still_refuses_on_any_other_herdr_error(herdr: Herdr, monkeypatch: pytest.MonkeyPatch, reply: str) -> None:
    herdr.offline = True
    original = team.run_command

    def run_command(args: list[str], project: Path, **kwargs: object) -> str:
        if args[1:3] == ['status', 'server']:
            if reply == 'timeout':
                raise subprocess.TimeoutExpired(args, 5)
            raise OSError(reply)
        return original(args, project, **kwargs)

    monkeypatch.setattr(team, 'run_command', run_command)
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="herdr can't be read"):
        run(herdr, 'w1', 'lead')
    assert snapshot(herdr.project) == before  # type: ignore[attr-defined]


def test_no_at_the_question_changes_nothing(herdr: Herdr) -> None:
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    code, lines = run(herdr, 'w1', 'lead', RoleOptions(), answer=False)
    assert code == 0 and lines == ['role: cancelled, nothing changed']
    assert snapshot(herdr.project) == before  # type: ignore[attr-defined]


def test_the_secretary_can_become_the_lead_and_leaves_no_secretary(herdr: Herdr) -> None:
    run(herdr, 's', 'lead')
    saved = read_toml(ville.ville_path(herdr.project))  # type: ignore[attr-defined]
    assert saved['agents']['s'] == {'kind': 'claude', 'place': 'here'} and saved['telegram'] == {'from': ['lead']}
    assert 'is the secretary' not in agents_md(herdr)


def test_the_restart_inside_herdr_moves_both_agents(herdr: Herdr, monkeypatch: pytest.MonkeyPatch) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setenv('HERDR_PANE_ID', 'tom:p9')  # Tom's own shell: not an agent
    code, lines = run(herdr, 'w1', 'lead')
    assert code == 0, lines
    closed = [c[3] for c in herdr.calls if c[1:3] == ['pane', 'close']]
    assert closed == ['w1:p1', 'w2:p1']
    starts = [c[3] for c in herdr.calls if c[1:3] == ['agent', 'start']]
    assert starts == ['w1', 'claude']  # the new lead first
    assert any(c[1:3] == ['tab', 'create'] and c[c.index('--cwd') + 1] == str(project) for c in herdr.calls)
    assert any(c[1:3] == ['worktree', 'create'] and c[c.index('--path') + 1] == str(team.worktree_path(project, 'claude'))
               for c in herdr.calls)
    state = team.load_state(project)
    assert 'role_change' not in state and roles.pending(project) == []
    new_lead = next(a for a in herdr.agents if a['name'] == 'w1')
    assert state['lead_pane'] == new_lead['pane_id'] and leads.read() == {new_lead['pane_id']: str(project.resolve())}
    assert 'restart: stopped claude in w1:p1' in lines and 'restart: stopped w1 in w2:p1' in lines


def test_no_restart_keeps_it_pending_inside_herdr(herdr: Herdr, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HERDR_ENV', '1')
    code, lines = run(herdr, 'w1', 'lead', RoleOptions(yes=True, no_restart=True))
    assert code == 0 and not any(c[1:3] == ['pane', 'close'] for c in herdr.calls)
    assert roles.pending(herdr.project) == ['claude', 'w1']  # type: ignore[attr-defined]


def test_tmv_up_from_a_workers_pane_no_longer_makes_it_the_lead(herdr: Herdr, monkeypatch: pytest.MonkeyPatch) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setenv('HERDR_PANE_ID', 'w2:p1')
    team.up(project, load_settings(project), open_office=False)
    assert load_settings(project).lead == 'claude'


# --- tmv role NAME secretary / worker --------------------------------------------------------------

def test_w2_becomes_the_secretary_then_a_worker(herdr: Herdr) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    code, lines = run(herdr, 'w2', 'secretary', terminal=False)
    assert code == 0
    saved = read_toml(ville.ville_path(project))
    assert saved['agents']['w2'] == {'kind': 'codex', 'place': 'worktree', 'role': 'secretary', 'email': 'tom@example.com'}
    assert saved['agents']['s'] == {'kind': 'claude', 'place': 'tab'}
    assert saved['telegram'] == {'from': ['w2', 'lead']} and saved['team']['lead'] == 'claude'
    assert '`w2` is the secretary' in agents_md(herdr) and '| s | claude | CLI default | worker |' in agents_md(herdr)
    notice = "Tom made w2 the secretary; s is now a worker. You'll be restarted with your new instructions."
    assert [(to, text) for to, text, *_ in herdr.sent] == [('s', notice), ('w2', notice)]  # type: ignore[attr-defined]
    assert roles.pending(project) == ['s', 'w2']
    assert leads.read() == {'w1:p1': str(project.resolve())}  # the lead is untouched
    code, lines = run(herdr, 'w2', 'worker', terminal=False)
    saved = read_toml(ville.ville_path(project))
    assert saved['agents']['w2'] == {'kind': 'codex', 'place': 'worktree'} and saved['telegram'] == {'from': ['lead']}
    assert 'is the secretary' not in agents_md(herdr) and '### Team' in agents_md(herdr)
    assert not any(spec.role for spec in load_settings(project).agents.values())


@pytest.mark.parametrize('role', ['worker', 'secretary'])
def test_the_lead_cant_be_made_a_worker_or_the_secretary(herdr: Herdr, role: str) -> None:
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match='give the lead role to another agent first: tmv role OTHER lead'):
        run(herdr, 'claude', role)
    assert snapshot(herdr.project) == before  # type: ignore[attr-defined]


@pytest.mark.parametrize(('name', 'role', 'error'), [('w1', 'worker', 'already a worker'), ('s', 'secretary', 'already the secretary')])
def test_no_change_is_refused(herdr: Herdr, name: str, role: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        run(herdr, name, role)


@pytest.mark.parametrize('pane', ['w2:p1', 'w1:p2'])
def test_workers_and_the_secretary_cant_change_roles(herdr: Herdr, monkeypatch: pytest.MonkeyPatch, pane: str) -> None:
    monkeypatch.setenv('HERDR_PANE_ID', pane)
    before = snapshot(herdr.project)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match=r'only Tom or the lead \(claude\)'):
        run(herdr, 'w2', 'secretary', terminal=False)
    assert snapshot(herdr.project) == before  # type: ignore[attr-defined]


def test_the_lead_can_change_the_secretary(herdr: Herdr, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HERDR_PANE_ID', 'w1:p1')
    code, _ = run(herdr, 'w2', 'secretary', terminal=False)
    assert code == 0
    assert herdr.sent[0][1].startswith('claude made w2 the secretary') and herdr.sent[0][3] == 'claude'  # type: ignore[attr-defined]


def test_the_secretarys_email_is_asked_when_the_ville_has_none(herdr: Herdr) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    data = read_toml(ville.ville_path(project))
    del data['agents']['s']['role'], data['agents']['s']['email']
    ville.write_ville(project, data)
    code, lines = run(herdr, 'w2', 'secretary', RoleOptions(), ask='sec@example.com')
    assert any(line.startswith('asked: Email address for the secretary') for line in lines)
    assert read_toml(ville.ville_path(project))['agents']['w2']['email'] == 'sec@example.com'
    assert read_toml(ville.ville_path(project))['telegram'] == {'from': ['s', 'lead']}  # s named explicitly stays
    run(herdr, 'w2', 'worker')
    code, lines = run(herdr, 'w1', 'secretary', RoleOptions(email='given@example.com'))
    assert not any(line.startswith('asked:') for line in lines)
    assert read_toml(ville.ville_path(project))['agents']['w1']['email'] == 'given@example.com'


def test_herdr_unreadable_outside_herdr_still_changes_the_secretary(herdr: Herdr) -> None:
    herdr.offline = True
    code, lines = run(herdr, 'w2', 'secretary', terminal=False)
    assert code == 0 and 'restart: not needed (no running agent concerned)' in lines
    assert roles.pending(herdr.project) == []  # type: ignore[attr-defined]


def test_a_pipeline_and_a_demo_are_refused(herdr: Herdr) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    for change, error in (({'team': 'pipeline'}, '#212'), ({'demo': True}, 'demo')):
        settings = load_settings(project)
        for key, value in change.items():
            setattr(settings, key, value)
        with pytest.raises(ValueError, match=error):
            roles.change(project, settings, 'w1', 'worker', RoleOptions(yes=True), terminal=True,
                         ask=lambda q, d: d, confirm=lambda q: True, say=lambda line: None)


def test_the_role_command_ignores_a_lead_override(herdr: Herdr, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    project: Path = herdr.project  # type: ignore[attr-defined]
    with pytest.raises(SystemExit):
        cli.main(['role', 'claude', 'worker', '--lead', 'w1', '-C', str(project)])
    assert 'claude is the lead' in capsys.readouterr().err

