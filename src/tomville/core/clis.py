"""CLI profiles: what Tomville needs to know about each agent CLI. No UI code.

Built-in files in `tomville/clis/`, shipped with Tomville:

- `default.toml`: the values every kind shares, and the whole profile of a kind
  without its own file. It may hold only safe values (`SAFE_DEFAULTS`): nothing
  that installs hooks, types into a pane or decides who the lead is beyond the
  pane check, so no CLI can inherit something risky by accident.
- `<kind>.toml`: only what differs for that CLI; its keys replace the default's.

Code asks the profile instead of comparing kind names. Files are checked
strictly: an unknown key, hook, answer format or owner check is an error.

A ville can add `[clis.KIND]` to `.tomville/ville.toml`, from the `tmv new` /
`tmv setup` answers for a kind without its own file. Only `start_args` and
`model_flag` are allowed there (`USER_KEYS`); hooks come only from the built-in,
checked files. `profile_for` adds those start options after the built-in ones
(never removing any) and uses the ville's model flag.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from importlib.resources import files
from importlib.resources.abc import Traversable
import os
from pathlib import Path
import re
import tomllib

# Tomville's hooks and the feature each one gives, in the order notices list them.
FEATURES = {
    'permission-request': 'Telegram approval routing',
    'permission-denied': 'Telegram denial notices',
    'ask-user-question': 'Telegram dialog answers',
    'stop': 'Telegram final-text questions / finish hook',
    'prompt-log': 'refuse direct prompts',
}
# Hook answer formats approvals.py can write; a new one needs code there first.
ANSWER_FORMATS = ('claude-json',)
ANSWER_HOOKS = ('permission-request', 'ask-user-question')
VERIFIED_HOOKS = (*ANSWER_HOOKS, 'prompt-log')
# How a hook proves it runs for the lead: its pane alone, or its pane and the pinned session.
OWNER_CHECKS = ('pane', 'session')
DEFAULT = 'default'
# The only keys default.toml may (and must) set: harmless if a CLI inherits them.
SAFE_DEFAULTS = ('model_flag', 'owner_check', 'start_args')
KIND = re.compile(r'[a-z][a-z0-9-]*')
TEXT_KEYS = ('hooks_env', 'hooks_dir', 'hooks_file', 'answer_format', 'owner_check', 'session_marker',
             'model_flag', 'quit_command', 'process_name', 'isolation_flag')
TABLE_KEYS = ('events', 'missing', 'notes')
# What a ville's `[clis.KIND]` may set: the setup answers. An empty model_flag: the CLI takes no model.
USER_KEYS = ('start_args', 'model_flag')


@dataclass(frozen=True)
class HookEvent:
    """Where one Tomville hook goes in the CLI's hooks file."""
    event: str
    matcher: str | None = None


@dataclass(frozen=True)
class CliProfile:
    kind: str
    owner_check: str                    # from default.toml unless the CLI's file says otherwise
    start_args: tuple[str, ...]
    model_flag: str
    verified: bool = False             # only a checked built-in CLI file may enable answers
    model_unconfirmed: bool = False     # the model flag is not confirmed: setup asks for it (#171)
    hooks_env: str | None = None        # env var naming the folder of the hooks file
    hooks_dir: str | None = None        # that folder when the env var is unset
    hooks_file: str | None = None       # None: Tomville installs no hooks for this CLI
    answer_format: str | None = None
    session_marker: str | None = None   # a payload key only this CLI's hooks send
    quit_command: str | None = None     # typed into the pane to stop it; None: ctrl+c
    process_name: str | None = None
    isolation_flag: str | None = None   # must be in the process argv before a manual lead is pinned
    events: dict[str, HookEvent] = field(default_factory=dict)
    missing: dict[str, str] = field(default_factory=dict)   # why a hook is missing
    notes: dict[str, str] = field(default_factory=dict)     # printed by setup and up

    def hooks_path(self) -> Path | None:
        if not self.hooks_file:
            return None
        folder = os.environ.get(self.hooks_env, self.hooks_dir or '.') if self.hooks_env else self.hooks_dir or '.'
        return Path(folder).expanduser() / self.hooks_file


