"""CLI profiles: what Tomville needs to know about each agent CLI. No UI code.

One built-in file per kind, `tomville/clis/<kind>.toml`, shipped with Tomville.
Code asks the profile instead of comparing kind names; a kind without a file has
no profile, so it gets no hooks and the defaults below. Files are checked
strictly: an unknown key, hook, answer format or owner check is an error.
"""
from __future__ import annotations

from dataclasses import dataclass, field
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
    'prompt-log': 'direct agent-prompt logging',
}
# Hook answer formats approvals.py can write; a new one needs code there first.
ANSWER_FORMATS = ('claude-json',)
# How a hook proves it runs for the lead: its pane alone, or its pane and the pinned session.
OWNER_CHECKS = ('pane', 'session')
KIND = re.compile(r'[a-z][a-z0-9-]*')
TEXT_KEYS = ('hooks_env', 'hooks_dir', 'hooks_file', 'answer_format', 'owner_check', 'session_marker',
             'model_flag', 'quit_command', 'process_name', 'isolation_flag')
TABLE_KEYS = ('events', 'missing', 'notes')


@dataclass(frozen=True)
class HookEvent:
    """Where one Tomville hook goes in the CLI's hooks file."""
    event: str
    matcher: str | None = None


@dataclass(frozen=True)
class CliProfile:
    kind: str
    hooks_env: str | None = None        # env var naming the folder of the hooks file
    hooks_dir: str | None = None        # that folder when the env var is unset
    hooks_file: str | None = None       # None: Tomville installs no hooks for this CLI
    answer_format: str | None = None
    owner_check: str = 'pane'
    session_marker: str | None = None   # a payload key only this CLI's hooks send
    start_args: tuple[str, ...] = ()
    model_flag: str | None = '--model'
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


def parse(kind: str, text: str) -> CliProfile:
    """Build a profile from a file's text; ValueError says what is wrong."""
    def fail(problem: str) -> ValueError:
        return ValueError(f'clis/{kind}.toml: {problem}')

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise fail(str(exc)) from None
    unknown = set(data) - set(TEXT_KEYS) - set(TABLE_KEYS) - {'start_args'}
    if unknown:
        raise fail('unknown key ' + ', '.join(sorted(unknown)))
    values: dict[str, object] = {}
    for key in TEXT_KEYS:
        if key in data:
            if not isinstance(data[key], str) or not data[key]:
                raise fail(f'{key} must be non-empty text')
            values[key] = data[key]
    args = data.get('start_args', [])
    if not isinstance(args, list) or not all(isinstance(a, str) and a for a in args):
        raise fail('start_args must be a list of non-empty text')
    for key in TABLE_KEYS:
        table = data.get(key, {})
        if not isinstance(table, dict):
            raise fail(f'[{key}] must be a table')
        if key != 'notes' and set(table) - set(FEATURES):
            raise fail(f'[{key}] has unknown hook ' + ', '.join(sorted(set(table) - set(FEATURES))))
        if key != 'events' and not all(isinstance(v, str) and v for v in table.values()):
            raise fail(f'[{key}] values must be non-empty text')
    events: dict[str, HookEvent] = {}
    for hook, spec in data.get('events', {}).items():
        if (not isinstance(spec, dict) or set(spec) - {'event', 'matcher'}
                or not isinstance(spec.get('event'), str) or not spec['event']
                or not isinstance(spec.get('matcher', ''), str)):
            raise fail(f'[events] {hook} needs event = "…" and an optional matcher = "…"')
        events[hook] = HookEvent(spec['event'], spec.get('matcher'))
    profile = CliProfile(kind=kind, start_args=tuple(args), events=events,
                         missing=dict(data.get('missing', {})), notes=dict(data.get('notes', {})), **values)
    if profile.owner_check not in OWNER_CHECKS:
        raise fail(f'owner_check must be one of {", ".join(OWNER_CHECKS)}')
    if profile.hooks_file and profile.answer_format not in ANSWER_FORMATS:
        raise fail(f'answer_format must be one of {", ".join(ANSWER_FORMATS)}')
    if profile.hooks_file and not (profile.hooks_dir or profile.hooks_env):
        raise fail('hooks_file needs hooks_dir or hooks_env')
    if events and not profile.hooks_file:
        raise fail('[events] needs hooks_file')
    if profile.isolation_flag and not profile.process_name:
        raise fail('isolation_flag needs process_name')
    return profile


def _folder() -> Traversable:
    return files('tomville') / 'clis'


@cache
def load(kind: str) -> CliProfile | None:
    """The built-in profile for a herdr agent kind, or None when there is none."""
    if not isinstance(kind, str) or not KIND.fullmatch(kind):
        return None
    source = _folder() / f'{kind}.toml'
    if not source.is_file():
        return None
    return parse(kind, source.read_text(encoding='utf-8'))


def known_kinds() -> list[str]:
    """Kinds with a built-in profile."""
    return sorted(entry.name.removesuffix('.toml') for entry in _folder().iterdir()
                  if entry.name.endswith('.toml') and KIND.fullmatch(entry.name.removesuffix('.toml')))


def session_payload(payload: dict[str, object]) -> bool:
    """True when a hook payload carries a key only a session-checked CLI sends."""
    markers = (p.session_marker for p in map(load, known_kinds()) if p and p.owner_check == 'session')
    return any(marker and marker in payload for marker in markers)
