"""Who talks to whom: the message log, `tmv send`, and the direct-prompt guard.

herdr doesn't record who sent a prompt, so Tomville logs it itself in
`<repo>/.tomville/messages.jsonl`, one JSON line per message. The log always lives
in the main repo, also when written from a git worktree, so every agent's
messages end up in one place.
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess

from tomville.core.herdr_cli import argv
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from tomville.core.models import Message

LOG = Path('.tomville') / 'messages.jsonl'
TELEGRAM_PREFIX = '📱 Tom (Telegram): '


def repo_root(cwd: Path) -> Path:
    """The main repo for `cwd`, following a worktree back to its repo; else `cwd`."""
    try:
        common = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=cwd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return cwd
    if common.returncode:
        return cwd
    return Path(common.stdout.strip()).parent


def log_path(project: Path) -> Path:
    return project / LOG


def append(project: Path, message: Message) -> None:
    path = log_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {'time': message.time.isoformat(timespec='seconds'), 'from': message.sender, 'to': message.to, 'text': message.text, 'via': message.via}
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(line, ensure_ascii=False) + '\n')


def parse_line(line: str) -> Message | None:
    try:
        d = json.loads(line)
        return Message(datetime.fromisoformat(d['time']), d.get('from'), d['to'], d['text'], d.get('via', 'send'))
    except (ValueError, KeyError, TypeError):
        return None


@dataclass
class LogFollower:
    """Reads messages added to the log since the last call."""

    path: Path
    offset: int = 0

    def skip_existing(self) -> None:
        self.offset = self.path.stat().st_size if self.path.exists() else 0

    def read_new(self) -> list[Message]:
        if not self.path.exists():
            self.offset = 0
            return []
        size = self.path.stat().st_size
        if size < self.offset:  # the log was cleared
            self.offset = 0
        if size == self.offset:
            return []
        with self.path.open('rb') as f:
            f.seek(self.offset)
            data = f.read()
        end = data.rfind(b'\n') + 1  # leave a half-written last line for next time
        self.offset += end
        lines = data[:end].decode('utf-8', 'replace').splitlines()
        return [m for m in map(parse_line, lines) if m]


def sender_name() -> str | None:
    """This pane's agent name in herdr, or None when it can't be told."""
    pane = os.environ.get('HERDR_PANE_ID')
    if not pane:
        return None
    from tomville.core.events import agent_list

    try:
        agents = asyncio.run(agent_list())
    except (OSError, ValueError, KeyError, asyncio.TimeoutError):
        return None
    return next((a.name for a in agents if a.pane_id == pane), None)


def send(project: Path, to: str, text: str, wait: bool = False, timeout: int | None = None, *, sender: str | None = None, via: str = 'send', target: str | None = None, prompt_prefix: str = '', process_timeout: float | None = None) -> str:
    """Prompt through herdr, then log the recipient name.

    `target` optionally selects a resolved pane; `prompt_prefix` labels delivery
    without changing the logged text. Nothing is logged if herdr refuses.
    """
    args = ['herdr', 'agent', 'prompt', target or to, prompt_prefix + text]
    if wait:
        args.append('--wait')
    if timeout is not None:
        args += ['--timeout', str(timeout)]
    result = subprocess.run(argv(*args[1:]), capture_output=True, text=True, **({'timeout': process_timeout} if process_timeout is not None else {}))
    if result.returncode:
        raise OSError(result.stderr.strip() or result.stdout.strip() or 'herdr agent prompt failed')
    append(project, Message(datetime.now(timezone.utc), sender if sender is not None else sender_name(), to, text, via))
    return result.stdout.strip()


def direct_prompts(command: str) -> list[list[str]]:
    """Arguments of direct prompt commands, splitting only unquoted shell separators."""
    segments: list[str] = []
    start = 0
    quote = ''
    escaped = False
    comment = False
    for index, char in enumerate(command):
        if comment:
            if char != '\n':
                continue
            comment = False
        elif escaped:
            escaped = False
            continue
        elif char == '\\' and quote != "'":
            escaped = True
            continue
        elif quote:
            if char == quote:
                quote = ''
            continue
        elif char in "\"'":
            quote = char
            continue
        elif char == '#' and (index == 0 or command[index - 1].isspace()):
            comment = True
            continue
        if char in ';&|\n':
            segments.append(command[start:index])
            start = index + 1
    segments.append(command[start:])
    found: list[list[str]] = []
    for segment in segments:
        words = shlex.split(segment, comments=True)
        if not words or words.pop(0) != 'herdr':
            continue
        while words and words[0].startswith('--'):
            option = words.pop(0)
            if '=' not in option:
                if not words:
                    break
                words.pop(0)
        if words[:2] == ['agent', 'prompt']:
            found.append(words[2:])
    return found


def prompts_in(command: str) -> list[tuple[str, str]]:
    """Parsed (target, text) pairs in direct prompt commands."""
    return [(args[0], args[1]) for args in direct_prompts(command) if len(args) >= 2]


def claude_hook(stdin: TextIO | None = None, *, out: TextIO | None = None, kind: str = 'claude') -> int:
    """Refuse direct prompts in a ville; malformed input and all errors fail open."""
    from tomville.core import clis
    from tomville.core.settings import load_settings

    try:
        profile = clis.load(kind)
        if not profile.verified or 'prompt-log' not in profile.events or profile.answer_format != 'claude-json':
            return 0
        data = json.load(stdin or sys.stdin)
        if data.get('tool_name') != 'Bash':
            return 0
        found = direct_prompts(data.get('tool_input', {}).get('command', ''))
        if not found:
            return 0
        cwd = Path(data.get('cwd') or os.getcwd()).resolve()
        candidates = [cwd, *cwd.parents, repo_root(cwd)]
        project = next((path for path in candidates if (path / '.tomville/ville.toml').is_file()), None)
        if project is None:
            return 0
        load_settings(project)  # Invalid ville configuration also fails open.
        args = found[0]
        replacement = shlex.join(['tmv', 'send', *args[:2]]) if len(args) >= 2 else 'tmv send TARGET TEXT'
        reason = f'Direct herdr prompts are refused in this ville: run {replacement} instead (it logs the message once).'
        response = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                           'permissionDecisionReason': reason}}
        print(json.dumps(response), file=out or sys.stdout)
    except Exception:  # A broken hook must never stop unrelated tool calls.
        pass
    return 0
