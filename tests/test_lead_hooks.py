"""CLI-specific hook installation and compatible Codex payloads; no live agents or real config."""
from __future__ import annotations

import copy
import io
import json
from pathlib import Path

import pytest

from tomville.cli import main
from tomville.core import approvals as ap, messages, team, ville
from tomville.core.settings import OfficeSettings, load_settings

CONTRACTS = json.loads((Path(__file__).parent / 'fixtures/codex_hook_contracts.json').read_text())


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def fake_home() -> Path:
        return tmp_path / 'home'

    monkeypatch.setattr(Path, 'home', fake_home)
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'global.toml'))
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setenv('HERDR_PANE_ID', 'lead-pane')
    return tmp_path


def configure(project: Path, kind: str) -> OfficeSettings:
    ville.write_ville(project, {'team': {'shape': 'lead', 'lead': 'boss'},
                               'board': {'source': 'tasks-md'}, 'agents': {'boss': {'kind': kind}},
                               'telegram': {'enabled': True, 'approvals': True, 'id': 'fixture149'}})
    team.save_state(project, {'agents': {}, 'lead_pane': 'lead-pane', 'lead_kind': kind,
                              'lead_session_id': 'fixture-codex-session'})
    return load_settings(project)


@pytest.mark.parametrize('kind', ['claude', 'codex'])
def test_setup_actual_kind_preserves_hooks_and_is_idempotent(
        project: Path, kind: str, capsys: pytest.CaptureFixture[str]) -> None:
    configure(project, kind)
    target = ville.claude_settings_path() if kind == 'claude' else ville.codex_hooks_path()
    target.parent.mkdir(parents=True)
    startup = {'matcher': 'startup', 'hooks': [{'type': 'command', 'command': 'herdr integration hook', 'timeout': 5}]}
    unrelated = {'matcher': 'Edit', 'hooks': [{'type': 'command', 'command': 'echo user hook'}]}
    target.write_text(json.dumps({'hooks': {'SessionStart': [startup], 'PreToolUse': [unrelated]}}))
    config = target.parent / 'config.toml'
    original = '[features]\nhooks = false\n[hooks.state."fixture:SessionStart:0:0"]\ntrusted_hash = "keep-exactly"\n'
    config.write_text(original)
    assert main(['setup', '--yes', '-C', str(project)]) == 0
    out = capsys.readouterr().out
    assert f'hook: added in {target}' in out
    data = json.loads(target.read_text())
    assert data['hooks']['SessionStart'] == [startup] and data['hooks']['PreToolUse'][0] == unrelated
    assert len(data['hooks']['PreToolUse']) == (3 if kind == 'claude' else 2)
    assert data['hooks']['PermissionRequest'][0]['hooks'][0]['timeout'] == 660
    assert data['hooks']['Stop'][0]['hooks'][0]['command'] == 'tmv hook stop'
    if kind == 'codex':
        assert 'PermissionDenied' not in data['hooks']
        assert 'dialog answers are off' in out and 'denial notices are off' in out and '/hooks' in out
        assert 'enable [features] hooks = true' in out
        assert not ville.claude_settings_path().exists()
    else:
        assert data['hooks']['PermissionDenied'][0]['hooks'][0]['command'] == 'tmv hook permission-denied'
        assert 'dialog answers are off' not in out and not ville.codex_hooks_path().exists()
    before = target.read_bytes()
    assert main(['setup', '--yes', '-C', str(project)]) == 0
    assert f'hook: unchanged in {target}' in capsys.readouterr().out
    assert target.read_bytes() == before and config.read_text() == original


def test_codex_ignores_claude_override(project: Path) -> None:
    configure(project, 'codex')
    override = project / 'explicit-claude.json'
    assert main(['setup', '--yes', '--claude-settings', str(override), '-C', str(project)]) == 0
    assert ville.codex_hooks_path().exists() and not override.exists()


