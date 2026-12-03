"""Safe, read-only coordination data for a lead and its local agents.

The team snapshot records panes Tomville created, but it is never a source of
truth about a *currently live* session. This module reconciles that snapshot
with ``herdr agent list`` before displaying an assignment or sending a prompt.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from tomville.core.models import Column
from tomville.core.team import agent_name, herdr, load_state


def access_error(error: Exception) -> OSError:
    """Make herdr failures explicit and useful to the person at the lead pane."""
    detail = str(error).strip() or "unknown herdr error"
    lowered = detail.lower()
    if any(value in lowered for value in ("operation not permitted", "permission denied", "access denied")):
        detail += ". Herdr access is denied; run this command from the lead's herdr session and check its socket permissions."
    elif "no such file" in lowered or "socket" in lowered or "connection" in lowered:
        detail += ". Start herdr, then run this command from the same local herdr session as the team."
    return OSError("Cannot query live agents: " + detail)


def _branch(path: str) -> tuple[str, str]:
    """Return a worktree path and branch without changing that checkout."""
    if not path:
        return "", ""
    try:
        result = subprocess.run(
            ["git", "-C", path, "branch", "--show-current"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return path, f"unavailable: {error}"
    if result.returncode:
        return path, "unavailable: not a git checkout"
    return path, result.stdout.strip() or "detached"


def roster(project: Path, settings, cards=()):
    """Return configured agents with live status, task, branch, and workspace.

    The function only reads herdr, git, and the saved team snapshot. A stale
    pane record is surfaced as data; it is never used to guess an agent's work.
    """
    state = load_state(project)
    try:
        live_rows = herdr(project, "agent", "list").get("agents", [])
    except OSError as error:
        raise access_error(error) from error
    live_by_name = {agent_name(row): row for row in live_rows if agent_name(row)}
    configured = getattr(settings, "agents", {}) or {}
    names = list(configured) or sorted(live_by_name)
    result = []
    for name in names:
        saved = state.get("agents", {}).get(name, {})
        live = live_by_name.get(name)
        if live is None:
            availability = "stale" if saved else "unavailable"
            detail = (f"saved pane {saved.get('pane')} is no longer live; run `tmv up` to reconcile it"
                      if saved else "not reported by herdr; start or reconnect this configured agent")
            result.append({"name": name, "availability": availability, "status": "offline",
                           "pane_id": saved.get("pane", ""), "workspace_id": "", "worktree": "",
                           "branch": "", "assignments": [], "detail": detail})
            continue
        pane = live.get("pane_id", "")
        snapshot = "current" if not saved or saved.get("pane") == pane else "stale"
        worktree, branch = _branch(live.get("foreground_cwd") or live.get("cwd") or "")
        assignments = [card.id for card in cards if getattr(card, "agent", None) == name
                       and getattr(card, "column", None) is not Column.DONE]
        detail = "" if snapshot == "current" else f"saved pane {saved.get('pane')} differs from live pane {pane}"
        result.append({"name": name, "availability": "available", "snapshot": snapshot,
                       "status": live.get("agent_status", "unknown"), "pane_id": pane,
                       "workspace_id": live.get("workspace_id", ""), "worktree": worktree,
                       "branch": branch, "assignments": assignments, "detail": detail})
    return result


def recipient(project: Path, settings, name: str) -> dict:
    """Resolve a configured, live recipient to its present pane ID."""
    row = next((item for item in roster(project, settings) if item["name"] == name), None)
    if row is None:
        raise ValueError(f"{name} is not configured for this ville; run `tmv status` to see available agents")
    if row["availability"] != "available":
        raise OSError(f"{name} is unavailable: {row['detail']}")
    return row
