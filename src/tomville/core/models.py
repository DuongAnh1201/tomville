"""Shared types used by every part of Tomville.

These are the contract between the event reader (M2), the world model (M3) and
the renderer. Change them only through the lead (see AGENTS.md).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class Status(StrEnum):
    """An agent's lifecycle state, exactly as herdr reports it."""

    WORKING = "working"
    BLOCKED = "blocked"
    DONE = "done"
    IDLE = "idle"
    UNKNOWN = "unknown"

    @classmethod
    def from_herdr(cls, value: str | None) -> Status:
        """Map a herdr `agent_status` string; anything unexpected is UNKNOWN."""
        try:
            return cls(value or "")
        except ValueError:
            return cls.UNKNOWN


@dataclass(frozen=True)
class Agent:
    """One agent in a herdr pane."""

    name: str
    kind: str
    status: Status
    pane_id: str
    tab_id: str = ""
    workspace_id: str = ""
    cwd: str = ""
    focused: bool = False
    title: str = ""
    state_change_seq: int | None = field(default=None, compare=False)

    @classmethod
    def from_herdr(cls, data: dict[str, Any]) -> Agent:
        """Build from one entry of `herdr agent list` (`result.agents[]`)."""
        kind = data.get("agent") or "unknown"
        return cls(
            name=data.get("name") or kind,
            kind=kind,
            status=Status.from_herdr(data.get("agent_status")),
            pane_id=data["pane_id"],
            tab_id=data.get("tab_id", ""),
            workspace_id=data.get("workspace_id", ""),
            cwd=data.get("cwd", ""),
            focused=bool(data.get("focused", False)),
            title=data.get("terminal_title_stripped", ""),
            state_change_seq=(
                data.get("state_change_seq")
                if isinstance(data.get("state_change_seq"), int)
                else None
            ),
        )


class Column(StrEnum):
    """A board column. GitHub labels `status:<column>`; a closed issue is DONE."""

    TODO = "todo"
    DOING = "doing"
    REVIEW = "review"
    DONE = "done"


class TimelineType(StrEnum):
    """Normalized event kinds persisted in the local activity timeline."""

    AGENT_APPEARED = "agent_appeared"
    STATUS_CHANGED = "status_changed"
    BLOCKED = "blocked"
    APPROVAL_NEEDED = "approval_needed"
    LOGIN_NEEDED = "login_needed"
    MERGE_CONFLICT = "merge_conflict"
    RESUMED = "resumed"
    TASK_MOVED = "task_moved"
    TASK_REMOVED = "task_removed"
    AGENT_GONE = "agent_gone"
    MESSAGE_SENT = "message_sent"
    DOC_CHANGED = "doc_changed"
    BOARD_OFFLINE = "board_offline"
    BOARD_ONLINE = "board_online"
    RESOLVED = "resolved"


class Severity(StrEnum):
    INFO = "info"
    NORMAL = "normal"
    WARNING = "warning"
    ACTION = "action"
    URGENT = "urgent"
    CRITICAL = "critical"


class WorkCategory(StrEnum):
    """The kind of work associated with an agent, task, or activity event."""

    PLANNING = "planning"
    DEVELOPMENT = "development"
    RESEARCH = "research"
    REVIEW = "review"
    TESTING = "testing"
    DOCUMENTATION = "documentation"
    DEPLOYMENT = "deployment"
    COORDINATION = "coordination"
    IDLE = "idle"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class TimelineEvent:
    """One source-normalized, append-only event record."""

    id: str
    time: datetime
    source: str
    type: TimelineType
    message: str
    severity: Severity = Severity.INFO
    agent: str | None = None
    task_id: str | None = None
    pane_id: str | None = None
    url: str | None = None
    related_event_id: str | None = None
    work_category: WorkCategory = WorkCategory.UNKNOWN
    work_category_inferred: bool = True
    needs_user_action: bool = False
    title: str | None = None
    action: str | None = None
    source_event_sequence: int | None = None


@dataclass(frozen=True)
class AttentionItem:
    """An unresolved event that requires a person to take action."""

    id: str
    agent: str | None
    task_id: str | None
    reason: str
    created_at: datetime
    pane_id: str | None
    url: str | None
    severity: Severity
    title: str | None = None
    action: str | None = None
    source_event_sequence: int | None = None
    source_type: TimelineType | None = None


@dataclass(frozen=True)
class Card:
    """One task on the board: a GitHub issue or a TASKS.md row."""

    id: str  # "#12" for an issue, "T1" for a TASKS.md row
    title: str
    column: Column
    agent: str | None = None  # from an `agent:<name>` label
    url: str = ""
    work_category: WorkCategory | None = None


@dataclass(frozen=True)
class Message:
    """One prompt from one agent to another, from the message log."""

    time: datetime
    sender: str | None  # None when the sender is unknown (shown as "?")
    to: str
    text: str
    via: str  # "send" (tmv send), "hook" (Claude hook) or "guess" (timing)


# Events: what the event reader hands to the world model.


@dataclass(frozen=True)
class AgentAppeared:
    agent: Agent


@dataclass(frozen=True)
class AgentStatusChanged:
    name: str
    old: Status
    new: Status
    state_change_seq: int | None = None


@dataclass(frozen=True)
class AgentLeft:
    name: str
    pane_id: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class CardChanged:
    card: Card
    old_column: Column | None  # None for a new card


@dataclass(frozen=True)
class CardRemoved:
    id: str


@dataclass(frozen=True)
class MessageSent:
    message: Message


@dataclass(frozen=True)
class DocChanged:
    """One line of the doc change log: `who` did `op` to `path` (maybe one section)."""
    who: str
    path: str
    op: str
    section: str | None = None


@dataclass(frozen=True)
class BoardOffline:
    since: datetime


@dataclass(frozen=True)
class BoardOnline:
    pass


@dataclass(frozen=True)
class ReportedEvent:
    """A normalized intervention/activity event supplied by a source adapter."""

    source: str
    type: TimelineType
    message: str
    severity: Severity = Severity.INFO
    agent: str | None = None
    task_id: str | None = None
    pane_id: str | None = None
    url: str | None = None
    related_event_id: str | None = None
    work_category: WorkCategory | None = None
    needs_user_action: bool = False
    title: str | None = None
    action: str | None = None
    source_event_sequence: int | None = None


Event = (
    AgentAppeared
    | AgentStatusChanged
    | AgentLeft
    | CardChanged
    | CardRemoved
    | MessageSent
    | DocChanged
    | BoardOffline
    | BoardOnline
    | ReportedEvent
)