def test_other_kind_warns_and_installs_nothing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    configure(project, 'goose')  # no built-in file: the generic reasons
    assert main(['setup', '--yes', '-C', str(project)]) == 0
    text = capsys.readouterr().out
    for feature in ('approval routing', 'denial notices', 'dialog answers', 'final-text questions', 'agent-prompt logging'):
        assert any('lead goose: no hooks' in line and feature in line for line in text.splitlines())
    assert not ville.claude_settings_path().exists() and not ville.codex_hooks_path().exists()


def test_gemini_lead_notices_show_the_missing_reasons(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # #163: a built-in file with no hooks says why, one line per missing feature.
    configure(project, 'gemini')
    assert main(['setup', '--yes', '-C', str(project)]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith('lead gemini:')]
    assert lines and all(line.startswith('lead gemini: no hooks; ') and line.endswith('not checked yet for gemini (hook probe: #161)')
                         for line in lines)
    assert len(lines) == len(set(lines))
    assert not ville.claude_settings_path().exists() and not ville.codex_hooks_path().exists()


@pytest.mark.parametrize('kind', ['codex', 'gemini'])
def test_up_warns_without_installing_hooks(project: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str], kind: str) -> None:
    configure(project, kind)

    def no_agents(project: Path, settings: OfficeSettings) -> list[dict[str, str]]:
        return []

    monkeypatch.setattr(team, 'up', no_agents)
    assert main(['up', '-C', str(project)]) == 0
    assert f'lead {kind}:' in capsys.readouterr().err
    assert not ville.claude_settings_path().exists() and not ville.codex_hooks_path().exists()


def test_codex_installer_refuses_invalid_file(project: Path) -> None:
    target = ville.codex_hooks_path()
    target.parent.mkdir(parents=True)
    target.write_text('{broken')
    with pytest.raises(ValueError):
        ville.install_hook(target, 'codex')
    assert target.read_text() == '{broken'


def clock() -> float:
    return 100.0


@pytest.mark.parametrize('behavior', ['allow', 'deny', 'timeout'])
@pytest.mark.parametrize('tool_input', ['patch', 'scalar', 'array'])
def test_codex_permission_round_trip(project: Path, behavior: str, tool_input: str) -> None:
    configure(project, 'codex')
    payload = copy.deepcopy(CONTRACTS['permission-request'])
    payload['cwd'] = str(project)
    if tool_input == 'scalar':
        payload.update(tool_name='mcp__fixture__read', tool_input='example.md')
    elif tool_input == 'array':
        payload.update(tool_name='mcp__fixture__read', tool_input=['example.md'])
    out = io.StringIO()
    now = [100.0]

    def current_time() -> float:
        return now[0]

    def answer(seconds: float) -> None:
        file = next((project / ap.DIRECTORY).glob('*.json'))
        with ap.locked(project, file.stem) as data:
            assert data['payload'] == payload  # show exact tool input, not a lossy conversion
            if behavior == 'timeout':
                now[0] = 701.0
            else:
                data.update(status='answered', answer={'behavior': behavior, 'reason': 'Tom declined'})

    assert ap.hook('permission-request', io.StringIO(json.dumps(payload)), out=out,
                   clock=current_time, sleep=answer) == 0
    response = json.loads(out.getvalue())['hookSpecificOutput']
    assert response['hookEventName'] == 'PermissionRequest'
    decision = response['decision']
    assert decision['behavior'] == ('allow' if behavior == 'allow' else 'deny')
    assert set(decision) <= {'behavior', 'message'}  # Codex rejects Claude's optional permission mutation fields


