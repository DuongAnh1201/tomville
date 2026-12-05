"""CLI profiles (#158): the built-in files reproduce today's Claude/Codex behaviour exactly."""
from __future__ import annotations

from pathlib import Path
import tomllib

import pytest

from tomville.core import clis, team, ville
from tomville.core.settings import AgentSpec

FIXTURES = Path(__file__).parent / 'fixtures'
FILES = Path(clis.__file__).parent.parent / 'clis'


def test_built_in_kinds_load() -> None:
    assert clis.known_kinds() == sorted(ville.KINDS) and len(clis.known_kinds()) == 11
    claude, codex = clis.load('claude'), clis.load('codex')
    assert claude is not None and codex is not None
    assert claude.owner_check == 'pane' and codex.owner_check == 'session'
    assert claude.model_flag == codex.model_flag == '--model'  # both from default.toml
    assert codex.start_args == ('--no-daemon',) and claude.start_args == ()
    assert set(claude.events) == set(clis.FEATURES)
    assert set(codex.events) == {'prompt-log', 'permission-request', 'stop'}


@pytest.mark.parametrize('kind', ['goose', 'aider', 'default', '', 'Codex', '../codex', 'codex.toml', None])
def test_other_or_odd_kinds_get_the_defaults_alone(kind: str | None) -> None:
    profile = clis.load(kind)
    assert profile.hooks_path() is None and profile.events == {} and profile.quit_command is None
    assert (profile.model_flag, profile.owner_check, profile.start_args) == ('--model', 'pane', ())
    if kind is not None:
        assert ville.hooks_path(kind) is None


def test_default_file_holds_only_safe_values() -> None:
    assert set(clis.defaults()) == set(clis.SAFE_DEFAULTS)
    assert 'default' not in clis.known_kinds()


@pytest.mark.parametrize('extra', [
    'quit_command = "/quit"\n', 'hooks_file = "hooks.json"\n', 'answer_format = "claude-json"\n',
    'isolation_flag = "--x"\n', '[events]\nstop = { event = "Stop" }\n', '[notes]\nsetup = "x"\n',
])
def test_default_file_refuses_risky_values(extra: str) -> None:
    safe = 'model_flag = "--model"\nowner_check = "pane"\nstart_args = []\n'
    assert set(clis.check_default(safe)) == set(clis.SAFE_DEFAULTS)
    with pytest.raises(ValueError, match='only safe values'):
        clis.check_default(safe + extra)


def test_default_file_must_set_every_safe_value() -> None:
    with pytest.raises(ValueError, match='missing start_args'):
        clis.check_default('model_flag = "--model"\nowner_check = "pane"\n')


@pytest.mark.parametrize('kind', list(ville.KINDS))
def test_cli_files_list_only_what_differs(kind: str) -> None:
    own = tomllib.loads((FILES / f'{kind}.toml').read_text(encoding='utf-8'))
    shared = clis.defaults()
    assert not [key for key in own if key in shared and own[key] == shared[key]]


@pytest.mark.parametrize('kind', ['claude', 'codex'])
def test_installed_hooks_are_byte_identical_to_before(tmp_path: Path, kind: str) -> None:
    """Golden files: install_hook output on an empty file, captured from main before #158."""
    target = tmp_path / 'hooks.json'
    assert ville.install_hook(target, kind) == 'added'
    assert target.read_text(encoding='utf-8') == (FIXTURES / f'hook_files_{kind}.json').read_text(encoding='utf-8')


def test_hook_paths_follow_env_and_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    monkeypatch.delenv('CODEX_HOME', raising=False)
    assert ville.claude_settings_path() == tmp_path / '.claude' / 'settings.json'
    assert ville.codex_hooks_path() == tmp_path / '.codex' / 'hooks.json'
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'c'))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'x'))
    assert ville.claude_settings_path() == tmp_path / 'c' / 'settings.json'
    assert ville.codex_hooks_path() == tmp_path / 'x' / 'hooks.json'


@pytest.mark.parametrize(('kind', 'model', 'expected'), [
    ('claude', '', []),
    ('claude', 'claude-haiku-5-5', ['--model', 'claude-haiku-5-5']),
    ('codex', '', ['--no-daemon']),
    ('codex', 'gpt-x', ['--no-daemon', '--model', 'gpt-x']),
    ('gemini', '', []),
    ('gemini', 'g-1', ['--model', 'g-1']),  # no profile: today's default
])
def test_start_args_come_from_the_profile(kind: str, model: str, expected: list[str]) -> None:
    assert team.agent_cli_args(AgentSpec(name='a', kind=kind, model=model)) == expected


