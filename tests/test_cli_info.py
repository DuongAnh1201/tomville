"""Packaged CLI profile inspection is independent of live ville/config/herdr state."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import subprocess

import pytest

from tomville import cli
from tomville.core import cli_info, clis, ville
from tomville.core.settings import AgentSpec, OfficeSettings


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def home() -> Path:
        return tmp_path / 'home'

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail('inspection must not load ville settings, write files, or call subprocesses')

    monkeypatch.setattr(Path, 'home', home)
    monkeypatch.setenv('HOME', str(home()))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'broken.toml'))
    (tmp_path / 'broken.toml').write_text('not TOML [')
    monkeypatch.setattr(cli, 'load_settings', forbidden)
    monkeypatch.setattr(Path, 'write_text', forbidden)
    monkeypatch.setattr(Path, 'write_bytes', forbidden)
    monkeypatch.setattr(Path, 'mkdir', forbidden)
    monkeypatch.setattr(subprocess, 'run', forbidden)
    return tmp_path


def test_table_lists_packaged_kinds_and_default_last(isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(['clis']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ['kind', 'approvals', 'start', 'options', 'model', 'flag', 'quit']
    assert [line.split()[0] for line in lines[1:-1]] == clis.known_kinds()
    claude = next(line for line in lines if line.startswith('claude '))
    assert '✓ (5 of 5 features)' in claude
    codex = next(line for line in lines if line.startswith('codex '))
    assert '✓ (3 of 5 features)' in codex and '--no-daemon' in codex and '/quit' in codex
    assert lines[-1].split() == ['other', 'none', '–', '--model', 'ctrl+c']
    assert not ville.codex_hooks_path().exists() and not ville.claude_settings_path().exists()


@pytest.mark.parametrize('argv', [['--json', 'clis'], ['clis', '--json']])
def test_table_json(isolated: Path, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    assert cli.main(argv) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r['kind'] for r in rows] == clis.known_kinds() + ['other']
    codex = next(row for row in rows if row['kind'] == 'codex')
    assert codex['approvals'] and codex['verified'] and codex['feature_count'] == 3
    assert codex['start_args'] == ['--no-daemon']
    assert rows[-1]['default_only'] and not rows[-1]['approvals']


@pytest.mark.parametrize('argv', [
    ['--json', 'clis', 'show', 'codex'], ['clis', '--json', 'show', 'codex'],
    ['clis', 'show', 'codex', '--json'],
])
def test_show_json_sources_and_resolved_path(
        isolated: Path, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    assert cli.main(argv) == 0
    detail = json.loads(capsys.readouterr().out)
    assert detail['sources']['model_flag'] == 'default.toml'
    assert detail['sources']['owner_check'] == 'codex.toml'
    assert detail['profile']['verified'] and detail['profile']['model_flag'] == '--model'
    assert detail['hooks_path'] == str(ville.codex_hooks_path())
    assert Path(detail['source_file']).name == 'codex.toml'
    assert Path(detail['source_file']).is_file() and Path(detail['default_file']).is_file()
    assert detail['missing_features'] == clis.load('codex').missing


def test_show_text_inherits_defaults_and_preserves_setup_messages(
        isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(['clis', 'show', 'codex']) == 0
    text = capsys.readouterr().out
    assert 'model_flag [default.toml] = "--model"' in text
    assert f'Hooks path: {ville.codex_hooks_path()}' in text
    settings = OfficeSettings(lead='boss', agents={'boss': AgentSpec(name='boss', kind='codex')},
                              telegram={'enabled': True, 'approvals': True})
    notices = ville.hook_notices(settings)
    for reason in clis.load('codex').missing.values():
        assert reason in text and 'lead codex: ' + reason in notices


def test_unknown_kind_uses_default_only(isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(['clis', 'show', 'unknown-fixture-cli', '--json']) == 0
    detail = json.loads(capsys.readouterr().out)
    assert detail['default_only'] and detail['kind'] == 'unknown-fixture-cli'
    assert detail['source_file'] == detail['default_file']
    assert detail['profile']['model_flag'] == '--model' and detail['profile']['events'] == {}
    assert detail['hooks_path'] is None and not detail['profile']['verified']
    assert cli.main(['clis', 'show', 'unknown-fixture-cli']) == 0
    assert 'default.toml alone is used' in capsys.readouterr().out


@pytest.mark.parametrize('kind', ['', '../codex', 'Codex', 'codex.toml', 'codex/x', 'a_b'])
def test_invalid_kind_refused(isolated: Path, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(['clis', 'show', kind])
    assert error.value.code == 2
    assert 'invalid CLI kind' in capsys.readouterr().err


def test_no_project_required(isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(['clis', 'show', 'codex', '-C', str(isolated / 'does-not-exist')]) == 0
    assert 'codex.toml' in capsys.readouterr().out


def test_unverified_approval_is_not_advertised(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    load = clis.load

    def unverified(kind: str | None) -> clis.CliProfile:
        return replace(load(kind), verified=False)

    monkeypatch.setattr(clis, 'load', unverified)
    row = cli_info.summary('codex')
    assert not row['approvals'] and row['approval_reason'] == 'not verified'
    settings = OfficeSettings(lead='boss', agents={'boss': AgentSpec(name='boss', kind='codex')},
                              telegram={'enabled': True, 'approvals': True})
    notices = ville.hook_notices(settings)
    detail = cli_info.describe('codex')
    assert all('lead codex: ' + reason in notices for reason in detail['missing_features'].values())