def _error(name: str, problem: str) -> ValueError:
    return ValueError(f'clis/{name}.toml: {problem}')


def _table(name: str, text: str) -> dict[str, object]:
    """Read one file and check each key's type; combinations are checked in _build."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise _error(name, str(exc)) from None
    unknown = set(data) - set(TEXT_KEYS) - set(TABLE_KEYS) - {'start_args', 'verified', 'model_unconfirmed'}
    if unknown:
        raise _error(name, 'unknown key ' + ', '.join(sorted(unknown)))
    for key in TEXT_KEYS:
        if key in data and (not isinstance(data[key], str) or not data[key]):
            raise _error(name, f'{key} must be non-empty text')
    for key in ('verified', 'model_unconfirmed'):
        if key in data and not isinstance(data[key], bool):
            raise _error(name, f'{key} must be a boolean')
    args = data.get('start_args', [])
    if not isinstance(args, list) or not all(isinstance(a, str) and a for a in args):
        raise _error(name, 'start_args must be a list of non-empty text')
    for key in TABLE_KEYS:
        table = data.get(key, {})
        if not isinstance(table, dict):
            raise _error(name, f'[{key}] must be a table')
        if key != 'notes' and set(table) - set(FEATURES):
            raise _error(name, f'[{key}] has unknown hook ' + ', '.join(sorted(set(table) - set(FEATURES))))
        if key != 'events' and not all(isinstance(v, str) and v for v in table.values()):
            raise _error(name, f'[{key}] values must be non-empty text')
    for hook, spec in data.get('events', {}).items():
        if (not isinstance(spec, dict) or set(spec) - {'event', 'matcher'}
                or not isinstance(spec.get('event'), str) or not spec['event']
                or not isinstance(spec.get('matcher', ''), str)):
            raise _error(name, f'[events] {hook} needs event = "…" and an optional matcher = "…"')
    return data


def check_default(text: str) -> dict[str, object]:
    """default.toml's values; it must set exactly the safe keys, nothing more."""
    data = _table(DEFAULT, text)
    risky = set(data) - set(SAFE_DEFAULTS)
    if risky:
        raise _error(DEFAULT, 'only safe values may be shared; move to a CLI file: ' + ', '.join(sorted(risky)))
    missing = set(SAFE_DEFAULTS) - set(data)
    if missing:
        raise _error(DEFAULT, 'missing ' + ', '.join(sorted(missing)))
    return data


def _build(kind: str, data: dict[str, object], name: str) -> CliProfile:
    events = {hook: HookEvent(spec['event'], spec.get('matcher')) for hook, spec in data.get('events', {}).items()}
    values = {key: data[key] for key in TEXT_KEYS if key in data}
    profile = CliProfile(kind=kind, start_args=tuple(data['start_args']), events=events,
                         verified=data.get('verified', False), model_unconfirmed=data.get('model_unconfirmed', False),
                         missing=dict(data.get('missing', {})), notes=dict(data.get('notes', {})), **values)
    if profile.owner_check not in OWNER_CHECKS:
        raise _error(name, f'owner_check must be one of {", ".join(OWNER_CHECKS)}')
    if profile.hooks_file and profile.answer_format not in ANSWER_FORMATS:
        raise _error(name, f'answer_format must be one of {", ".join(ANSWER_FORMATS)}')
    if profile.hooks_file and not (profile.hooks_dir or profile.hooks_env):
        raise _error(name, 'hooks_file needs hooks_dir or hooks_env')
    if events and not profile.hooks_file:
        raise _error(name, '[events] needs hooks_file')
    if profile.isolation_flag and not profile.process_name:
        raise _error(name, 'isolation_flag needs process_name')
    return profile


def _folder() -> Traversable:
    return files('tomville') / 'clis'


