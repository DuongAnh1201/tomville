"""Lifecycle tests replay recorded herdr replies; never start real agents."""
import json
import subprocess
from pathlib import Path

import pytest

from tomville.cli import main
from tomville.core import team, ville
from tomville.core.settings import AgentSpec, OfficeSettings, load_settings

FIXTURES = Path(__file__).parent / 'fixtures'


def recorded(name):
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path/'home')
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.delenv('HERDR_PANE_ID', raising=False)
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    calls = []
    agents, panes, tabs = [], [], []
    def run(args, project, **kw):
        calls.append((args, kw))
        if args[0] in ('tmv', 'git'):
            return ''
        command = args[1:3]
        if command == ['agent', 'list']:
            return json.dumps({'result': {'agents': agents}})
        if command == ['pane', 'list']:
            return json.dumps({'result': {'panes': panes}})
        if command == ['tab', 'list']:
            return json.dumps({'result': {'tabs': tabs}})
        if command == ['pane', 'process-info']:
            return (FIXTURES / 'herdr_shell_process.json').read_text()
        if command == ['agent', 'start']:
            data = recorded('herdr_agent_start.json')
            agent = data['result']['agent']
            agent.update(name=args[3], pane_id=args[args.index('--pane') + 1])
            agents.append(agent)
            return json.dumps(data)
        if command in (['tab', 'create'], ['pane', 'split'], ['worktree', 'create'], ['worktree', 'open']):
            file = {('tab', 'create'): 'herdr_tab_create.json', ('pane', 'split'): 'herdr_pane_split.json', ('worktree', 'create'): 'herdr_worktree_create.json', ('worktree', 'open'): 'herdr_worktree_open.json'}[tuple(command)]
            data = recorded(file)
            result = data['result']
            pane = result.get('root_pane') or result['pane']
            panes.append(pane)
            if 'tab' in result:
                tabs.append(result['tab'])
            return json.dumps(data)
        if command == ['pane', 'read']:
            return 'Trust this folder?'
        if command == ['workspace', 'list']:
            return (FIXTURES / 'herdr_workspace_list.json').read_text()
        # Quitting and closing change what herdr lists, as they do live.
        if command == ['agent', 'prompt'] and args[4].startswith('/') or command == ['agent', 'send-keys']:
            agents[:] = [a for a in agents if a['pane_id'] != args[3]]
            for pane in panes:
                if pane['pane_id'] == args[3]:
                    for key in ('agent', 'agent_session', 'name'):
                        pane.pop(key, None)
        if command == ['pane', 'close']:
            panes[:] = [p for p in panes if p['pane_id'] != args[3]]
        if command == ['tab', 'close']:
            panes[:] = [p for p in panes if p.get('tab_id') != args[3]]
        return json.dumps({'result': {}})
    monkeypatch.setattr(team, 'run_command', run)
    return tmp_path, calls, agents, panes, tabs


def settings(**specs):
    return OfficeSettings(lead='boss', agents=specs)


def test_up_sequential_models_office_and_repeat(runtime):
    project, calls, agents, panes, tabs = runtime
    conf = settings(boss=AgentSpec('boss', 'claude', place='here', model='model with spaces'), worker=AgentSpec('worker', 'codex'))
    rows = team.up(project, conf)
    assert [r['result'] for r in rows] == ['started', 'started', 'open']
    starts = [a for a, kw in calls if a[1:3] == ['agent', 'start']]
    assert starts[0][-3:] == ['--', '--model', 'model with spaces']
    assert calls[next(i for i, (a, kw) in enumerate(calls) if a == starts[0])][1]['timeout'] == 130
    assert len([a for a, kw in calls if a[0] == 'tmv']) == 2
    before = len(starts)
    team.up(project, conf)
    assert len([a for a, kw in calls if a[1:3] == ['agent', 'start']]) == before
    assert set(team.load_state(project)['agents']) == {'boss', 'worker'}


def test_caller_adopted_as_lead_and_never_closed(runtime, monkeypatch):
    project, calls, agents, panes, tabs = runtime
    agents.append({'name': 'actual', 'agent': 'codex', 'pane_id': 'caller'})
    monkeypatch.setenv('HERDR_PANE_ID', 'caller')
    ville.write_ville(project, {'team': {'shape': 'lead', 'lead': 'boss'}, 'agents': {'boss': {'kind': 'claude', 'place': 'here'}}})
    conf = load_settings(project)
    assert team.up(project, conf)[0]['result'] == 'lead: actual'
    assert load_settings(project).lead == 'actual'
    assert 'boss' not in team.load_state(project)['agents']
    monkeypatch.delenv('HERDR_PANE_ID')
    team.up(project, load_settings(project))
    assert not any(a[1:3] == ['agent', 'start'] for a, kw in calls)
    team.down(project)
    assert not any(a == ['herdr', 'pane', 'close', 'caller'] for a, kw in calls)


def test_failed_detection_keeps_ownership_continues_and_does_not_duplicate(runtime, monkeypatch):
    project, calls, agents, panes, tabs = runtime
    original = team.run_command
    def fail(args, project, **kw):
        if args[1:3] == ['agent', 'start'] and args[3] == 'boss':
            raise OSError((FIXTURES / 'herdr_agent_timeout.json').read_text())
        return original(args, project, **kw)
    monkeypatch.setattr(team, 'run_command', fail)
    conf = settings(boss=AgentSpec('boss', 'claude', place='here'), worker=AgentSpec('worker', 'codex'))
    rows = team.up(project, conf)
    assert rows[0]['result'] == 'FAILED' and rows[1]['result'] == 'started'
    assert 'pane' in rows[0]['detail'] and 'Trust this folder?' in rows[0]['detail']
    owned = team.load_state(project)['agents']['boss']
    before = len([a for a, kw in calls if a[1:3] == ['tab', 'create']])
    team.up(project, conf)
    assert team.load_state(project)['agents']['boss'] == owned
    assert len([a for a, kw in calls if a[1:3] == ['tab', 'create']]) == before


def test_up_reports_running_agent_waiting_for_answer_as_running_not_failed(runtime):
    project, calls, agents, panes, tabs = runtime
    agents.append({'name': 'secretary', 'agent': 'claude', 'agent_status': 'blocked', 'pane_id': 'p1'})
    rows = team.up(project, settings(secretary=AgentSpec('secretary', 'claude')))
    assert rows[0]['result'] == 'already running (waiting for an answer)'
    assert not any(a[1:3] == ['agent', 'start'] for a, kw in calls)


@pytest.mark.parametrize('prompt_sent,same_pane,failed', [(False, True, True), (None, True, True), (True, True, False), (False, False, False)])
def test_up_blocked_owned_agent_distinguishes_pending_startup(runtime, monkeypatch, prompt_sent, same_pane, failed):
    project, calls, agents, panes, tabs = runtime
    # Replay a detected Codex process, stopped on the fixture runtime's trust question.
    live = recorded('herdr_agent_start.json')['result']['agent']
    live.update(name='worker', agent='codex', agent_status='blocked', pane_id='live-pane')
    agents.append(live)
    owned = {'pane': 'live-pane' if same_pane else 'old-pane', 'terminal': 'term', 'kind': 'codex'}
    if prompt_sent is not None:
        owned['prompt_sent'] = prompt_sent
    team.save_state(project, {'agents': {'worker': owned}, 'office': None})
    monkeypatch.setattr(team.shutil, 'which', lambda kind: '/fixture/codex')
    rows = team.up(project, settings(worker=AgentSpec('worker', 'codex')))
    if failed:
        assert rows[0]['result'] == 'FAILED'
        assert rows[0]['pane'] == 'live-pane'
        assert 'Trust this folder?' in rows[0]['detail']
        assert rows[0]['fix'].startswith('Answer the startup question in that pane')
    else:
        assert rows[0]['result'] == 'already running (waiting for an answer)'
    assert team.load_state(project)['agents']['worker'] == owned
    assert not any(a[0] == 'tmv' or a[1:3] == ['agent', 'start'] for a, kw in calls)


