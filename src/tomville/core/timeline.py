"""Normalized, append-only event history and human-intervention rules."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import uuid

from tomville.core.messages import repo_root
from tomville.core.models import (
    AgentAppeared, AgentLeft, AgentStatusChanged, AttentionItem, BoardOffline,
    BoardOnline, CardChanged, CardRemoved, Column, DocChanged, Event,
    MessageSent, ReportedEvent, Severity, Status, TimelineEvent, TimelineType,
    WorkCategory,
)
from tomville.core.presentation import resolve_work_category

LOG = Path('.tomville') / 'events.jsonl'
MAX_MESSAGE = 500


def _record(source: str, kind: TimelineType, message: str, *, now=None,
            severity=Severity.INFO, agent=None, task_id=None, pane_id=None,
            url=None, related_event_id=None, work_category=None,
            work_category_inferred=True, needs_user_action=False, title=None,
            action=None, source_event_sequence=None) -> TimelineEvent:
    return TimelineEvent(
        id=uuid.uuid4().hex,
        time=now or datetime.now(timezone.utc),
        source=source,
        type=kind,
        message=message[:MAX_MESSAGE],
        severity=severity,
        agent=agent,
        task_id=task_id,
        pane_id=pane_id,
        url=url,
        related_event_id=related_event_id,
        work_category=work_category or WorkCategory.UNKNOWN,
        work_category_inferred=work_category_inferred,
        needs_user_action=needs_user_action,
        title=title,
        action=action,
        source_event_sequence=source_event_sequence,
    )


def normalize(
    event: Event,
    agents: dict[str, object],
    board_source='github',
    *,
    now=None,
    agent_categories: dict[str, WorkCategory | str] | None = None,
) -> TimelineEvent:
    """Convert a domain event into the stable record stored and evaluated."""
    agent_categories = agent_categories or {}

    def category(source, kind, message, *, explicit=None, task_category=None, agent=None):
        return resolve_work_category(
            explicit=explicit,
            task_category=task_category,
            agent_category=agent_categories.get(agent) if agent else None,
            source=source,
            event_type=kind,
            message=message,
        )

    if isinstance(event, ReportedEvent):
        work_category, inferred = category(
            event.source, event.type.value, event.message,
            explicit=event.work_category, agent=event.agent,
        )
        return _record(event.source, event.type, event.message, now=now,
                       severity=event.severity, agent=event.agent,
                       task_id=event.task_id, pane_id=event.pane_id,
                       url=event.url, related_event_id=event.related_event_id,
                       work_category=work_category, work_category_inferred=inferred,
                       needs_user_action=event.needs_user_action,
                       title=event.title, action=event.action,
                       source_event_sequence=event.source_event_sequence)
    if isinstance(event, AgentAppeared):
        agent = event.agent
        message = f'{agent.name} appeared ({agent.status})'
        work_category, inferred = category(
            'herdr', TimelineType.STATUS_CHANGED.value, message, agent=agent.name,
        )
        return _record('herdr', TimelineType.AGENT_APPEARED,
                       message, now=now, agent=agent.name, pane_id=agent.pane_id,
                       work_category=work_category, work_category_inferred=inferred)
    if isinstance(event, AgentStatusChanged):
        agent = agents.get(event.name)
        if event.new is Status.BLOCKED:
            kind, severity, message = TimelineType.BLOCKED, Severity.URGENT, f'{event.name} is blocked'
        elif event.old is Status.BLOCKED:
            kind, severity, message = TimelineType.RESUMED, Severity.INFO, f'{event.name} resumed'
        else:
            kind, severity, message = TimelineType.STATUS_CHANGED, Severity.INFO, f'{event.name} became {event.new}'
        work_category, inferred = category('herdr', kind.value, message, agent=event.name)
        return _record('herdr', kind, message, now=now, severity=severity,
                       agent=event.name, pane_id=getattr(agent, 'pane_id', None),
                       work_category=work_category, work_category_inferred=inferred)
    if isinstance(event, AgentLeft):
        message = f'{event.name} left or exited'
        work_category, inferred = category('herdr', TimelineType.AGENT_GONE.value, message, agent=event.name)
        return _record('herdr', TimelineType.AGENT_GONE, f'{event.name} left or exited',
                       now=now, severity=Severity.CRITICAL, agent=event.name,
                       pane_id=event.pane_id, work_category=work_category,
                       work_category_inferred=inferred)
    if isinstance(event, CardChanged):
        card = event.card
        if card.column is Column.DONE:
            kind, severity = TimelineType.RESOLVED, Severity.INFO
            message = f'{card.id} completed: {card.title}'
        else:
            kind = TimelineType.TASK_MOVED
            severity = Severity.URGENT if card.column is Column.REVIEW else Severity.NORMAL
            old = f'{event.old_column} → ' if event.old_column else ''
            message = f'{card.id} {old}{card.column}: {card.title}'
        agent = agents.get(card.agent) if card.agent else None
        work_category, inferred = category(
            board_source, kind.value, message,
            task_category=card.work_category, agent=card.agent,
        )
        return _record(board_source, kind, message, now=now, severity=severity,
                       agent=card.agent, task_id=card.id,
                       pane_id=getattr(agent, 'pane_id', None), url=card.url,
                       work_category=work_category, work_category_inferred=inferred)
    if isinstance(event, CardRemoved):
        message = f'{event.id} closed or removed'
        work_category, inferred = category(board_source, TimelineType.RESOLVED.value, message)
        return _record(board_source, TimelineType.RESOLVED, f'{event.id} closed or removed',
                       now=now, task_id=event.id, work_category=work_category,
                       work_category_inferred=inferred)
    if isinstance(event, MessageSent):
        message = event.message
        content = re.sub(r'<[^>]+>', '', message.text).strip().replace('\n', ' ') if message.via.startswith('telegram') else message.text
        source = 'telegram' if message.via.startswith('telegram') else 'agent'
        summary = f'{"📱 " if message.via.startswith("telegram") else ""}{message.sender or "?"} → {message.to}: {content}'
        work_category, inferred = category(source, TimelineType.MESSAGE_SENT.value, summary, agent=message.sender)
        return _record('telegram' if message.via.startswith('telegram') else 'agent',
                       TimelineType.MESSAGE_SENT,
                       summary, now=now, agent=message.sender,
                       work_category=work_category, work_category_inferred=inferred)
    if isinstance(event, DocChanged):
        detail = f'{event.who} {event.op} {event.path}'
        if event.section:
            detail += f' › {event.section}'
        source = 'agent' if event.who != 'tom' else 'tomville'
        work_category, inferred = category(source, TimelineType.DOC_CHANGED.value, detail, agent=event.who)
        return _record('agent' if event.who != 'tom' else 'tomville',
                       TimelineType.DOC_CHANGED, detail, now=now, agent=event.who,
                       work_category=work_category, work_category_inferred=inferred)
    if isinstance(event, BoardOffline):
        return _record(board_source, TimelineType.BOARD_OFFLINE,
                       f'Board offline since {event.since.isoformat()}', now=now,
                       severity=Severity.WARNING)
    if isinstance(event, BoardOnline):
        return _record(board_source, TimelineType.BOARD_ONLINE, 'Board online', now=now)
    raise TypeError(f'unsupported timeline event: {type(event).__name__}')


class TimelineStore:
    """Append normalized records under the main checkout, including worktrees."""

    def __init__(self, project: Path):
        self.root = repo_root(Path(project))
        self.path = self.root / LOG

    def read(self) -> list[TimelineEvent]:
        if not self.path.exists():
            return []
        records = []
        with self.path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    data = json.loads(line)
                    data['time'] = datetime.fromisoformat(data['time'])
                    data['type'] = TimelineType(data['type'])
                    data['severity'] = Severity(data.get('severity', 'info'))
                    data = {key: value for key, value in data.items()
                            if key in TimelineEvent.__dataclass_fields__}
                    try:
                        data['work_category'] = WorkCategory(data.get('work_category', 'unknown'))
                    except (ValueError, TypeError):
                        # CategorizedTimeline may persist categories supplied by
                        # a custom scheme; keep the shared TimelineEvent model
                        # closed while allowing its reader to ignore that value.
                        data['work_category'] = WorkCategory.UNKNOWN
                    records.append(TimelineEvent(**data))
                except (ValueError, TypeError, KeyError):
                    continue
        return records

    def append(self, record: TimelineEvent) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(record)
        data['time'] = record.time.isoformat()
        data['type'] = record.type.value
        data['severity'] = record.severity.value
        line = (json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, line)
        finally:
            os.close(descriptor)


class AttentionRules:
    """Derive unresolved human work from normalized timeline events."""

    REQUIRES_HUMAN = {
        TimelineType.APPROVAL_NEEDED,
        TimelineType.LOGIN_NEEDED,
        TimelineType.MERGE_CONFLICT,
        TimelineType.AGENT_GONE,
    }
    PRIORITY = {
        Severity.INFO: 0,
        Severity.NORMAL: 1,
        Severity.WARNING: 2,
        Severity.ACTION: 3,
        Severity.URGENT: 3,
        Severity.CRITICAL: 4,
    }

    def __init__(self):
        self.items: dict[str, AttentionItem] = {}

    def restore(self, records: list[TimelineEvent]) -> None:
        for record in records:
            self.apply(record)

    def apply(self, record: TimelineEvent) -> list[AttentionItem]:
        """Apply a record and return items it resolved, if any."""
        resolved = []
        if record.type in (TimelineType.RESUMED, TimelineType.RESOLVED, TimelineType.AGENT_APPEARED):
            for key, item in list(self.items.items()):
                exact = record.related_event_id == item.id
                same_task = bool(record.task_id and record.task_id == item.task_id)
                same_agent = bool(record.agent and record.agent == item.agent)
                returned = record.type is TimelineType.AGENT_APPEARED and item.source_type is TimelineType.AGENT_GONE
                resumed = record.type is TimelineType.RESUMED and same_agent and item.source_type is TimelineType.BLOCKED
                if exact or same_task or resumed or returned:
                    resolved.append(self.items.pop(key))
        actionable = record.needs_user_action or record.type in self.REQUIRES_HUMAN
        if actionable:
            title = record.title or (f"{record.agent} needs attention" if record.agent else record.message)
            action = record.action or ("Open agent" if record.pane_id or record.agent else "Review task")
            self.items[record.id] = AttentionItem(
                id=record.id,
                agent=record.agent,
                task_id=record.task_id,
                reason=record.message,
                created_at=record.time,
                pane_id=record.pane_id,
                url=record.url,
                severity=Severity.CRITICAL if record.severity is Severity.CRITICAL else Severity.ACTION,
                title=title,
                action=action,
                source_event_sequence=record.source_event_sequence,
                source_type=record.type,
            )
        return resolved

    def ordered(self) -> list[AttentionItem]:
        return sorted(self.items.values(), key=lambda item: (
            -self.PRIORITY[item.severity], item.created_at, item.id,
        ))


def resolution_record(item: AttentionItem, cause: TimelineEvent) -> TimelineEvent:
    """Append an explicit resolved event linked to the original attention item."""
    return _record(cause.source, TimelineType.RESOLVED,
                   f'Resolved: {item.reason} ({cause.message})', now=cause.time,
                   severity=Severity.INFO, agent=item.agent, task_id=item.task_id,
                   pane_id=item.pane_id, url=item.url, related_event_id=item.id)
