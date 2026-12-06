"""Read-only checks for legacy worktrees outside the managed project folder."""
from __future__ import annotations

from pathlib import Path
import shlex
import subprocess
import time

from tomville.core.commands import run_command
from tomville.core.team import worktree_path


def external_check(project: Path) -> dict[str, object]:
    """List external checkouts; spend at most three seconds on Git subprocesses."""
    deadline = time.monotonic() + 3
    entries: list[dict[str, object]] = []
    check: dict[str, object] = dict(name='External worktrees', ok=True, detail='none',
                                  fix='', required=False, worktrees=entries)
    try:
        listing = run_command(['git', 'worktree', 'list', '--porcelain', '-z'], project, timeout=1)
    except (OSError, subprocess.SubprocessError) as exc:
        check['detail'] = f'Git worktree listing unavailable: {exc}'
        return check
    blocks: list[dict[str, str]] = []
    for block in listing.split('\0\0'):
        fields = {}
        for field in block.split('\0'):
            key, _, value = field.partition(' ')
            if key:
                fields[key] = value
        if fields:
            blocks.append(fields)
    if not blocks or 'worktree' not in blocks[0]:
        return check
    main = Path(blocks[0]['worktree']).resolve()
    managed = worktree_path(main, '').resolve()
    for block in blocks[1:]:
        if 'worktree' not in block:
            continue
        path = Path(block['worktree']).resolve()
        if path == main or path.is_relative_to(managed):
            continue
        entry: dict[str, object] = dict(path=str(path), branch=block.get('branch', '(detached)').removeprefix('refs/heads/'), dirty=None)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            entry['error'] = 'status not checked (time budget exceeded)'
        else:
            try:
                entry['dirty'] = bool(run_command(['git', '--no-optional-locks', '-C', str(path), 'status', '--porcelain'], project,
                                                 timeout=min(.5, remaining)))
            except (OSError, subprocess.SubprocessError) as exc:
                entry['error'] = f'status unavailable: {exc}'
        entries.append(entry)
    if entries:
        check.update(ok=False, detail='; '.join(
            f"{entry['path']} (branch {entry['branch']})" +
            (' — uncommitted changes' if entry['dirty'] else '') +
            (f" — {entry['error']}" if 'error' in entry else '') for entry in entries),
            fix='Finish or commit the work, then ' + '; '.join(
                shlex.join(['git', 'worktree', 'remove', str(entry['path'])]) for entry in entries) +
            '; new workers use .tomville/worktrees/<name> (#196)')
    return check