def test_open_existing_worktree_and_split(runtime: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    project, calls, agents, panes, tabs = runtime
    original = team.run_command
    def run(args: list[str], project: Path, **kw: object) -> str:
        if args[:3] == ['git', 'worktree', 'list']:
            return 'worktree /tmp/existing\nbranch refs/heads/worker\n'
        return original(args, project, **kw)
    monkeypatch.setattr(team, 'run_command', run)
    team.make_place(project, AgentSpec('worker', 'codex'), 'lead')
    assert any(a[1:5] == ['worktree', 'open', '--path', '/tmp/existing'] for a, kw in calls)
    assert not any(a[1:3] == ['worktree', 'create'] or a[:3] == ['git', 'worktree', 'add'] for a, kw in calls)
    team.make_place(project, AgentSpec('split', 'claude', place='pane'), 'lead')
    assert any(a[1:4] == ['pane', 'split', 'lead'] for a, kw in calls)


def test_down_only_owned_identity_keeps_worktrees_and_caller(runtime, monkeypatch):
    project, calls, agents, panes, tabs = runtime
    owned = {'pane': 'owned', 'terminal': 'term1', 'kind': 'codex'}
    team.save_state(project, {'agents': {'worker': owned, 'lead': dict(owned, pane='caller'), 'stale': dict(owned, pane='reused')}, 'office': None})
    panes.extend([{'pane_id': 'owned', 'terminal_id': 'term1', 'agent': 'codex', 'name': 'worker'}, {'pane_id': 'caller', 'terminal_id': 'term1'}, {'pane_id': 'reused', 'terminal_id': 'new'}])
    agents.append({'pane_id': 'owned', 'name': 'worker', 'agent': 'codex'})
    monkeypatch.setenv('HERDR_PANE_ID', 'caller')
    rows = team.down(project, settings=settings(worker=AgentSpec('worker', 'codex'), lead=AgentSpec('lead', 'claude'), stale=AgentSpec('stale', 'claude')), agents=True, confirm=lambda rows: True)
    assert [a for a, kw in calls if a[1:3] == ['pane', 'close']] == [['herdr', 'pane', 'close', 'owned']]
    assert any(a[-1] == '/quit' for a, kw in calls)
    assert not any(a[1] == 'worktree' for a, kw in calls)
    assert set(team.load_state(project)['agents']) == {'lead', 'stale'}


def test_down_does_not_close_replacement_agent(runtime):
    project, calls, agents, panes, tabs = runtime
    team.save_state(project, {'agents': {'worker': {'pane': 'p', 'terminal': 't', 'kind': 'codex'}}, 'office': None})
    panes.append({'pane_id': 'p', 'terminal_id': 't', 'name': 'other', 'agent': 'claude'})
    agents.append({'pane_id': 'p', 'name': 'other', 'agent': 'claude'})
    assert team.down(project, 'worker')[0]['result'].startswith('FAILED')
    assert not any(a[1:3] == ['pane', 'close'] for a, kw in calls)


def test_shell_wait_timeout(runtime, monkeypatch):
    project, calls, agents, panes, tabs = runtime
    monkeypatch.setattr(team, 'run_command', lambda *a, **kw: (FIXTURES / 'herdr_codex_process.json').read_text())
    with pytest.raises(OSError, match='shell not ready'):
        team.wait_shell(project, 'p', 0)


def test_detection_missing_cli_and_unknown(runtime, monkeypatch):
    project, *_ = runtime
    spec = AgentSpec('w', 'codex')
    monkeypatch.setattr(team.shutil, 'which', lambda kind: None)
    assert 'Install codex' in team.detection(project, spec)['fix']
    binary = project / 'native'
    binary.write_bytes(b'\x7fELF')
    monkeypatch.setattr(team.shutil, 'which', lambda kind: str(binary))
    assert 'herdr agent explain' in team.detection(project, spec)['fix']


def test_launcher_confirmation_env_backup_and_idempotency(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    pkg = tmp_path / 'lib/codex'
    (pkg / 'bin').mkdir(parents=True)
    script = pkg / 'bin/codex.js'
    script.write_text('#!/usr/bin/env node\n')
    binary = pkg / 'node_modules/@openai/codex-linux-arm64/vendor/aarch64-unknown-linux-musl/bin/codex'
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b'\x7fELF')
    binary.chmod(0o755)
    monkeypatch.setattr('platform.machine', lambda: 'aarch64')
    monkeypatch.setattr(team.shutil, 'which', lambda kind: str(script))
    destination = tmp_path / '.local/bin/codex'
    assert 'Cancelled' in team.install_launcher('codex', lambda q: False)
    assert not destination.exists()
    team.install_launcher('codex', lambda q: True)
    assert 'CODEX_MANAGED_PACKAGE_ROOT=' in destination.read_text()
    assert 'CODEX_MANAGED_BY_NPM=1' in destination.read_text()
    assert f'exec {binary}' in destination.read_text()
    assert destination.stat().st_mode & 0o111
    assert 'Already installed' in team.install_launcher('codex', lambda q: pytest.fail('unexpected question'))
    assert 'launcher codex' in team.detection(tmp_path, AgentSpec('w', 'codex'))['fix']


def test_cli_up_without_ville_asks_once_and_builds(runtime, monkeypatch, capsys):
    project, *_ = runtime
    answers = ville.Answers('Fresh', source='tasks-md', agent_specs={'boss': {'kind': 'claude', 'place': 'here'}}, lead='boss', workers=[])
    monkeypatch.setattr(ville, 'ask_answers', lambda *a: answers)
    monkeypatch.setattr(ville, 'run_steps', lambda *a: 0)
    assert main(['up', '-C', str(project)]) == 0
    assert ville.has_ville(project) and 'started' in capsys.readouterr().out


def test_wizard_start_now_calls_builder(runtime, monkeypatch):
    project, *_ = runtime
    answers = ville.Answers('Fresh', source='tasks-md', agent_specs={'boss': {'kind': 'claude', 'place': 'here'}}, lead='boss', workers=[])
    monkeypatch.setattr(ville, 'ask_answers', lambda *a: answers)
    monkeypatch.setattr(ville, 'run_steps', lambda *a: 0)
    monkeypatch.setattr('tomville.cli.confirm', lambda q: True)
    assert main(['new', '-C', str(project)]) == 0
    assert 'boss' in team.load_state(project)['agents']


def test_empty_mutation_output_is_success(runtime, monkeypatch):
    project, *_ = runtime
    monkeypatch.setattr(team, 'run_command', lambda *a, **kw: '')
    assert team.herdr(project, 'pane', 'run', 'p', 'tmv') == {}


def test_ready_agent_gets_pending_first_prompt_once(runtime):
    project, calls, agents, panes, tabs = runtime
    agents.append({'pane_id': 'p', 'name': 'boss', 'agent': 'claude', 'agent_status': 'idle'})
    team.save_state(project, {'agents': {'boss': {'pane': 'p', 'terminal': 't', 'kind': 'claude'}}, 'office': None})
    conf = settings(boss=AgentSpec('boss', 'claude', place='here'))
    team.up(project, conf)
    team.up(project, conf)
    assert len([a for a, kw in calls if a[0] == 'tmv']) == 1


def test_empty_recent_snapshot_falls_back_to_visible(runtime, monkeypatch):
    project, *_ = runtime
    original = team.run_command
    def run(args, project, **kw):
        if args[1:3] == ['pane', 'read'] and 'recent-unwrapped' in args:
            return ''
        return original(args, project, **kw)
    monkeypatch.setattr(team, 'run_command', run)
    report = team.detection(project, AgentSpec('boss', 'claude'), 'p')
    assert 'Trust this folder?' in report['detail']


def test_doctor_uses_shared_detection_without_starting(runtime, monkeypatch):
    from tomville.core import doctor
    project, calls, *_ = runtime
    async def empty_agents():
        return []
    monkeypatch.setattr(doctor, 'agent_list', empty_agents)
    monkeypatch.setattr(doctor, 'run_command', lambda *a: '')
    monkeypatch.setattr(doctor.shutil, 'which', lambda kind: None)
    (project / 'TASKS.md').write_text('| id | title | status | agent |\n')
    conf = settings(worker=AgentSpec('worker', 'codex'))
    conf.source = 'tasks-md'
    result = doctor.diagnose(project, conf)
    report = next(c for c in result['checks'] if c['name'] == 'Detection worker')
    assert 'Install codex' in report['fix']
    assert not any(a[1:3] == ['agent', 'start'] for a, kw in calls)


def test_secretary_prompt_restricts_email_and_lead(tmp_path):
    spec = AgentSpec('secretary', 'claude', role='secretary', email='allowed@example.invalid')
    prompt = team.first_prompt(spec, 'boss', {'secretary': spec}, tmp_path)
    assert 'Only boss' in prompt and 'email only allowed@example.invalid' in prompt


def test_launcher_preserves_existing_file(tmp_path, monkeypatch):
    target = tmp_path / 'codex'
    target.write_text('original launcher')
    monkeypatch.setattr(team, 'launcher_plan', lambda kind: (target, '#!/bin/sh\nexec /native "$@"\n'))
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    team.install_launcher('codex', lambda q: True)
    assert target.with_name('codex.bak').read_text() == 'original launcher'
    with pytest.raises(ValueError, match='backup already exists'):
        team.install_launcher('codex', lambda q: True)


def test_down_preserves_agent_with_unavailable_identity(runtime):
    project, calls, agents, panes, tabs = runtime
    team.save_state(project, {'agents': {'worker': {'pane': 'p', 'terminal': 't', 'kind': 'codex'}}, 'office': None})
    panes.append({'pane_id': 'p', 'terminal_id': 't', 'agent': 'codex'})
    assert team.down(project, 'worker')[0]['result'].startswith('FAILED')
    assert not any(a[1:3] == ['pane', 'close'] for a, kw in calls)


def office_state(runtime):
    project, calls, agents, panes, tabs = runtime
    pane = recorded('herdr_tab_create.json')['result']['root_pane']
    panes.append(pane)
    record = {'pane': pane['pane_id'], 'terminal': pane['terminal_id'], 'tab': pane['tab_id']}
    team.save_state(project, {'agents': {'working': {'pane': 'working', 'terminal': 'busy', 'kind': 'codex'}}, 'office': record})
    agents.append({'pane_id': 'working', 'name': 'working', 'agent': 'codex', 'agent_status': 'working'})
    return record


def test_down_office_keeps_all_agents(runtime):
    project, calls, agents, panes, tabs = runtime
    office = office_state(runtime)
    assert main(['down', '--office', '-C', str(project)]) == 0
    assert any(a == ['herdr', 'tab', 'close', office['tab']] for a, kw in calls)
    assert not any(a[1:3] in (['agent', 'prompt'], ['agent', 'send-keys'], ['agent', 'list']) for a, kw in calls)
    assert not any(a[1:3] == ['server', 'stop'] for a, kw in calls)
    assert 'working' in team.load_state(project)['agents']


def test_down_without_a_lead_team_keeps_the_office_only_default(runtime):
    project, calls, *_ = runtime
    office = office_state(runtime)
    ville.write_ville(project, {'team': {'shape': 'pipeline', 'stages': ['a', 'b']}})
    assert main(['down', '-C', str(project)]) == 0
    assert any(a == ['herdr', 'tab', 'close', office['tab']] for a, kw in calls)
    assert not any(a[1:3] in (['agent', 'prompt'], ['server', 'stop']) for a, kw in calls)
    assert not (project / team.LAST_DOWN).exists()


SHUTDOWN_VILLE = {'team': {'shape': 'lead', 'lead': 'boss'},
                  'agents': {'boss': {'kind': 'claude', 'place': 'here'}, 'secretary': {'kind': 'claude', 'role': 'secretary'},
                             'worker': {'kind': 'codex'}, 'outsider_missing': {'kind': 'gemini'}}}


def shutdown_team(runtime, *, unrelated=True, **statuses):
    """This ville: worker and secretary in panes tmv up made, boss adopted in its own pane;
    outsider_missing not running. `unrelated` is another project's agent in herdr."""
    project, calls, agents, panes, tabs = runtime
    office = office_state(runtime)
    agents.clear()
    conf = settings(boss=AgentSpec('boss', 'claude', place='here'), secretary=AgentSpec('secretary', 'claude', role='secretary'), worker=AgentSpec('worker', 'codex'), outsider_missing=AgentSpec('outsider_missing', 'gemini'))
    names = ['boss', 'secretary', 'worker'] + (['unrelated'] if unrelated else [])
    for name in names:
        status = statuses.get(name, 'working' if name == 'unrelated' else 'idle')
        agent = dict(recorded('herdr_agent_start.json')['result']['agent'], name=name, agent='codex' if name == 'worker' else 'claude', pane_id=name, terminal_id='term-' + name, agent_status=status)
        if name == 'unrelated':
            agent.update(workspace_id='wO', cwd='/elsewhere/other-project')
        agents.append(agent)
        panes.append(dict(agent))
    state = team.load_state(project)
    state['agents'] = {'worker': {'pane': 'worker', 'terminal': 'term-worker', 'kind': 'codex'},
                       'secretary': {'pane': 'secretary', 'terminal': 'term-secretary', 'kind': 'claude'}}
    state.update(lead_pane='boss', lead_terminal='term-boss', lead_kind='claude')
    team.save_state(project, state)
    return conf, office


def test_full_shutdown_order_owned_and_adopted_panes(runtime):
    project, calls, *_ = runtime
    conf, office = shutdown_team(runtime)
    previews = []
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: previews.append(rows) or True)
    assert [r['agent'] for r in rows] == ['worker', 'outsider_missing', 'secretary', 'boss', 'office', 'herdr']
    assert [r['result'] for r in rows[:5]] == ['stopped', 'not running', 'stopped', 'stopped (pane kept)', 'stopped']
    assert [r['result'] for r in previews[0]][:4] == ['idle', 'not running', 'idle', 'idle']
    assert [a[3] for a, kw in calls if a[1:3] == ['agent', 'prompt']] == ['worker', 'secretary', 'boss']
    assert [a[3] for a, kw in calls if a[1:3] == ['pane', 'close']] == ['worker', 'secretary']
    assert not any('unrelated' in a for a, kw in calls)
    assert team.load_state(project)['agents'] == {} and team.load_state(project)['office'] is None
    assert rows[-1]['result'] == 'kept: other workspaces/panes are running: other-project (unrelated)'


