"""Tomville's block in the project's `.gitignore` (#190): local, generated files are never committed.

`tmv new` and `tmv setup` write it; `tmv doctor` warns when it's missing. Only the lines
between the markers are Tomville's: the user's own lines, their order and the file's line
endings are kept.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

START = '# tomville:start (local, generated; managed by tmv)'
END = '# tomville:end'
RULES = (
    '/.tomville/*',  # also covers state files added later
    '!/.tomville/ville.toml',  # the ville stays committable, so a team can share it
    '/notes/timeline/',  # one machine's Markdown history (#180)
)
# What `tmv doctor` asks git about: one state file and one timeline day file.
SAMPLES = ('.tomville/events.jsonl', 'notes/timeline/2026-01-01.md')


def block(newline: str = '\n') -> str:
    return newline.join([START, *RULES, END]) + newline


def _find(lines: list[str]) -> tuple[int, int] | None:
    """The start and end line of the block, or None. A start without its end is refused."""
    starts = [i for i, line in enumerate(lines) if line.rstrip('\r\n').startswith('# tomville:start')]
    if not starts:
        return None
    end = next((i for i in range(starts[0] + 1, len(lines)) if lines[i].rstrip('\r\n') == END), None)
    if end is None:
        raise ValueError(f".gitignore has '# tomville:start' without '{END}'; fix the block by hand")
    return starts[0], end


def install(project: Path) -> bool:
    """Add or refresh the block; True if `.gitignore` changed. Creates the file if needed."""
    path = project / '.gitignore'
    text = original = path.read_bytes().decode('utf-8') if path.exists() else ''
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(keepends=True)
    found = _find(lines)
    if found:
        start, end = found
        new = ''.join(lines[:start]) + block(newline) + ''.join(lines[end + 1:])
    else:
        if text and not text.endswith('\n'):
            text += newline
        new = text + (newline if text.strip() else '') + block(newline)
    if new == original and path.exists():
        return False
    path.write_bytes(new.encode('utf-8'))
    return True


def has_block(project: Path) -> bool:
    path = project / '.gitignore'
    try:
        return _find(path.read_bytes().decode('utf-8').splitlines(keepends=True)) is not None
    except (OSError, UnicodeDecodeError, ValueError):
        return False


def not_ignored(project: Path) -> list[str] | None:
    """Which of SAMPLES git would not ignore; None when this isn't a git repository (or no git)."""
    try:
        result = subprocess.run(['git', '-C', str(project), 'check-ignore', '--no-index', *SAMPLES],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode not in (0, 1):
        return None
    ignored = set(result.stdout.splitlines())
    return [sample for sample in SAMPLES if sample not in ignored]


def check(project: Path) -> dict[str, object]:
    """The `tmv doctor` line: a warning, never an error."""
    present, missing = has_block(project), not_ignored(project)
    ok = present and not missing
    if ok:
        detail = '.gitignore has the Tomville block'
    elif not present:
        detail = ".gitignore has no Tomville block; Tomville's local files can be committed"
    else:
        detail = 'not ignored by git: ' + ', '.join(missing or [])
    return dict(name='Git ignore', ok=ok, detail=detail, fix='' if ok else 'tmv setup (adds the Tomville block to .gitignore)',
                required=False)