def test_session_payload_is_marked_by_session_checked_profiles() -> None:
    assert clis.session_payload({'turn_id': 't', 'session_id': 's'})
    assert not clis.session_payload({'session_id': 's'})


GOOD = '''
hooks_env = "X_HOME"
hooks_dir = "~/.x"
hooks_file = "hooks.json"
answer_format = "claude-json"
[events]
stop = { event = "Stop" }
'''


@pytest.mark.parametrize(('change', 'problem'), [
    ('surprise = 1\n', 'unknown key surprise'),
    ('answer_format = "other-json"\n', 'answer_format must be one of'),
    ('owner_check = "trust-me"\n', 'owner_check must be one of'),
    ('start_args = "--x"\n', 'start_args must be a list'),
    ('isolation_flag = "--x"\n', 'isolation_flag needs process_name'),
    ('[events.approve]\nevent = "Ask"\n', 'unknown hook approve'),
    ('[events.prompt-log]\nmatcher = "Bash"\n', 'needs event'),
    ('[missing]\nstop = 3\n', 'values must be non-empty text'),
])
def test_profile_files_are_checked_strictly(change: str, problem: str) -> None:
    text = GOOD.replace('answer_format = "claude-json"\n', '') if change.startswith('answer_format') else GOOD
    head, _, events = text.partition('[events]')
    text = (head + change + '[events]' + events) if not change.startswith('[') else text + change
    with pytest.raises(ValueError, match=problem):
        clis.parse('x', text)


def test_a_good_file_parses() -> None:
    profile = clis.parse('x', GOOD)
    assert profile.events['stop'] == clis.HookEvent('Stop') and profile.model_flag == '--model'
    assert profile.hooks_path() is not None and profile.hooks_path().name == 'hooks.json'


def test_events_need_a_hooks_file() -> None:
    with pytest.raises(ValueError, match='needs hooks_file'):
        clis.parse('x', '[events]\nstop = { event = "Stop" }\n')


# --- a file for every herdr kind (#163) -----------------------------------------------------------

OTHER_KINDS = [kind for kind in ville.KINDS if kind not in ('claude', 'codex')]
HOOK_KEYS = ('hooks_env', 'hooks_dir', 'hooks_file', 'answer_format', 'events', 'session_marker',
             'owner_check', 'process_name', 'isolation_flag')


@pytest.mark.parametrize('kind', OTHER_KINDS)
def test_other_kind_files_are_basics_only(kind: str) -> None:
    text = (FILES / f'{kind}.toml').read_text(encoding='utf-8')
    own = tomllib.loads(text)
    assert not set(own) & set(HOOK_KEYS)
    assert set(own) <= {'model_flag', 'quit_command', 'start_args', 'missing', 'model_unconfirmed'}
    profile = clis.load(kind)
    assert profile.hooks_path() is None and profile.events == {} and profile.owner_check == 'pane'
    assert set(profile.missing) == set(clis.FEATURES)
    assert all(f'not checked yet for {kind} (hook probe: #161)' in reason for reason in profile.missing.values())
    for key in set(own) - {'missing'}:  # every value cites its source on its line
        line = next(line for line in text.splitlines() if line.startswith(f'{key} ='))
        assert '#' in line and ('http' in line or '--help' in line)


@pytest.mark.parametrize('kind', OTHER_KINDS)
@pytest.mark.parametrize('model', ['', 'some-model'])
def test_start_args_for_every_kind(kind: str, model: str) -> None:
    profile = clis.load(kind)
    expected = [*profile.start_args, *([profile.model_flag, model] if model else [])]
    assert team.agent_cli_args(AgentSpec(name='a', kind=kind, model=model)) == expected
    assert expected == (['--model', model] if model else [])  # none of them needs start options


def test_quit_commands_are_the_documented_ones() -> None:
    quits = {kind: clis.load(kind).quit_command for kind in OTHER_KINDS}
    assert quits == {'gemini': '/quit', 'cursor': None, 'opencode': None, 'copilot': '/exit', 'pi': '/quit',
                     'amp': None, 'grok': None, 'qwen': '/quit', 'kimi': '/exit'}