def test_full_shutdown_keeps_caller_and_reports_it(runtime, monkeypatch):
    project, calls, *_ = runtime
    conf, _ = shutdown_team(runtime, boss='working')  # the caller is busy running tmv down: not a refusal
    monkeypatch.setenv('HERDR_PANE_ID', 'boss')
    previews = []
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: previews.append(rows) or True)
    assert next(r for r in rows if r['agent'] == 'boss')['result'] == 'kept: lead/caller'
    assert next(r for r in previews[0] if r['agent'] == 'boss')['result'] == 'kept: lead/caller'
    assert not any(a[1:3] == ['agent', 'prompt'] and a[3] == 'boss' for a, kw in calls)


def test_declined_shutdown_changes_nothing(runtime):
    project, calls, *_ = runtime
    conf, _ = shutdown_team(runtime)
    before = (project / team.STATE).read_text()
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: False)
    assert all(r['result'] == 'cancelled' for r in rows)
    assert (project / team.STATE).read_text() == before
    assert all(a[1:3] in (['pane', 'list'], ['agent', 'list'], ['workspace', 'list'], ['pane', 'process-info']) for a, kw in calls)
    assert not (project / team.LAST_DOWN).exists()


@pytest.mark.parametrize('options', [['--office', '--agents'], ['worker', '--office'], ['worker', '--agents']])
def test_shutdown_conflicting_options_are_usage_errors(runtime, options):
    project, calls, *_ = runtime
    with pytest.raises(SystemExit) as exc:
        main(['down', *options, '-C', str(project)])
    assert exc.value.code == 2 and calls == []


