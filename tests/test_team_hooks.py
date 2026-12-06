"""Mixed-team hook setup with isolated CLI homes and no live agents."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from tomville.cli import main
from tomville.core import approvals, messages, team, ville
from tomville.core.settings import OfficeSettings, load_settings


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def home() -> Path:
        return tmp_path / 'home'

    monkeypatch.setattr(Path, 'home', home)
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'global.toml'))
    monkeypatch.setenv('HERDR_ENV', '1')
    monkeypatch.setenv('HERDR_PANE_ID', 'lead-pane')
    return tmp_path


def configure(project: Path, lead: str = 'claude', worker: str = 'codex') -> OfficeSettings:
    ville.write_ville(project, {'team': {'lead': 'boss'}, 'board': {'source': 'tasks-md'},
                               'agents': {'boss': {'kind': lead}, 'codex1': {'kind': worker},
                                          'second': {'kind': worker}},
                               'telegram': {'enabled': True, 'approvals': True}})
    team.save_state(project, {'agents': {}, 'lead_pane': 'lead-pane', 'lead_kind': lead,
                              'lead_session_id': 'lead-session'})
    return load_settings(project)


def test_mixed_setup_writes_each_file_once_and_repeats_unchanged(
        project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    configure(project)
    calls: list[Path] = []
    install = ville.install_hooks

    def tracked(path: Path, kinds: list[str]) -> str:
        calls.append(path)
        return install(path, kinds)

    monkeypatch.setattr(ville, 'install_hooks', tracked)
    targets = [ville.claude_settings_path(), ville.codex_hooks_path()]
    assert main(['setup', '--yes', '-C', str(project)]) == 0
    first = capsys.readouterr().out
    assert calls == targets
    before = [path.read_bytes() for path in targets]
    assert all(f'hook: added in {path}' in first for path in targets)
    assert 'codex (codex1, second):' in first and '/hooks' in first
    assert 'denial notices are off' not in first and 'dialog answers are off' not in first
    calls.clear()
    assert main(['setup', '--yes', '-C', str(project)]) == 0
    second = capsys.readouterr().out
    assert calls == targets
    assert all(f'hook: unchanged in {path}' in second for path in targets)
    assert [path.read_bytes() for path in targets] == before


def test_codex_only_does_not_create_claude_file(project: Path) -> None:
    configure(project, lead='codex')
    override = project / 'claude-override.json'
    assert main(['setup', '--yes', '-C', str(project), '--claude-settings', str(override)]) == 0
    assert ville.codex_hooks_path().exists()
    assert not ville.claude_settings_path().exists() and not override.exists()


def test_claude_worker_uses_override(project: Path) -> None:
    configure(project, lead='codex', worker='claude')
    override = project / 'claude-override.json'
    assert main(['setup', '--yes', '-C', str(project), '--claude-settings', str(override)]) == 0
    assert override.exists() and ville.codex_hooks_path().exists()
    assert not ville.claude_settings_path().exists()


def test_bad_file_does_not_skip_other_kind(project: Path) -> None:
    settings = configure(project)
    bad = ville.claude_settings_path()
    bad.parent.mkdir(parents=True)
    bad.write_text('{broken')
    assert ville.run_steps(project, settings, ('hook',), bad, say=lambda line: None) == 1
    assert bad.read_text() == '{broken' and ville.codex_hooks_path().exists()


def test_unknown_worker_only_reports_logging_gap(project: Path) -> None:
    settings = configure(project, worker='unknown-fixture-cli')
    lines = ville.hook_notices(settings)
    assert len(lines) == 2
    assert all('agent-prompt logging' in line and 'no hooks' in line for line in lines)
    settings.telegram['enabled'] = False
    assert ville.hook_notices(settings) == lines


@pytest.mark.parametrize('pane', ['worker-pane', 'lead-pane'])
def test_mixed_worker_permission_request_is_silent(
        project: Path, monkeypatch: pytest.MonkeyPatch, pane: str) -> None:
    configure(project)
    monkeypatch.setenv('HERDR_PANE_ID', pane)
    payload = {'hook_event_name': 'PermissionRequest', 'cwd': str(project),
               'session_id': 'lead-session', 'turn_id': 'worker-turn',
               'tool_name': 'Bash', 'tool_input': {'command': 'echo fixture'}}
    out = io.StringIO()

    def no_wait(seconds: float) -> None:
        pytest.fail('worker must never enter the approval wait loop')

    assert approvals.hook('permission-request', io.StringIO(json.dumps(payload)), out=out, sleep=no_wait) == 0
    assert out.getvalue() == ''
    assert not list((project / approvals.DIRECTORY).glob('*.json'))


def test_worker_direct_prompt_is_logged(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configure(project)

    def sender() -> str:
        return 'codex1'

    monkeypatch.setattr(messages, 'sender_name', sender)
    payload = {'cwd': str(project), 'tool_name': 'Bash',
               'tool_input': {'command': 'herdr agent prompt boss "Check the tests"'}}
    assert messages.claude_hook(io.StringIO(json.dumps(payload))) == 0
    records = messages.LogFollower(messages.log_path(project)).read_new()
    assert len(records) == 1
    assert records[0].sender == 'codex1' and records[0].to == 'boss'
    assert records[0].via == 'hook' and records[0].text == 'Check the tests'


def test_distinct_profiles_sharing_file_are_written_once(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    settings = configure(project)
    load = ville.clis.load
    shared = ville.claude_settings_path()

    def profile(kind: str) -> ville.clis.CliProfile:
        original = load(kind)
        if kind == 'codex':
            return replace(original, hooks_env='CLAUDE_CONFIG_DIR', hooks_file='settings.json')
        return original

    monkeypatch.setattr(ville.clis, 'load', profile)
    lines: list[str] = []
    assert ville.install_team_hooks(settings, shared, lines.append) == 0
    assert lines == [f'hook: added in {shared}']
    data = json.loads(shared.read_text())
    assert 'PermissionDenied' in data['hooks']
    assert len(data['hooks']['Stop']) == 1
    before = shared.read_bytes()
    lines.clear()
    assert ville.install_team_hooks(settings, shared, lines.append) == 0
    assert lines == [f'hook: unchanged in {shared}'] and shared.read_bytes() == before


@pytest.mark.parametrize('lead', ['claude', 'codex'])
def test_setup_note_once_per_kind_names_all_users(project: Path, lead: str) -> None:
    settings = configure(project, lead=lead)
    lines = ville.hook_notices(settings)
    notes = [line for line in lines if 'review and trust' in line]
    names = 'boss, codex1, second' if lead == 'codex' else 'codex1, second'
    note = ville.clis.load('codex').notes['setup']
    assert notes == [f'codex ({names}): {note}']
    missing = [f'lead codex: {reason}' for reason in ville.clis.load('codex').missing.values()]
    assert [line for line in lines if line not in notes] == (missing if lead == 'codex' else [])