def test_codex_pre_tool_use_logs_same_payload(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configure(project, 'codex')
    payload = copy.deepcopy(CONTRACTS['pre-tool-use'])
    payload['cwd'] = str(project)

    def sender() -> str:
        return 'boss'

    monkeypatch.setattr(messages, 'sender_name', sender)
    assert messages.claude_hook(io.StringIO(json.dumps(payload))) == 0
    found = messages.LogFollower(messages.log_path(project)).read_new()
    assert len(found) == 1 and found[0].sender == 'boss' and found[0].to == 'worker'
    assert found[0].text == 'Check the tests'


@pytest.mark.parametrize('text', ['Which check should I run next?', None])
def test_codex_stop_question_and_nullable_message(project: Path, text: str | None) -> None:
    configure(project, 'codex')
    payload = copy.deepcopy(CONTRACTS['stop'])
    payload.update(cwd=str(project), last_assistant_message=text)
    out = io.StringIO()
    assert ap.hook('stop', io.StringIO(json.dumps(payload)), out=out, clock=clock) == 0
    requests = list((project / ap.DIRECTORY).glob('*.json'))
    assert len(requests) == (1 if text else 0)
    assert out.getvalue() == ''
    if text:
        assert json.loads(requests[0].read_text())['payload']['last_assistant_message'] == text


@pytest.mark.parametrize('identity', ['worker-pane', 'subagent'])
def test_codex_workers_and_subagents_never_get_telegram_requests(
        project: Path, monkeypatch: pytest.MonkeyPatch, identity: str) -> None:
    configure(project, 'codex')
    payload = copy.deepcopy(CONTRACTS['permission-request'])
    payload['cwd'] = str(project)
    if identity == 'worker-pane':
        monkeypatch.setenv('HERDR_PANE_ID', identity)
    else:
        payload['agent_id'] = 'child-thread'
    out = io.StringIO()
    assert ap.hook('permission-request', io.StringIO(json.dumps(payload)), out=out, clock=clock) == 0
    assert not list((project / ap.DIRECTORY).glob('*.json')) and not out.getvalue()


def test_setup_reports_feature_gaps_even_without_hook_step(project: Path) -> None:
    settings = configure(project, 'codex')
    lines: list[str] = []
    assert ville.run_steps(project, settings, (), ville.claude_settings_path(), say=lines.append) == 0
    assert any('denial notices are off' in line for line in lines)
    assert any('dialog answers are off' in line for line in lines)
    assert not ville.codex_hooks_path().exists()


@pytest.mark.parametrize('event', ['permission-request', 'stop'])
@pytest.mark.parametrize('problem', ['worker-env', 'wrong-session', 'missing-session', 'missing-pin', 'bad-pin', 'claude-lead'])
def test_codex_daemon_identity_mismatch_never_creates_a_request(
        project: Path, monkeypatch: pytest.MonkeyPatch, event: str, problem: str) -> None:
    configure(project, 'codex')
    payload = copy.deepcopy(CONTRACTS[event])
    payload['cwd'] = str(project)
    state = team.load_state(project)
    if problem == 'worker-env':
        monkeypatch.setenv('HERDR_PANE_ID', 'worker-pane')
    elif problem == 'wrong-session':
        payload['session_id'] = 'worker-session-from-daemon'
    elif problem == 'missing-session':
        payload.pop('session_id')
    elif problem == 'missing-pin':
        state.pop('lead_session_id')
    elif problem == 'bad-pin':
        state['lead_session_id'] = {'value': 'fixture-codex-session'}
    else:
        # A Codex worker inherits a Claude lead's pane; matching IDs alone must not be enough.
        configure(project, 'claude')
        state = team.load_state(project)
    team.save_state(project, state)
    out = io.StringIO()

    def no_wait(seconds: float) -> None:
        pytest.fail('mismatched sessions must not enter the Telegram answer loop')

    assert ap.hook(event, io.StringIO(json.dumps(payload)), out=out, clock=clock, sleep=no_wait) == 0
    assert not out.getvalue() and not list((project / ap.DIRECTORY).glob('*.json'))
    assert not messages.log_path(project).exists()
    assert team.load_state(project) == state  # hooks cannot learn a new identity from the caller