@pytest.mark.parametrize('options', [[], ['--agents'], ['worker']])
def test_shutdown_noninteractive_requires_yes(runtime, monkeypatch, capsys, options):
    project, calls, *_ = runtime
    shutdown_team(runtime)
    ville.write_ville(project, SHUTDOWN_VILLE)
    monkeypatch.setattr('sys.stdin.isatty', lambda: False)
    with pytest.raises(SystemExit) as exc:
        main(['down', *options, '-C', str(project)])
    assert exc.value.code == 2
    assert 'tmv down requires --yes when non-interactive' in capsys.readouterr().err
    assert not any(a[1:3] in (['agent', 'prompt'], ['pane', 'close'], ['tab', 'close'], ['server', 'stop']) for a, kw in calls)
    assert main(['down', *options, '--yes', '-C', str(project)]) == 0


@pytest.mark.parametrize('unrelated, question', [(True, 'Close the team? herdr stays open. [y/N] '), (False, 'Close the team and herdr? [y/N] ')])
def test_full_shutdown_default_no_and_question(runtime, monkeypatch, capsys, unrelated, question):
    project, calls, *_ = runtime
    shutdown_team(runtime, unrelated=unrelated)
    ville.write_ville(project, SHUTDOWN_VILLE)
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    prompts = []
    monkeypatch.setattr('builtins.input', lambda text: prompts.append(text) or '')
    assert main(['down', '-C', str(project)]) == 0
    assert prompts == [question]
    err = capsys.readouterr().err
    assert 'worker · worker · idle' in err and 'office · wC:pA · open' in err
    assert ('herdr stays open: other-project (unrelated)' if unrelated else 'herdr closes') in err
    assert not any(a[1:3] in (['agent', 'prompt'], ['pane', 'close'], ['tab', 'close'], ['server', 'stop']) for a, kw in calls)


def test_check_1_idle_team_alone_in_herdr_closes_herdr_last_and_keeps_settings(runtime, monkeypatch, capsys):
    project, calls, *_ = runtime
    shutdown_team(runtime, unrelated=False)
    ville.write_ville(project, SHUTDOWN_VILLE)
    (project / 'AGENTS.md').write_text('# Rules\n')
    before = {name: (project / name).read_bytes() for name in ('.tomville/ville.toml', 'AGENTS.md')}
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    monkeypatch.setattr('builtins.input', lambda text: 'y')
    assert main(['down', '-C', str(project)]) == 0
    herdr_calls = [a[1:] for a, kw in calls if a[0] == 'herdr']
    assert herdr_calls[-1] == ['server', 'stop']
    assert herdr_calls.count(['server', 'stop']) == 1
    assert {name: (project / name).read_bytes() for name in before} == before
    last = json.loads((project / team.LAST_DOWN).read_text())
    assert last['stopped'] == ['worker', 'secretary', 'boss'] and last['herdr'] == 'closed'
    assert 'T' in last['time'] and 'kept' not in last
    err = capsys.readouterr().err
    assert err.index('herdr closes') < err.index('herdr: closing')


def test_check_2_busy_worker_refuses_everything_unless_forced(runtime, monkeypatch, capsys):
    project, calls, *_ = runtime
    shutdown_team(runtime, unrelated=False, worker='working', secretary='blocked')
    ville.write_ville(project, SHUTDOWN_VILLE)
    before = (project / team.STATE).read_text()
    assert main(['down', '--yes', '-C', str(project)]) == 1
    err = capsys.readouterr().err
    assert 'tmv down: secretary, worker are working or waiting for an answer; nothing was stopped (use --force to stop them anyway)' in err
    assert 'worker · worker · working (busy)' in err and 'secretary · secretary · blocked (waiting for an answer)' in err
    assert not any(a[1:3] in (['agent', 'prompt'], ['pane', 'close'], ['tab', 'close'], ['server', 'stop']) for a, kw in calls)
    assert (project / team.STATE).read_text() == before and not (project / team.LAST_DOWN).exists()
    assert main(['down', '--yes', '--force', '-C', str(project)]) == 0
    assert [a[3] for a, kw in calls if a[1:3] == ['agent', 'prompt']] == ['worker', 'secretary', 'boss']
    assert [a[1:] for a, kw in calls if a[0] == 'herdr'][-1] == ['server', 'stop']


def test_check_2_agent_turning_busy_while_asked_refuses(runtime):
    project, calls, agents, *_ = runtime
    conf, _ = shutdown_team(runtime)
    def approve(rows):
        next(a for a in agents if a['name'] == 'worker')['agent_status'] = 'working'
        return True
    with pytest.raises(team.Refused, match='worker is working or waiting for an answer.*while you were answering'):
        team.down(project, settings=conf, agents=True, confirm=approve)
    assert not any(a[1:3] in (['agent', 'prompt'], ['pane', 'close'], ['tab', 'close']) for a, kw in calls)


def test_check_3_another_project_keeps_herdr_open_and_says_why(runtime, capsys):
    project, calls, *_ = runtime
    shutdown_team(runtime)
    ville.write_ville(project, SHUTDOWN_VILLE)
    assert main(['down', '--yes', '-C', str(project)]) == 0
    assert any(a == ['herdr', 'tab', 'close', 'wC:t7'] for a, kw in calls)
    assert [a[3] for a, kw in calls if a[1:3] == ['pane', 'close']] == ['worker', 'secretary']
    assert not any(a[1:3] == ['server', 'stop'] for a, kw in calls)
    assert not any('unrelated' in a for a, kw in calls)
    out = capsys.readouterr()
    assert 'herdr · server · — · kept: other workspaces/panes are running: other-project (unrelated)' in out.out
    last = json.loads((project / team.LAST_DOWN).read_text())
    assert last['herdr'] == 'kept' and 'other-project (unrelated)' in last['reason']


def test_check_3_busy_shell_in_the_project_keeps_herdr_open(runtime, monkeypatch):
    project, calls, agents, panes, tabs = runtime
    conf, _ = shutdown_team(runtime, unrelated=False)
    panes.append({'pane_id': 'vim', 'terminal_id': 'term-vim', 'cwd': str(project), 'workspace_id': 'wV'})
    original = team.run_command
    def run(args, project, **kw):
        if args[1:3] == ['pane', 'process-info'] and args[-1] == 'vim':
            return (FIXTURES / 'herdr_codex_process.json').read_text()
        return original(args, project, **kw)
    monkeypatch.setattr(team, 'run_command', run)
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: True)
    assert rows[-1]['result'] == f'kept: other workspaces/panes are running: Launch ville (pane in {project})'
    # idle shells (in the project, or the adopted lead's kept pane) are this ville's: herdr may close with them
    monkeypatch.setattr(team, 'run_command', original)
    calls.clear()
    assert team.herdr_others(project, panes, agents, ours=set(), shells={'boss'}, caller=None) == []


