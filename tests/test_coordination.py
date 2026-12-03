from pathlib import Path

import pytest

from tomville.core import coordination
from tomville.core.models import Card, Column
from tomville.core.settings import AgentSpec, OfficeSettings


def settings():
    return OfficeSettings(agents={
        "codex": AgentSpec("codex", "codex", place="here"),
        "damdir": AgentSpec("damdir", "codex", place="worktree"),
    })


def test_roster_exposes_live_assignment_workspace_and_stale_snapshot(tmp_path, monkeypatch):
    state = tmp_path / ".tomville"
    state.mkdir()
    (state / "team.json").write_text('{"agents": {"damdir": {"pane": "old:pane"}}}')
    live = {"agents": [{"name": "codex", "agent": "codex", "agent_status": "working", "pane_id": "p1"},
                       {"name": "damdir", "agent": "codex", "agent_status": "blocked", "pane_id": "p2", "workspace_id": "work-2", "cwd": "/work/damdir"}]}
    monkeypatch.setattr(coordination, "herdr", lambda *args: live)
    monkeypatch.setattr(coordination, "_branch", lambda path: (path, "issue-123"))
    rows = coordination.roster(tmp_path, settings(), [Card("#123", "Expose roster", Column.DOING, "damdir")])
    damdir = next(row for row in rows if row["name"] == "damdir")
    assert damdir["availability"] == "available"
    assert damdir["snapshot"] == "stale"
    assert damdir["assignments"] == ["#123"]
    assert (damdir["worktree"], damdir["branch"], damdir["workspace_id"]) == ("/work/damdir", "issue-123", "work-2")


def test_recipient_distinguishes_stale_and_permission_errors(tmp_path, monkeypatch):
    state = tmp_path / ".tomville"
    state.mkdir()
    (state / "team.json").write_text('{"agents": {"damdir": {"pane": "old:pane"}}}')
    monkeypatch.setattr(coordination, "herdr", lambda *args: {"agents": []})
    with pytest.raises(OSError, match="saved pane old:pane"):
        coordination.recipient(tmp_path, settings(), "damdir")
    monkeypatch.setattr(coordination, "herdr", lambda *args: (_ for _ in ()).throw(OSError("Operation not permitted")))
    with pytest.raises(OSError, match="access is denied"):
        coordination.recipient(tmp_path, settings(), "damdir")


def test_source_mtime_reads_only_source_python_files(tmp_path):
    source = tmp_path / "src" / "tomville"
    source.mkdir(parents=True)
    module = source / "app.py"
    module.write_text("x = 1\n")
    assert coordination is not None
    from tomville.cli import source_mtime
    assert source_mtime(tmp_path) == module.stat().st_mtime
