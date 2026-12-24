"""Worktree checks and safe pruning of extra worktrees on merged branches."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import shlex
import subprocess
import time

from tomville.core.commands import run_command
from tomville.core.settings import OfficeSettings
from tomville.core.team import worktree_path


@dataclass(frozen=True)
class WorktreeStatus:
    """One `git worktree list` entry with merge, cleanliness, and removal state."""

    path: Path
    branch: str
    kind: str  # 'main' | 'current' | 'agent' | 'extra'
    merged: bool
    pr: int | None = None
    pr_head_oid: str = ''
    pr_url: str = ''
    local_tip: str = ''
    dirty: bool | None = None
    unpushed: bool = False
    locked: bool = False
    error: str = ''
    removable: bool = False
    reason: str = ''

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data['path'] = str(self.path)
        return data


def _worktree_blocks(project: Path, *, timeout: float = 5.0) -> list[dict[str, str]]:
    listing = run_command(['git', 'worktree', 'list', '--porcelain', '-z'], project, timeout=timeout)
    blocks: list[dict[str, str]] = []
    for block in listing.split('\0\0'):
        fields: dict[str, str] = {}
        for field in block.split('\0'):
            key, _, value = field.partition(' ')
            if key:
                fields[key] = value
        if fields:
            blocks.append(fields)
    return blocks


def external_check(project: Path) -> dict[str, object]:
    """List external checkouts; spend at most three seconds on Git subprocesses."""
    deadline = time.monotonic() + 3
    entries: list[dict[str, object]] = []
    check: dict[str, object] = dict(name='External worktrees', ok=True, detail='none',
                                  fix='', required=False, worktrees=entries)
    try:
        blocks = _worktree_blocks(project, timeout=1)
    except (OSError, subprocess.SubprocessError) as exc:
        check['detail'] = f'Git worktree listing unavailable: {exc}'
        return check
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


def _target_ref(project: Path, *, timeout: float = 2.0) -> str:
    for ref in ('origin/main', 'main'):
        try:
            run_command(['git', 'rev-parse', '--verify', '--quiet', ref], project, timeout=timeout)
            return ref
        except (OSError, subprocess.SubprocessError):
            continue
    return ''


def _is_ancestor(project: Path, ref: str, target: str, *, timeout: float = 2.0) -> bool:
    if not ref or not target:
        return False
    try:
        run_command(['git', 'merge-base', '--is-ancestor', ref, target], project, timeout=timeout)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _merged_pr(project: Path, branch: str, repo: str, *, timeout: float = 5.0) -> dict[str, object] | None:
    args = ['gh', 'pr', 'list', '--head', branch, '--state', 'merged', '--json',
            'number,headRefOid,headRefName,mergedAt,url']
    if repo:
        args += ['--repo', repo]
    raw = run_command(args, project, timeout=timeout)
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError('invalid GitHub PR list')
    matching = [row for row in rows if isinstance(row, dict) and row.get('headRefName', branch) == branch]
    if not matching:
        return None
    return max(matching, key=lambda row: (str(row.get('mergedAt') or ''), int(row.get('number') or 0)))


def _reason_for(entry: WorktreeStatus) -> tuple[bool, str]:
    if not entry.merged:
        return False, 'branch not merged'
    if entry.kind == 'main':
        return False, 'main checkout (kept)'
    if entry.kind == 'current':
        return False, 'current folder (kept)'
    if entry.kind == 'agent':
        return False, "agent's own worktree (kept; switches to a new branch on its next issue)"
    if entry.error:
        return False, f'{entry.error} (kept)'
    if entry.locked:
        return False, 'worktree is locked (kept)'
    if entry.dirty and entry.unpushed:
        return False, 'uncommitted changes and unpushed commits (kept)'
    if entry.dirty:
        return False, 'uncommitted changes (kept)'
    if entry.unpushed:
        return False, 'unpushed commits after merge (kept)'
    return True, f'PR #{entry.pr} merged' if entry.pr is not None else 'merged'


def find_worktrees(
    project: Path,
    settings: OfficeSettings | None = None,
    *,
    cwd: Path | None = None,
    deadline_seconds: float = 15.0,
) -> list[WorktreeStatus]:
    """Inspect all registered worktrees for merged branch, dirty, and unpushed state."""
    deadline = time.monotonic() + deadline_seconds
    blocks = _worktree_blocks(project, timeout=min(5.0, max(0.5, deadline - time.monotonic())))
    if not blocks or 'worktree' not in blocks[0]:
        return []
    main = Path(blocks[0]['worktree']).resolve()
    managed = worktree_path(main, '').resolve()
    current = (cwd or Path.cwd()).resolve()
    project_resolved = project.resolve()
    use_github = settings is None or (settings.source == 'github' and not settings.demo)
    repo = settings.repo if settings is not None else ''
    gh_offline = False
    target_ref: str | None = None
    pr_cache: dict[str, dict[str, object] | None] = {}
    results: list[WorktreeStatus] = []

    for block in blocks:
        if 'worktree' not in block:
            continue
        path = Path(block['worktree']).resolve()
        if path == main:
            kind = 'main'
        elif path.is_relative_to(managed):
            kind = 'agent'
        elif current.is_relative_to(path) or project_resolved.is_relative_to(path):
            kind = 'current'
        else:
            kind = 'extra'

        branch = block.get('branch', '').removeprefix('refs/heads/') if 'branch' in block else ''
        locked = 'locked' in block
        dirty: bool | None = None
        local_tip = ''
        error = ''
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            error = 'status not checked (time budget exceeded)'
        else:
            try:
                dirty = bool(run_command(
                    ['git', '--no-optional-locks', '-C', str(path), 'status', '--porcelain'],
                    project,
                    timeout=min(2.0, remaining),
                ))
                local_tip = run_command(
                    ['git', '-C', str(path), 'rev-parse', 'HEAD'],
                    project,
                    timeout=min(2.0, max(0.2, deadline - time.monotonic())),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                error = f'status unavailable: {exc}'

        merged = False
        pr_number: int | None = None
        pr_head_oid = ''
        pr_url = ''
        unpushed = False

        if branch and branch != 'main' and kind != 'main':
            if use_github and not gh_offline:
                if branch not in pr_cache:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        gh_offline = True
                    else:
                        try:
                            pr_cache[branch] = _merged_pr(project, branch, repo, timeout=min(5.0, remaining))
                        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
                            gh_offline = True
                if not gh_offline:
                    pr = pr_cache.get(branch)
                    if pr is not None:
                        merged = True
                        num = pr.get('number')
                        pr_number = int(num) if isinstance(num, int) and not isinstance(num, bool) else None
                        pr_head_oid = str(pr.get('headRefOid') or '')
                        pr_url = str(pr.get('url') or '')
                        if pr_head_oid and local_tip and local_tip != pr_head_oid:
                            unpushed = True
                        elif pr_head_oid:
                            try:
                                branch_tip = run_command(
                                    ['git', 'rev-parse', f'refs/heads/{branch}'],
                                    project,
                                    timeout=min(2.0, max(0.2, deadline - time.monotonic())),
                                )
                                if branch_tip != pr_head_oid:
                                    unpushed = True
                            except (OSError, subprocess.SubprocessError):
                                pass
            if not use_github or gh_offline:
                if target_ref is None:
                    target_ref = _target_ref(project, timeout=min(2.0, max(0.2, deadline - time.monotonic())))
                if target_ref and _is_ancestor(project, f'refs/heads/{branch}', target_ref,
                                               timeout=min(2.0, max(0.2, deadline - time.monotonic()))):
                    merged = True
                    if local_tip and not _is_ancestor(project, local_tip, target_ref,
                                                      timeout=min(2.0, max(0.2, deadline - time.monotonic()))):
                        unpushed = True

        entry = WorktreeStatus(
            path=path,
            branch=branch,
            kind=kind,
            merged=merged,
            pr=pr_number,
            pr_head_oid=pr_head_oid,
            pr_url=pr_url,
            local_tip=local_tip,
            dirty=dirty,
            unpushed=unpushed,
            locked=locked,
            error=error,
        )
        removable, reason = _reason_for(entry)
        results.append(WorktreeStatus(
            path=entry.path,
            branch=entry.branch,
            kind=entry.kind,
            merged=entry.merged,
            pr=entry.pr,
            pr_head_oid=entry.pr_head_oid,
            pr_url=entry.pr_url,
            local_tip=entry.local_tip,
            dirty=entry.dirty,
            unpushed=entry.unpushed,
            locked=entry.locked,
            error=entry.error,
            removable=removable,
            reason=reason,
        ))
    return results


def prune_question(entry: WorktreeStatus) -> str:
    """Format the confirmation prompt for removing a merged worktree and its branch."""
    label = f'PR #{entry.pr} merged' if entry.pr is not None else 'merged'
    return f'Remove worktree {entry.path} and branch {entry.branch} ({label})? [y/N]'


def remove_worktree(
    project: Path,
    entry: WorktreeStatus,
    *,
    cwd: Path | None = None,
) -> tuple[bool, str]:
    """Safely remove an extra merged worktree (without `--force`) and delete its branch."""
    if not entry.merged or entry.kind != 'extra' or not entry.removable:
        return False, entry.reason or 'worktree is not safely removable'
    current = (cwd or Path.cwd()).resolve()
    project_resolved = project.resolve()
    if current.is_relative_to(entry.path) or project_resolved.is_relative_to(entry.path):
        return False, 'current folder (kept)'
    if not entry.path.exists():
        return False, 'worktree folder is missing (kept)'
    try:
        blocks = _worktree_blocks(project, timeout=5.0)
        if not blocks or 'worktree' not in blocks[0]:
            return False, 'worktree listing unavailable (kept)'
        main = Path(blocks[0]['worktree']).resolve()
        managed = worktree_path(main, '').resolve()
        if entry.path == main or entry.path.is_relative_to(managed):
            return False, 'protected worktree (kept)'
        if run_command(['git', '--no-optional-locks', '-C', str(entry.path), 'status', '--porcelain'], project, timeout=5.0):
            return False, 'uncommitted changes (kept)'
        tip = run_command(['git', '-C', str(entry.path), 'rev-parse', 'HEAD'], project, timeout=5.0)
        if entry.local_tip and tip != entry.local_tip:
            return False, 'unpushed commits or branch changed (kept)'
        if entry.pr_head_oid and tip != entry.pr_head_oid:
            return False, 'unpushed commits after merge (kept)'
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f'cannot verify worktree safety: {exc}'

    run_command(['git', 'worktree', 'remove', str(entry.path)], project, timeout=10.0)
    branch_note = f'and branch {entry.branch}'
    if entry.branch and entry.branch != 'main':
        flag = '-D' if entry.pr is not None else '-d'
        try:
            if entry.local_tip:
                branch_tip = run_command(['git', 'rev-parse', f'refs/heads/{entry.branch}'], project, timeout=5.0)
                if branch_tip != entry.local_tip:
                    return True, f'Removed worktree {entry.path}; kept branch {entry.branch} (branch moved)'
            run_command(['git', 'branch', flag, entry.branch], project, timeout=5.0)
        except (OSError, subprocess.SubprocessError) as exc:
            branch_note = f'(kept branch {entry.branch}: {exc})'
    return True, f'Removed worktree {entry.path} {branch_note}'


def prune_worktrees(
    project: Path,
    settings: OfficeSettings,
    *,
    dry_run: bool = False,
    yes: bool = False,
    confirm: Callable[[str], bool] | None = None,
    cwd: Path | None = None,
) -> dict[str, object]:
    """List merged worktrees and remove safe extra ones when confirmed (or `--yes`)."""
    entries = find_worktrees(project, settings, cwd=cwd)
    merged = [entry for entry in entries if entry.merged]
    rows: list[dict[str, object]] = []
    removed: list[str] = []
    kept: list[str] = []

    for entry in merged:
        row = entry.to_dict()
        if dry_run:
            row['action'] = 'would_remove' if entry.removable else 'kept'
            row['message'] = entry.reason
            if not entry.removable:
                kept.append(str(entry.path))
        elif not entry.removable:
            row['action'] = 'kept'
            row['message'] = entry.reason
            kept.append(str(entry.path))
        else:
            approved = yes
            if not approved:
                if confirm is None:
                    raise ValueError('worktree prune requires a terminal for confirmation, or --yes / --dry-run')
                approved = confirm(prune_question(entry))
            if not approved:
                row['action'] = 'kept'
                row['message'] = 'declined by user (kept)'
                kept.append(str(entry.path))
            else:
                ok, message = remove_worktree(project, entry, cwd=cwd)
                if ok:
                    row['action'] = 'removed'
                    row['message'] = message
                    removed.append(str(entry.path))
                else:
                    row['action'] = 'kept'
                    row['message'] = message
                    kept.append(str(entry.path))
        rows.append(row)

    return {'worktrees': rows, 'removed': removed, 'kept': kept}


def merged_check(project: Path, settings: OfficeSettings | None = None) -> dict[str, object]:
    """Read-only doctor check for worktrees still on merged branches."""
    check: dict[str, object] = dict(name='Merged worktrees', ok=True, detail='none',
                                  fix='', required=False, worktrees=[])
    try:
        entries = find_worktrees(project, settings, deadline_seconds=3.0)
    except (OSError, subprocess.SubprocessError) as exc:
        check['detail'] = f'Git worktree listing unavailable: {exc}'
        return check
    merged = [entry for entry in entries if entry.merged and entry.kind != 'main']
    if not merged:
        return check
    details = []
    for entry in merged:
        tag = f'PR #{entry.pr} merged' if entry.pr is not None else 'merged'
        details.append(f'{entry.path} (branch {entry.branch}, {tag} — {entry.reason})')
    check.update(
        ok=False,
        detail='; '.join(details),
        fix='Run `tmv worktree prune` to inspect or remove merged extra worktrees',
        worktrees=[entry.to_dict() for entry in merged],
    )
    return check