def test_check_4_same_names_in_another_ville_are_never_touched(runtime, tmp_path):
    project, calls, agents, panes, tabs = runtime
    conf, _ = shutdown_team(runtime, unrelated=False)
    # The other ville runs its own boss and worker under the same global herdr names.
    for name in ('boss', 'worker'):
        agent = dict(recorded('herdr_agent_start.json')['result']['agent'], name=name, agent='codex' if name == 'worker' else 'claude',
                     pane_id='other-' + name, terminal_id='term-other-' + name, workspace_id='wO', cwd='/elsewhere/other-project')
        agents.append(agent)
        panes.append(dict(agent))
    state = team.load_state(project)
    del state['agents']['worker']  # this ville's worker isn't running: its name now belongs to the other ville only
    team.save_state(project, state)
    agents[:] = [a for a in agents if a['pane_id'] != 'worker']
    panes[:] = [p for p in panes if p['pane_id'] != 'worker']
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: True)
    assert next(r for r in rows if r['agent'] == 'worker')['result'] == "not this ville's; kept"
    assert next(r for r in rows if r['agent'] == 'boss')['result'] == 'stopped (pane kept)'
    assert not any(any(str(x).startswith('other-') for x in a) for a, kw in calls)
    assert rows[-1]['result'] == 'kept: other workspaces/panes are running: other-project (boss, worker)'


def test_check_5_named_stop_asks_and_refuses_while_busy(runtime, monkeypatch, capsys):
    project, calls, agents, *_ = runtime
    shutdown_team(runtime, worker='working')
    ville.write_ville(project, SHUTDOWN_VILLE)
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    prompts = []
    monkeypatch.setattr('builtins.input', lambda text: prompts.append(text) or 'y')
    assert main(['down', 'worker', '-C', str(project)]) == 1
    assert prompts == [] and 'tmv down: worker is working or waiting for an answer; nothing was stopped (use --force to stop it anyway)' in capsys.readouterr().err
    next(a for a in agents if a['name'] == 'worker')['agent_status'] = 'idle'
    assert main(['down', 'worker', '-C', str(project)]) == 0
    assert prompts == ['Stop worker? [y/N] ']
    assert [a[3] for a, kw in calls if a[1:3] == ['pane', 'close']] == ['worker']
    assert not any(a[1:3] in (['tab', 'close'], ['server', 'stop']) for a, kw in calls)
    assert 'worker · worker · idle' in capsys.readouterr().err


def test_check_5_named_stop_forced_while_busy(runtime):
    project, calls, *_ = runtime
    conf, _ = shutdown_team(runtime, worker='working')
    rows = team.down(project, 'worker', settings=conf, force=True)
    assert rows[0]['result'] == 'stopped'


def test_check_5_named_agent_tomville_did_not_start(runtime, monkeypatch, capsys):
    project, calls, *_ = runtime
    shutdown_team(runtime)
    ville.write_ville(project, SHUTDOWN_VILLE)
    assert main(['down', 'unrelated', '--yes', '-C', str(project)]) == 1
    assert "tmv down: unrelated wasn't started by Tomville; stop it in its pane" in capsys.readouterr().err
    assert main(['down', 'boss', '--yes', '-C', str(project)]) == 1  # the adopted lead: it was there before tmv up
    assert main(['down', 'nobody', '--yes', '-C', str(project)]) == 0
    assert 'nobody · — · — · not running' in capsys.readouterr().out
    assert not any(a[1:3] in (['agent', 'prompt'], ['pane', 'close']) for a, kw in calls)


def test_named_shutdown_keeps_office_and_other_agents(runtime):
    project, calls, *_ = runtime
    shutdown_team(runtime)
    rows = team.down(project, 'worker')
    assert [r['agent'] for r in rows] == ['worker']
    assert rows[0]['result'] == 'stopped'
    assert team.load_state(project)['office'] is not None
    assert not any(a[1:3] == ['tab', 'close'] for a, kw in calls)


def test_full_shutdown_rechecks_identity_after_confirmation(runtime):
    project, calls, agents, panes, tabs = runtime
    conf, _ = shutdown_team(runtime)
    def approve(rows):
        next(a for a in agents if a['name'] == 'worker')['name'] = 'replacement'
        return True
    rows = team.down(project, settings=conf, agents=True, confirm=approve)
    assert next(r for r in rows if r['agent'] == 'worker')['result'].startswith('FAILED: pane now belongs to replacement')
    assert not any(a[1:3] == ['agent', 'prompt'] and a[3] == 'worker' for a, kw in calls)
    assert 'worker: FAILED' in ' '.join(json.loads((project / team.LAST_DOWN).read_text())['kept'])


def test_full_shutdown_never_stops_a_namesake_of_a_gone_pane(runtime):
    project, calls, *_ = runtime
    conf, _ = shutdown_team(runtime)
    state = team.load_state(project)
    state['agents']['worker']['pane'] = 'gone'
    team.save_state(project, state)
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: True)
    assert next(r for r in rows if r['agent'] == 'worker')['result'] == "not this ville's; kept"
    assert not any(a[1:3] in (['agent', 'prompt'], ['pane', 'close']) and a[3] == 'worker' for a, kw in calls)
    assert 'worker' not in team.load_state(project)['agents']  # the stale record is cleared


def test_shutdown_waits_for_recorded_slow_exit(runtime, monkeypatch, capsys):
    project, calls, agents, panes, tabs = runtime
    conf, _ = shutdown_team(runtime)
    conf.start_timeout = 12
    elapsed = [0.0]
    original = team.run_command
    def run(args, project, **kw):
        if args[1:3] == ['pane', 'process-info'] and args[-1] == 'worker':
            fixture = 'herdr_codex_process.json' if elapsed[0] < 6 else 'herdr_shell_process.json'
            return (FIXTURES / fixture).read_text()
        return original(args, project, **kw)
    monkeypatch.setattr(team, 'run_command', run)
    monkeypatch.setattr(team.time, 'monotonic', lambda: elapsed[0])
    monkeypatch.setattr(team.time, 'sleep', lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: True)
    assert next(r for r in rows if r['agent'] == 'worker')['result'] == 'stopped'
    assert 6 <= elapsed[0] < conf.start_timeout
    assert 'waiting for worker to quit…' in capsys.readouterr().err
    assert any(a == ['herdr', 'pane', 'close', 'worker'] for a, kw in calls)


@pytest.mark.parametrize('timeout', [None, 42])
def test_named_shutdown_uses_default_or_configured_timeout(runtime, monkeypatch, timeout):
    project, *_ = runtime
    conf, _ = shutdown_team(runtime)
    conf.start_timeout = timeout or 120
    waited = []
    monkeypatch.setattr(team, 'wait_shell', lambda project, pane, seconds: waited.append(seconds))
    rows = team.down(project, 'worker', settings=conf if timeout else None)
    assert rows[0]['result'] == 'stopped'
    assert waited == [timeout or 120]


def test_shutdown_timeout_keeps_owned_pane(runtime, monkeypatch):
    project, calls, *_ = runtime
    conf, _ = shutdown_team(runtime)
    def timeout(project, pane, seconds):
        raise OSError(f'shell not ready in {pane}')
    monkeypatch.setattr(team, 'wait_shell', timeout)
    rows = team.down(project, 'worker', settings=conf)
    assert rows[0]['result'].startswith('FAILED: shell not ready')
    assert 'worker' in team.load_state(project)['agents']
    assert not any(a == ['herdr', 'pane', 'close', 'worker'] for a, kw in calls)


def test_stop_herdr_failure_keeps_the_summary_honest(runtime, monkeypatch):
    project, *_ = runtime
    team.write_last_down(project, {'time': 't', 'stopped': [], 'herdr': 'closed'})
    def fail(args, project, **kw):
        raise OSError('herdr server stop: no server')
    monkeypatch.setattr(team, 'run_command', fail)
    with pytest.raises(OSError):
        team.stop_herdr(project)
    assert json.loads((project / team.LAST_DOWN).read_text())['herdr'] == 'kept'


