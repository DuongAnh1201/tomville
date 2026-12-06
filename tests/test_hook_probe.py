"""Verification gates and record-only probe lifecycle, using only fixtures and temp homes."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import io
import json
from pathlib import Path
import sys

import pytest

from tomville import cli
from tomville.core import approvals, clis, probe, team, ville
from tomville.core.settings import OfficeSettings, load_settings

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/hook_probe.json').read_text())


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def home() -> Path:
        return tmp_path / 'home'

    monkeypatch.setattr(Path, 'home', home)
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'global.toml'))
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setenv('HERDR_PANE_ID', 'lead-pane')
    ville.write_ville(tmp_path, {'team': {'lead': 'boss'}, 'board': {'source': 'tasks-md'},
                               'agents': {'boss': {'kind': 'claude'}, 'probe-target': {'kind': 'codex'}},
                               'telegram': {'enabled': True, 'approvals': True}})
    team.save_state(tmp_path, {'agents': {}, 'lead_pane': 'lead-pane', 'lead_kind': 'claude'})

    def no_herdr(*args: object, **kwargs: object) -> dict[str, object]:
        pytest.fail('no live herdr calls')

    monkeypatch.setattr(team, 'herdr', no_herdr)
    return tmp_path


def recording(project: Path, name: str = 'pass') -> dict[str, object]:
    value = deepcopy(FIXTURE['recordings'][name])
    value['payload']['cwd'] = str(project)
    value['payload'] = json.dumps(value['payload'])
    return value


def test_verified_is_opt_in_and_never_in_default() -> None:
    assert clis.load('claude').verified and clis.load('codex').verified
    assert not clis.load('unknown-fixture-cli').verified
    assert not clis.parse('fixture', '').verified
    safe = 'model_flag = "--model"\nowner_check = "pane"\nstart_args = []\n'
    for extra in ('verified = true', 'verified = false'):
        with pytest.raises(ValueError, match='only safe values'):
            clis.check_default(safe + extra)
    with pytest.raises(ValueError, match='verified must be a boolean'):
        clis.parse('fixture', 'verified = "true"')


def unverify(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    load = clis.load

    def changed(name: str | None) -> clis.CliProfile:
        profile = load(name)
        return replace(profile, verified=False) if name == kind else profile

    monkeypatch.setattr(clis, 'load', changed)


def test_unverified_install_skips_answers_and_guard_but_keeps_notices(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    unverify(monkeypatch, 'claude')
    target = ville.claude_settings_path()
    assert ville.install_hook(target) == 'added'
    data = json.loads(target.read_text())['hooks']
    assert 'PermissionRequest' not in data
    assert 'PreToolUse' not in data
    assert 'Stop' in data and 'PermissionDenied' in data
    notices = ville.hook_notices(load_settings(project))
    assert any('approval routing unavailable (hooks not verified' in line for line in notices)
    assert any('dialog answers unavailable (hooks not verified' in line for line in notices)


@pytest.mark.parametrize('feature', ['permission-request', 'ask-user-question', 'stop', 'permission-denied'])
def test_unverified_runtime_refuses_answers_but_keeps_notices(
        project: Path, monkeypatch: pytest.MonkeyPatch, feature: str) -> None:
    unverify(monkeypatch, 'claude')
    contracts = json.loads((Path(__file__).parent / 'fixtures/claude_hook_contracts.json').read_text())
    payload = contracts[feature]
    payload['cwd'] = str(project)
    output = io.StringIO()

    def no_wait(seconds: float) -> None:
        pytest.fail('unverified hooks must not wait for answers')

    assert approvals.hook(feature, io.StringIO(json.dumps(payload)), out=output, sleep=no_wait) == 0
    assert output.getvalue() == ''
    files = list((project / approvals.DIRECTORY).glob('*.json'))
    assert len(files) == (0 if feature in clis.ANSWER_HOOKS else 1)


@pytest.mark.parametrize(('name', 'reason'), [
    ('pass', ''), ('wrong-pane', 'pane mismatch'), ('missing-session', 'missing session_id'),
    ('unknown-format', 'unknown answer format'),
])
def test_recorded_contract_checks(project: Path, name: str, reason: str) -> None:
    profile = clis.load('codex')
    if name == 'unknown-format':
        profile = replace(profile, answer_format='unchecked-json')
    problems = probe.check_record(profile, recording(project, name), project, FIXTURE['expected_pane'])
    assert (not problems) if not reason else any(reason in problem for problem in problems)


def test_bad_payload_cwd_and_event_fail(project: Path) -> None:
    value = recording(project)
    value['payload'] = 'not JSON'
    assert 'does not decode' in probe.check_record(clis.load('codex'), value, project, 'target-pane')[0]
    value['payload'] = json.dumps({'cwd': str(project.parent), 'session_id': 's', 'hook_event_name': 'Stop'})
    problems = probe.check_record(clis.load('codex'), value, project, 'target-pane')
    assert any('outside the project' in p for p in problems) and any('event' in p for p in problems)


def test_recorder_is_silent_private_and_never_answers(
        project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    target = ville.codex_hooks_path()
    directory, token = probe.install(project, clis.load('codex'), target)
    monkeypatch.setenv('HERDR_PANE_ID', 'target-pane')
    value = recording(project)
    monkeypatch.setattr(sys, 'stdin', io.StringIO(value['payload']))
    assert cli.main(['hook', 'probe-record', '--probe-project', str(project), '--kind', 'codex',
                     '--run', token, '--feature', 'permission-request']) == 0
    files = list(directory.glob(f'record-{token}-*.json'))
    assert len(files) == 1 and files[0].stat().st_mode & 0o777 == 0o600
    assert json.loads(files[0].read_text())['pane'] == 'target-pane'
    assert capsys.readouterr().out == ''
    assert not (project / approvals.DIRECTORY).exists()
    probe.restore(directory)
    assert probe.record(project, 'codex', token, 'permission-request', io.StringIO('{}')) == 0
    assert len(list(directory.glob('record-*.json'))) == 1
    assert not target.exists()


@pytest.mark.parametrize('result', ['pass', 'wrong-pane', 'interrupt', 'error'])
def test_probe_restores_exact_backup_on_every_exit(
        project: Path, monkeypatch: pytest.MonkeyPatch, result: str) -> None:
    target = ville.codex_hooks_path()
    ville.install_hook(target, 'codex')
    data = json.loads(target.read_text())
    startup = {'hooks': [{'type': 'command', 'command': 'herdr integration hook'}]}
    data['hooks']['SessionStart'] = [startup]
    target.write_text(json.dumps(data, separators=(',', ':')))
    original = target.read_bytes()
    config = target.parent / 'config.toml'
    config.write_text('[hooks.state.fixture]\ntrusted_hash="unchanged"\n')
    config_before = config.read_bytes()
    calls: list[str] = []
    lines: list[str] = []

    def herdr(root: Path, *args: str) -> dict[str, object]:
        calls.append('herdr')
        assert args == ('agent', 'list') and root == project
        return FIXTURE['agent_list']

    monkeypatch.setattr(team, 'herdr', herdr)

    def ask(question: str) -> str:
        if '[y/N]' in question:
            assert not calls
            assert target.read_bytes() == original
            return 'yes'
        assert probe.MARKER in target.read_text()
        assert 'tmv hook permission-request' not in target.read_text()
        assert json.loads(target.read_text())['hooks']['SessionStart'] == [startup]
        if result == 'interrupt':
            raise KeyboardInterrupt
        if result == 'error':
            raise EOFError
        state = json.loads((project / probe.DIRECTORY / 'codex/state.json').read_text())
        value = recording(project, result)
        monkeypatch.setenv('HERDR_PANE_ID', value['pane'])
        probe.record(project, 'codex', state['run'], 'permission-request', io.StringIO(value['payload']))
        return 'probe-target'

    if result in ('interrupt', 'error'):
        with pytest.raises(KeyboardInterrupt if result == 'interrupt' else EOFError):
            probe.run(project, load_settings(project), 'codex', ask, lines.append)
    else:
        assert probe.run(project, load_settings(project), 'codex', ask, lines.append) == (result == 'pass')
        assert calls == ['herdr']
        report = json.loads((project / probe.DIRECTORY / 'codex/report.json').read_text())
        assert report['ok'] == (result == 'pass')
        if result == 'wrong-pane':
            assert 'pane mismatch' in str(report)
    assert target.read_bytes() == original
    assert (project / probe.DIRECTORY / 'codex/hooks.backup.json').read_bytes() == original
    assert config.read_bytes() == config_before
    assert any('/hooks' in line and 'trust' in line for line in lines)
    assert any('restored exactly' in line for line in lines)


@pytest.mark.parametrize('action', ['setup', 'next-probe'])
def test_killed_probe_leftovers_are_cleaned_and_reported(
        project: Path, action: str, capsys: pytest.CaptureFixture[str]) -> None:
    target = ville.codex_hooks_path()
    ville.install_hook(target, 'codex')
    original = target.read_bytes()
    directory, token = probe.install(project, clis.load('codex'), target)
    assert probe.MARKER in target.read_text()  # simulate kill -9 by skipping restore
    if action == 'setup':
        assert cli.main(['setup', '--yes', '-C', str(project)]) == 0
        lines = capsys.readouterr().out
    else:
        output: list[str] = []
        answers = iter(['yes'])

        def ask(question: str) -> str:
            if '[y/N]' in question:
                return next(answers)
            raise EOFError

        with pytest.raises(EOFError):
            probe.run(project, load_settings(project), 'codex', ask, output.append)
        lines = '\n'.join(output)
    assert 'leftover record-only probe hooks' in lines
    assert probe.MARKER not in target.read_text() and target.read_bytes() == original
    assert not json.loads((directory / 'state.json').read_text())['active']
    assert probe.record(project, 'codex', token, 'permission-request', io.StringIO('{}')) == 0
    assert not list(directory.glob(f'record-{token}-*.json'))


def test_cleanup_without_backup_preserves_other_commands(project: Path) -> None:
    target = ville.codex_hooks_path()
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({'other': True, 'hooks': {'Stop': [
        {'hooks': [{'type': 'command', 'command': 'echo user'},
                   {'type': 'command', 'command': f'tmv hook probe-record --probe-marker {probe.MARKER}'}]}]}}))
    assert probe.cleanup(target, project)
    data = json.loads(target.read_text())
    assert data['other'] and data['hooks']['Stop'][0]['hooks'] == [{'type': 'command', 'command': 'echo user'}]


@pytest.mark.parametrize('problem', ['worker', 'outside', 'decline'])
def test_no_writes_or_herdr_before_lead_confirmation(
        project: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    if problem == 'worker':
        monkeypatch.setenv('HERDR_PANE_ID', 'worker-pane')
    elif problem == 'outside':
        monkeypatch.delenv('HERDR_ENV')

    def decline(question: str) -> str:
        return 'no'

    if problem == 'decline':
        assert not probe.run(project, load_settings(project), 'codex', decline)
    else:
        with pytest.raises(ValueError, match='lead-only'):
            probe.run(project, load_settings(project), 'codex', decline)
    assert not ville.codex_hooks_path().exists() and not (project / probe.DIRECTORY).exists()


def test_noninteractive_yes_cannot_bypass_confirmation(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(['setup', 'probe', 'codex', '--yes', '-C', str(project)])
    assert error.value.code == 2
    assert 'interactive confirmation' in capsys.readouterr().err
    assert not ville.codex_hooks_path().exists()


def test_setup_removes_stale_unverified_answer_handlers(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = ville.claude_settings_path()
    ville.install_hook(target)
    unverify(monkeypatch, 'claude')
    assert ville.install_hook(target) == 'updated'
    text = target.read_text()
    assert 'tmv hook permission-request' not in text and 'tmv hook ask-user-question' not in text
    assert 'tmv hook stop' in text and ville.HOOK_MARKER not in text


def test_report_needs_permission_event_not_just_stop(project: Path) -> None:
    directory, token = probe.install(project, clis.load('codex'), ville.codex_hooks_path())
    try:
        result = probe.report(directory, token, clis.load('codex'), project, 'target-pane')
        assert not result['ok'] and 'no PermissionRequest recording' in str(result)
        assert clis.load('codex').verified  # report never changes the profile, even after a failed probe
    finally:
        probe.restore(directory)


def test_unverified_prompt_guard_allows(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tomville.core import messages

    unverify(monkeypatch, 'claude')
    payload = {'cwd': str(project), 'tool_name': 'Bash',
               'tool_input': {'command': 'herdr agent prompt probe-target "fixture"'}}
    out = io.StringIO()
    assert messages.claude_hook(io.StringIO(json.dumps(payload)), out=out) == 0
    assert out.getvalue() == '' and not messages.log_path(project).exists()


def test_cli_probe_interactive_dispatch(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, 'stdin', Terminal())
    calls: list[str] = []

    def run(root: Path, settings: OfficeSettings, kind: str, ask: object,
            target: Path | None = None) -> bool:
        calls.append(kind)
        assert root == project and target is None
        return True

    monkeypatch.setattr(probe, 'run', run)
    assert cli.main(['setup', 'probe', 'codex', '-C', str(project)]) == 0
    assert calls == ['codex']


def test_setup_recovers_probe_for_kind_not_in_team(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ville.write_ville(project, {'team': {'lead': 'boss'}, 'board': {'source': 'tasks-md'},
                               'agents': {'boss': {'kind': 'claude'}}})
    target = ville.codex_hooks_path()
    directory, _ = probe.install(project, clis.load('codex'), target)
    assert target.exists()
    assert cli.main(['setup', '--yes', '-C', str(project)]) == 0
    assert not target.exists()  # no Codex file existed before the probe
    assert not json.loads((directory / 'state.json').read_text())['active']
    assert 'leftover record-only probe hooks' in capsys.readouterr().out


@pytest.mark.parametrize('kind', ['claude', 'codex', 'unknown-fixture-cli'])
def test_ville_cannot_set_verified(project: Path, kind: str) -> None:
    with pytest.raises(ValueError, match='unknown key verified'):
        clis.check_user(kind, {'verified': True})
    (project / '.tomville/ville.toml').write_text(f'[clis.{kind}]\nverified = true\n')
    with pytest.raises(ValueError, match='unknown key verified'):
        load_settings(project)


def test_doctor_reports_prompt_refusal_off_when_unverified(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tomville.core.doctor import profile_checks

    settings = load_settings(project)
    before = str(profile_checks(settings)[0]['detail'])
    assert 'refuse direct prompts' in before.split('off:')[0]
    unverify(monkeypatch, 'claude')
    after = str(profile_checks(settings)[0]['detail'])
    assert 'refuse direct prompts' in after.split('off:')[1]
    assert any('refuse direct prompts unavailable (hooks not verified' in line
               for line in ville.hook_notices(settings))