@cache
def defaults() -> dict[str, object]:
    return check_default((_folder() / f'{DEFAULT}.toml').read_text(encoding='utf-8'))


def parse(kind: str, text: str) -> CliProfile:
    """A CLI file's text on top of default.toml; ValueError says what is wrong."""
    return _build(kind, {**defaults(), **_table(kind, text)}, kind)


@cache
def load(kind: str | None) -> CliProfile:
    """The profile for a herdr agent kind: default.toml plus `<kind>.toml` when there is one.

    A kind with no file, or a name that isn't a plain kind, gets the defaults alone
    (no hooks, no quit command, `--model`)."""
    name = kind if isinstance(kind, str) else ''
    source = _folder() / f'{name}.toml'
    if name != DEFAULT and KIND.fullmatch(name) and source.is_file():
        return parse(name, source.read_text(encoding='utf-8'))
    return _build(name, dict(defaults()), DEFAULT)


def check_user(kind: str, table: object) -> dict[str, object]:
    """A ville's `[clis.KIND]` table, checked: only the setup answers, never hooks."""
    where = f'[clis.{kind}] in .tomville/ville.toml'
    if not isinstance(kind, str) or not KIND.fullmatch(kind):
        raise ValueError(f'clis: {kind!r} is not an agent kind (a lowercase word such as gemini)')
    if not isinstance(table, dict):
        raise ValueError(f'{where} must be a table')
    hooks = sorted(set(table) - set(USER_KEYS) & (set(TEXT_KEYS) | set(TABLE_KEYS)))
    if hooks:
        raise ValueError(f'{where}: {", ".join(hooks)} not allowed; hooks, lead checks and pane commands come only from '
                         "Tomville's built-in, checked CLI files. A ville may set only start_args and model_flag")
    unknown = sorted(set(table) - set(USER_KEYS))
    if unknown:
        raise ValueError(f'{where}: unknown key {", ".join(unknown)}; only start_args and model_flag are allowed')
    args = table.get('start_args', [])
    if not isinstance(args, list) or not all(isinstance(a, str) and a for a in args):
        raise ValueError(f'{where}: start_args must be a list of non-empty text')
    flag = table.get('model_flag', '')
    if not isinstance(flag, str) or (flag and not flag.startswith('-')) or any(c.isspace() for c in flag):
        raise ValueError(f'{where}: model_flag must be an option such as "--model", or "" for none')
    return dict(table)


def profile_for(kind: str | None, user: Mapping[str, Mapping[str, object]] | None = None) -> CliProfile:
    """The built-in profile with the ville's `[clis.KIND]` answers: its start options come after the
    built-in ones and never replace them (Codex keeps `--no-daemon`, #155); its model flag is used."""
    profile = load(kind)
    answers = (user or {}).get(kind) if isinstance(kind, str) else None
    if not answers:
        return profile
    changes: dict[str, object] = {}
    if 'start_args' in answers:
        changes['start_args'] = profile.start_args + tuple(answers['start_args'])
    if 'model_flag' in answers:
        changes['model_flag'] = answers['model_flag']
    return replace(profile, **changes)


def profile_source(kind: str, user: Mapping[str, Mapping[str, object]] | None = None) -> str:
    """Where a kind's profile comes from: `built-in`, `ville.toml`, both, or `none` (defaults only)."""
    parts = (['built-in'] if kind in known_kinds() else []) + (['ville.toml'] if kind in (user or {}) else [])
    return ' + '.join(parts) or 'none'


def known_kinds() -> list[str]:
    """Kinds with their own built-in file."""
    names = (entry.name.removesuffix('.toml') for entry in _folder().iterdir() if entry.name.endswith('.toml'))
    return sorted(name for name in names if name != DEFAULT and KIND.fullmatch(name))


def session_payload(payload: dict[str, object]) -> bool:
    """True when a hook payload carries a key only a session-checked CLI sends."""
    markers = (p.session_marker for p in map(load, known_kinds()) if p.owner_check == 'session')
    return any(marker and marker in payload for marker in markers)