def test_telegram_tab_up_repeat_and_shutdown(runtime):
    project, calls, agents, panes, tabs = runtime
    conf = settings(boss=AgentSpec('boss', 'claude', place='here'))
    conf.telegram['enabled'] = True
    team.up(project, conf)
    commands = [a for a, kw in calls if a[1:3] == ['pane', 'run']]
    assert commands[-1][-1].endswith('telegram run')
    assert '--label' in next(a for a, kw in calls if 'telegram' in a)
    assert team.load_state(project)['telegram']['launched']
    before = len(commands)
    team.up(project, conf)
    assert len([a for a, kw in calls if a[1:3] == ['pane', 'run']]) == before
    team.down(project)
    assert team.load_state(project)['telegram'] is not None
    rows = team.down(project, settings=conf, agents=True, confirm=lambda rows: True)
    assert any(r['agent'] == 'telegram' and r['result'] == 'stopped' for r in rows)
    assert team.load_state(project)['telegram'] is None


def test_up_names_unnamed_adopted_lead_and_records_identity(runtime, monkeypatch):
    project, calls, agents, panes, tabs = runtime
    caller = recorded('herdr_named_agents.json')['result']['agents'][0]
    assert not caller.get('name')
    agents.append(caller)
    monkeypatch.setenv('HERDR_PANE_ID', caller['pane_id'])
    conf = settings(boss=AgentSpec('boss', 'claude', place='here'))
    rows = team.up(project, conf)
    assert rows[0]['result'] == 'lead: boss'
    assert any(a == ['herdr', 'agent', 'rename', caller['pane_id'], 'boss'] for a, kw in calls)
    state = team.load_state(project)
    assert state['lead_pane'] == caller['pane_id']
    assert state['lead_terminal'] == caller['terminal_id']
    assert state['lead_kind'] == 'claude'
    assert not any(a[1:3] == ['agent', 'start'] for a, kw in calls)
    # Once herdr has the name, repeated startup must not rename it again.
    caller['name'] = 'boss'
    calls.clear()
    team.up(project, conf)
    assert not any(a[1:3] == ['agent', 'rename'] for a, kw in calls)


def test_up_reports_adopted_lead_rename_failure(runtime, monkeypatch):
    project, calls, agents, panes, tabs = runtime
    caller = recorded('herdr_named_agents.json')['result']['agents'][0]
    agents.append(caller)
    monkeypatch.setenv('HERDR_PANE_ID', caller['pane_id'])
    original = team.run_command
    def run(args, project, **kw):
        if args[1:3] == ['agent', 'rename']:
            raise OSError('agent name already in use')
        return original(args, project, **kw)
    monkeypatch.setattr(team, 'run_command', run)
    with pytest.raises(OSError, match='name already in use'):
        team.up(project, settings(boss=AgentSpec('boss', 'claude', place='here')))
    assert not (project / team.STATE).exists()


def test_lead_registration_on_start_adopt_repeat_and_shutdown(runtime,monkeypatch):
    from tomville.core import leads
    project,calls,agents,panes,tabs = runtime
    conf = settings(boss=AgentSpec('boss','claude',place='here'),worker=AgentSpec('worker','codex'))
    team.up(project,conf)
    pane = team.load_state(project)['lead_pane']
    assert leads.read() == {pane:str(project)}
    # Re-adopting a live lead repairs a missing entry.
    leads.unregister(project)
    team.up(project,conf)
    assert leads.lookup(pane) == project
    # Adopting a different caller replaces this ville's old pane only.
    agents.append({'name':'boss','agent':'claude','pane_id':'caller','terminal_id':'caller-term'})
    monkeypatch.setenv('HERDR_PANE_ID','caller')
    team.up(project,conf)
    assert leads.read() == {'caller':str(project)}
    team.down(project,settings=conf,agents=True,confirm=lambda rows:False)
    assert leads.lookup('caller') == project
    team.down(project,settings=conf,agents=True,confirm=lambda rows:True)
    assert leads.read() == {}


def test_three_pane_agents_stack_and_resume(runtime, monkeypatch):
    project, calls, agents, *_ = runtime
    agents.append({'name': 'boss', 'agent': 'claude', 'pane_id': 'lead'})
    monkeypatch.setenv('HERDR_PANE_ID', 'lead')
    original = team.run_command
    def run(args, project, **kw):
        raw = original(args, project, **kw)
        if args[1:3] == ['pane', 'split']:
            data = json.loads(raw)
            data['result']['pane']['pane_id'] = 'worker-' + str(sum(a[1:3] == ['pane', 'split'] for a, _ in calls))
            return json.dumps(data)
        return raw
    monkeypatch.setattr(team, 'run_command', run)
    conf = settings(boss=AgentSpec('boss', 'claude', place='here'), **{
        name: AgentSpec(name, 'codex', place='pane') for name in ('one', 'two', 'three')})
    rows = team.up(project, conf)
    assert all(r['result'] == 'started' for r in rows[1:4])
    splits = [a for a, _ in calls if a[1:3] == ['pane', 'split']]
    assert [a[3:6] for a in splits] == [
        ['lead', '--direction', 'right'],
        ['worker-1', '--direction', 'down'],
        ['worker-2', '--direction', 'down']]
    team.up(project, conf)
    assert len([a for a, _ in calls if a[1:3] == ['pane', 'split']]) == 3
    conf.agents['four'] = AgentSpec('four', 'codex', place='pane')
    team.up(project, conf)
    assert [a for a, _ in calls if a[1:3] == ['pane', 'split']][-1][3:6] == ['worker-3', '--direction', 'down']


@pytest.mark.parametrize('error', [
    (FIXTURES / 'herdr_pane_split_usage.txt').read_text(),
    "error: unexpected argument '--direction' found\nUsage: herdr pane split <pane_id>",
    "herdr agent start: error: invalid value 'bad' for '--kind'",
])
def test_usage_error_takes_precedence_over_detection(runtime, monkeypatch, error):
    from tomville.core.herdr_cli import TESTED_RANGE
    project, *_ = runtime
    monkeypatch.setattr(team.shutil, 'which', lambda kind: None)
    fix = team.detection(project, AgentSpec('worker', 'codex'), error=error)['fix']
    assert fix.startswith('tmv and herdr disagree on `herdr ')
    assert f'tested {TESTED_RANGE}' in fix
    assert 'herdr --version' in fix
    assert 'agent explain' not in fix


# --- a Codex-only team: the secretary is configured and started like a worker (#139) ----------

def test_codex_only_wizard_gives_a_codex_secretary_with_the_cli_default_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(team.shutil, 'which', lambda name: None if name == 'claude' else f'/bin/{name}')  # no Claude Code
    monkeypatch.setattr(ville, 'run_command', lambda args, project: 'me@example.invalid\n')
    defaults: dict[str, str] = {}
    script = iter(['V', 'lead', 'boss', 'w1', 'codex', None, 'codex', None, None, 'yes', 'codex', None, None])

    def ask(question: str, default: str) -> str:
        defaults[question] = default
        value = next(script, None)
        return default if value is None else value

    a = ville.ask_answers(tmp_path, None, ask)
    assert a.agent_specs['secretary'] == {'kind': 'codex', 'model': '', 'place': 'tab', 'role': 'secretary',
                                          'email': 'me@example.invalid'}
    assert defaults['Kind of agent for secretary (' + ', '.join(ville.KINDS) + ', or any kind herdr knows)'] == 'claude'
    assert defaults["Model for secretary (empty = the CLI's default)"] == ''  # haiku only for a claude secretary
    assert not any('Haiku' in question for question in defaults)


def test_claude_secretary_model_defaults_to_haiku(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ville, 'run_command', lambda args, project: '')
    a = ville.ask_answers(tmp_path, None, lambda question, default: 'lead' if question.startswith('Team shape') else default)
    assert a.agent_specs['secretary']['model'] == ville.SECRETARY_MODEL and a.agent_specs['secretary']['kind'] == 'claude'


def test_codex_secretary_starts_like_a_worker(runtime: tuple) -> None:
    project, calls, *_ = runtime
    conf = settings(worker=AgentSpec('worker', 'codex'),
                    secretary=AgentSpec('secretary', 'codex', place='tab', role='secretary', email='me@example.invalid'))
    rows = team.up(project, conf)
    assert [r['result'] for r in rows] == ['started', 'started', 'open']
    start = next(a for a, kw in calls if a[1:4] == ['agent', 'start', 'secretary'])
    assert start[start.index('--kind') + 1] == 'codex' and '--model' not in start  # the CLI's default model
    prompt = next(a for a, kw in calls if a[0] == 'tmv' and a[3:5] == ['send', 'secretary'])
    assert 'Secretary part of the Tomville rules in AGENTS.md' in prompt[5]


def test_doctor_says_how_to_fix_a_missing_secretary_cli(runtime: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    from tomville.core import doctor
    project, calls, *_ = runtime

    async def empty_agents() -> list:
        return []

    monkeypatch.setattr(doctor, 'agent_list', empty_agents)
    monkeypatch.setattr(doctor, 'run_command', lambda *a: '')
    monkeypatch.setattr(doctor.shutil, 'which', lambda kind: None if kind == 'claude' else f'/bin/{kind}')
    monkeypatch.setattr(team.shutil, 'which', lambda kind: None if kind == 'claude' else f'/bin/{kind}')
    (project / 'TASKS.md').write_text('| id | title | status | agent |\n')
    conf = settings(secretary=AgentSpec('secretary', 'claude', place='tab', role='secretary'))
    conf.source = 'tasks-md'
    report = next(c for c in doctor.diagnose(project, conf)['checks'] if c['name'] == 'Detection secretary')
    assert 'Install claude and add it to PATH, or set `[agents.secretary] kind` to a CLI you have' in report['fix']


def test_up_command_writes_agents_md_first(runtime: tuple, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project, calls, *_ = runtime
    (project / 'CLAUDE.md').write_text('# Mine\n')
    ville.write_ville(project, {'team': {'shape': 'lead', 'lead': 'boss'}, 'board': {'source': 'tasks-md'},
                                'agents': {'boss': {'kind': 'codex', 'place': 'here'},
                                           'secretary': {'kind': 'codex', 'place': 'tab', 'role': 'secretary'}}})
    main(['up', '-C', str(project)])
    assert 'rules: written to AGENTS.md, CLAUDE.md' in capsys.readouterr().err
    assert '### Secretary' in (project / 'AGENTS.md').read_text()
    assert (project / 'CLAUDE.md').read_text() == '@AGENTS.md\n\n# Mine\n'


# #155: replay startup only; these tests never invoke a real herdr or Codex process.
Runtime = tuple[Path, list[tuple[list[str], dict[str, object]]], list[dict[str, object]],
                list[dict[str, object]], list[dict[str, object]]]


@pytest.mark.parametrize('kind,model,expected', [
    ('codex', '', ['--', '--no-daemon']),
    ('codex', 'a model', ['--', '--no-daemon', '--model', 'a model']),
    ('claude', '', []),
    ('claude', 'a model', ['--', '--model', 'a model']),
])
def test_codex_start_owns_its_hook_environment(runtime: Runtime, kind: str, model: str, expected: list[str]) -> None:
    project, calls, _, _, _ = runtime
    rows = team.up(project, settings(boss=AgentSpec('boss', kind, model=model, place='here')))
    assert rows[0]['result'] == 'started'
    start = next(args for args, _ in calls if args[1:3] == ['agent', 'start'])
    assert (start[start.index('--'):] if '--' in start else []) == expected


@pytest.mark.parametrize('mode', ['started', 'adopted', 'reused'])
def test_up_pins_the_lead_session_without_repinning_daemon_metadata(
        runtime: Runtime, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    project, _, agents, _, _ = runtime
    session = recorded('herdr_named_agents.json')['result']['agents'][1]['agent_session']
    lead = {'name': 'boss', 'agent': 'codex', 'agent_status': 'idle', 'pane_id': 'lead-pane',
            'terminal_id': 'lead-terminal', 'agent_session': session}
    conf = settings(boss=AgentSpec('boss', 'codex', place='here'))
    original = team.run_command

    def with_session(args: list[str], project: Path, **kwargs: object) -> str:
        if args[1:3] == ['pane', 'process-info'] and kwargs.get('timeout') == 5:
            process = recorded('herdr_codex_process.json')
            process['result']['process_info']['foreground_processes'][0]['argv'].append('--no-daemon')
            return json.dumps(process)
        result = original(args, project, **kwargs)
        if args[1:3] == ['agent', 'start']:
            agents[-1]['agent_session'] = session
        return result

    monkeypatch.setattr(team, 'run_command', with_session)
    if mode != 'started':
        agents.append(lead)
        if mode == 'adopted':
            monkeypatch.setenv('HERDR_PANE_ID', 'lead-pane')
    team.up(project, conf)
    pinned = team.load_state(project)['lead_session_id']
    assert pinned == session['value']
    # Reproduce SessionStart overwriting herdr's view while the pane/terminal stays the same.
    agents[0]['agent_session'] = dict(session, value='worker-session-from-daemon')
    team.up(project, conf)
    assert team.load_state(project)['lead_session_id'] == pinned


def test_pin_changes_only_for_a_replacement_identity_or_fresh_launch(tmp_path: Path) -> None:
    state: dict[str, object] = {'lead_pane': 'pane', 'lead_terminal': 'terminal', 'lead_session_id': 'lead-session'}
    agent: dict[str, object] = {'pane_id': 'pane', 'terminal_id': 'terminal',
                               'agent_session': {'kind': 'id', 'value': 'new-session'}}
    team.pin_lead_session(tmp_path, state, agent)
    assert state['lead_session_id'] == 'lead-session'
    team.pin_lead_session(tmp_path, state, agent, fresh=True)
    assert state['lead_session_id'] == 'new-session'
    agent['terminal_id'] = 'replacement-terminal'
    agent['agent_session'] = {'kind': 'id', 'value': 'replacement-session'}
    team.pin_lead_session(tmp_path, state, agent)
    assert state['lead_session_id'] == 'replacement-session'
    agent['pane_id'] = 'replacement-pane'
    agent['agent_session'] = {'kind': 'unavailable'}
    team.pin_lead_session(tmp_path, state, agent)
    assert 'lead_session_id' not in state  # never retain an old pin for a different lead


@pytest.mark.parametrize('mode', ['daemon', 'unavailable'])
def test_up_does_not_pin_an_unverified_existing_codex_lead(
        runtime: Runtime, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    project, _, agents, _, _ = runtime
    session = recorded('herdr_named_agents.json')['result']['agents'][1]['agent_session']
    agents.append({'name': 'boss', 'agent': 'codex', 'agent_status': 'idle', 'pane_id': 'lead-pane',
                   'terminal_id': 'lead-terminal', 'agent_session': session})
    original = team.run_command

    def process_info(args: list[str], project: Path, **kwargs: object) -> str:
        if args[1:3] == ['pane', 'process-info'] and kwargs.get('timeout') == 5:
            if mode == 'unavailable':
                raise OSError('process info unavailable')
            return (FIXTURES / 'herdr_codex_process.json').read_text()  # no --no-daemon
        return original(args, project, **kwargs)

    monkeypatch.setattr(team, 'run_command', process_info)
    team.up(project, settings(boss=AgentSpec('boss', 'codex', place='here')))
    assert 'lead_session_id' not in team.load_state(project)


@pytest.mark.parametrize('branch_exists', [False, True])
def test_pane_worker_uses_project_worktree(
        runtime: tuple, monkeypatch: pytest.MonkeyPatch, branch_exists: bool) -> None:
    project, calls, agents, panes, tabs = runtime
    original = team.run_command

    def run(args: list[str], project: Path, **kw: object) -> str:
        if args[:3] == ['git', 'branch', '--list']:
            return '  worker' if branch_exists else ''
        return original(args, project, **kw)

    monkeypatch.setattr(team, 'run_command', run)
    path = team.worktree_path(project, 'worker')
    assert path == project / '.tomville/worktrees/worker'
    team.make_place(project, AgentSpec('worker', 'codex', place='pane'), 'lead')
    checkout = ['worker'] if branch_exists else ['-b', 'worker']
    git_call = ['git', 'worktree', 'add', str(path), *checkout]
    split_call = ['herdr', 'pane', 'split', 'lead', '--direction', 'right', '--cwd', str(path), '--no-focus']
    assert [args for args, kw in calls if args in (git_call, split_call)] == [git_call, split_call]
    assert not any(args[:2] == ['git', 'switch'] for args, kw in calls)
    calls.clear()
    path.mkdir()
    team.make_place(project, AgentSpec('worker', 'codex', place='pane'), 'lead', 'previous')
    assert not any(args[:3] == ['git', 'worktree', 'add'] for args, kw in calls)
    assert any(args[1:4] == ['pane', 'split', 'previous'] and args[args.index('--cwd') + 1] == str(path)
               for args, kw in calls)


def test_new_worktree_has_project_path(runtime: tuple) -> None:
    project, calls, agents, panes, tabs = runtime
    team.make_place(project, AgentSpec('worker', 'codex', branch='feature'), 'lead')
    created = next(args for args, kw in calls if args[1:3] == ['worktree', 'create'])
    assert created[created.index('--path') + 1] == str(team.worktree_path(project, 'worker'))
    assert created[created.index('--branch') + 1] == 'feature'


@pytest.mark.parametrize('branch_exists', [False, True])
def test_pane_checkout_keeps_lead_branch(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, branch_exists: bool) -> None:
    def git(*args: str) -> str:
        return subprocess.run(['git', *args], cwd=tmp_path, text=True, capture_output=True, check=True).stdout.strip()

    git('init', '-b', 'lead')
    git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '--allow-empty', '-m', 'initial')
    if branch_exists:
        git('branch', 'feature')
    splits: list[tuple[str, ...]] = []

    def recorded_split(project: Path, *args: str, timeout: int = 30) -> dict[str, object]:
        splits.append(args)
        return recorded('herdr_pane_split.json')['result']

    monkeypatch.setattr(team, 'herdr', recorded_split)
    spec = AgentSpec('worker', 'codex', place='pane', branch='feature')
    team.make_place(tmp_path, spec, 'lead-pane')
    path = team.worktree_path(tmp_path, 'worker')
    assert git('branch', '--show-current') == 'lead'
    assert git('-C', str(path), 'branch', '--show-current') == 'feature'
    (path / 'unfinished.txt').write_text('keep worker changes')
    team.make_place(tmp_path, spec, 'lead-pane')
    assert (path / 'unfinished.txt').read_text() == 'keep worker changes'
    assert git('branch', '--show-current') == 'lead'
    assert all(args[args.index('--cwd') + 1] == str(path) for args in splits)


@pytest.mark.parametrize('location', ['external', 'main'])
def test_pane_reuses_branch_already_checked_out(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, location: str) -> None:
    project = tmp_path / 'project'
    project.mkdir()

    def git(*args: str) -> str:
        return subprocess.run(['git', *args], cwd=project, text=True, capture_output=True, check=True).stdout.strip()

    git('init', '-b', 'lead')
    git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '--allow-empty', '-m', 'initial')
    existing = tmp_path / 'old checkout' if location == 'external' else project
    if location == 'external':
        git('worktree', 'add', str(existing), '-b', 'feature')
    else:
        git('switch', '-c', 'feature')
    before_branch = git('branch', '--show-current')
    before_worktrees = git('worktree', 'list', '--porcelain')
    (existing / 'unfinished.txt').write_text('keep existing work')
    calls: list[list[str]] = []
    splits: list[tuple[str, ...]] = []
    original = team.run_command

    def run(args: list[str], project: Path, **kwargs: object) -> str:
        calls.append(args)
        return original(args, project, **kwargs)

    def recorded_split(project: Path, *args: str, timeout: int = 30) -> dict[str, object]:
        splits.append(args)
        return recorded('herdr_pane_split.json')['result']

    monkeypatch.setattr(team, 'run_command', run)
    monkeypatch.setattr(team, 'herdr', recorded_split)
    for _ in range(2):
        team.make_place(project, AgentSpec('worker', 'codex', place='pane', branch='feature'), 'lead-pane')
    assert all(args[args.index('--cwd') + 1] == str(existing) for args in splits)
    assert not any(args[:3] == ['git', 'worktree', 'add'] for args in calls)
    assert not team.worktree_path(project, 'worker').exists()
    assert git('branch', '--show-current') == before_branch
    assert git('worktree', 'list', '--porcelain') == before_worktrees
    assert (existing / 'unfinished.txt').read_text() == 'keep existing work'


def test_up_can_keep_office_in_callers_pane(runtime: tuple) -> None:
    project, calls, agents, panes, tabs = runtime
    rows = team.up(project, settings(boss=AgentSpec('boss', 'claude', place='here')), open_office=False)
    assert rows[0]['result'] == 'started'
    assert not any(row['agent'] == 'office' for row in rows)
    assert not any(args[1:3] == ['tab', 'create'] and 'office' in args for args, kw in calls)


def test_up_only_starts_selected_worker_and_keeps_lead(runtime: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    project, calls, agents, panes, tabs = runtime
    lead = recorded('herdr_named_agents.json')['result']['agents'][0]
    lead.update(name='boss', pane_id='lead-pane', agent_status='idle')
    agents.append(lead)
    outsider = dict(lead, name='outside', pane_id='caller-pane')
    agents.append(outsider)
    monkeypatch.setenv('HERDR_PANE_ID', 'caller-pane')
    conf = settings(boss=AgentSpec('boss', 'claude', place='here'),
                    selected=AgentSpec('selected', 'codex', place='pane'),
                    absent=AgentSpec('absent', 'claude'))
    rows = team.up(project, conf, open_office=False, only='selected')
    assert [row['agent'] for row in rows] == ['selected']
    assert rows[0]['result'] == 'started'
    assert [args[3] for args, kw in calls if args[1:3] == ['agent', 'start']] == ['selected']
    assert not any(args[1:3] == ['agent', 'rename'] for args, kw in calls)
    split = next(args for args, kw in calls if args[1:3] == ['pane', 'split'])
    assert split[3] == 'lead-pane'
    assert conf.lead == 'boss'


STOPPED = (FIXTURES / 'herdr_status_server_stopped.txt').read_text().strip()


@pytest.mark.parametrize('reply, stopped', [
    (OSError('herdr status server: ' + STOPPED), True),
    (OSError('herdr status server: status: not running'), True),
    ('{"error": {"code": "server_not_running", "message": "no server"}}', True),
    ('{"running": false, "socket_path": "/tmp/herdr-fixture.sock"}', True),
    ((FIXTURES / 'herdr_status_server.json').read_text(), False),  # running
    (OSError('herdr status server: herdr server is not running or cannot be reached at /tmp/herdr.sock'), False),
    (OSError('herdr status server: permission denied'), False),
    (FileNotFoundError('herdr'), False),  # not installed: can't tell
    (subprocess.TimeoutExpired(['herdr'], 5), False),
    ('{"error": {"code": "protocol_mismatch"}}', False),
    ('not json', False),
])
def test_server_stopped_only_when_herdr_clearly_says_so(tmp_path, monkeypatch, reply, stopped):
    def run(args, project, **kw):
        assert args == ['herdr', 'status', 'server', '--json']
        if isinstance(reply, BaseException):
            raise reply
        return reply
    monkeypatch.setattr(team, 'run_command', run)
    assert team.server_stopped(tmp_path) is stopped
