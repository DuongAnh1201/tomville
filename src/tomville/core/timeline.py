"""Normalized, append-only event history and human-intervention rules."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import quote, urlsplit
import uuid

from tomville.core.messages import repo_root
from tomville.core.locks import file_lock
from tomville.core.models import (
    AgentAppeared, AgentLeft, AgentStatusChanged, AttentionItem, BoardOffline,
    BoardOnline, CardChanged, CardRemoved, Column, DocChanged, Event,
    MessageSent, ReportedEvent, Severity, Status, TimelineEvent, TimelineType,
)

LOG = Path('.tomville') / 'events.jsonl'
MAX_MESSAGE = 500


def _record(source: str, kind: TimelineType, message: str, *, now=None,
            severity=Severity.INFO, agent=None, task_id=None, pane_id=None,
            url=None, related_event_id=None) -> TimelineEvent:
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
    )


def normalize(event: Event, agents: dict[str, object], board_source='github', *, now=None) -> TimelineEvent:
    """Convert a domain event into the stable record stored and evaluated."""
    if isinstance(event, ReportedEvent):
        return _record(event.source, event.type, event.message, now=now,
                       severity=event.severity, agent=event.agent,
                       task_id=event.task_id, pane_id=event.pane_id,
                       url=event.url, related_event_id=event.related_event_id)
    if isinstance(event, AgentAppeared):
        agent = event.agent
        return _record('herdr', TimelineType.AGENT_APPEARED,
                       f'{agent.name} appeared ({agent.status})', now=now,
                       agent=agent.name, pane_id=agent.pane_id)
    if isinstance(event, AgentStatusChanged):
        agent = agents.get(event.name)
        if event.new is Status.BLOCKED:
            kind, severity, message = TimelineType.BLOCKED, Severity.URGENT, f'{event.name} is blocked'
        elif event.old is Status.BLOCKED:
            kind, severity, message = TimelineType.RESUMED, Severity.INFO, f'{event.name} resumed'
        else:
            kind, severity, message = TimelineType.STATUS_CHANGED, Severity.INFO, f'{event.name} became {event.new}'
        return _record('herdr', kind, message, now=now, severity=severity,
                       agent=event.name, pane_id=getattr(agent, 'pane_id', None))
    if isinstance(event, AgentLeft):
        return _record('herdr', TimelineType.AGENT_GONE, f'{event.name} left or exited',
                       now=now, severity=Severity.CRITICAL, agent=event.name,
                       pane_id=event.pane_id)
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
        return _record(board_source, kind, message, now=now, severity=severity,
                       agent=card.agent, task_id=card.id,
                       pane_id=getattr(agent, 'pane_id', None), url=card.url)
    if isinstance(event, CardRemoved):
        return _record(board_source, TimelineType.RESOLVED, f'{event.id} closed or removed',
                       now=now, task_id=event.id)
    if isinstance(event, MessageSent):
        message = event.message
        content = re.sub(r'<[^>]+>', '', message.text).strip().replace('\n', ' ') if message.via.startswith('telegram') else message.text
        return _record('telegram' if message.via.startswith('telegram') else 'agent',
                       TimelineType.MESSAGE_SENT,
                       f'{"📱 " if message.via.startswith("telegram") else ""}{message.sender or "?"} → {message.to}: {content}',
                       now=now, agent=message.sender)
    if isinstance(event, DocChanged):
        detail = f'{event.who} {event.op} {event.path}'
        if event.section:
            detail += f' › {event.section}'
        return _record('agent' if event.who != 'tom' else 'tomville',
                       TimelineType.DOC_CHANGED, detail, now=now, agent=event.who)
    if isinstance(event, BoardOffline):
        return _record(board_source, TimelineType.BOARD_OFFLINE,
                       f'Board offline since {event.since.isoformat()}', now=now,
                       severity=Severity.WARNING)
    if isinstance(event, BoardOnline):
        return _record(board_source, TimelineType.BOARD_ONLINE, 'Board online', now=now)
    raise TypeError(f'unsupported timeline event: {type(event).__name__}')


def decode_record(data: dict[str, object]) -> TimelineEvent:
    values = {key: value for key, value in data.items() if key in TimelineEvent.__dataclass_fields__}
    values.update(time=datetime.fromisoformat(data['time']), type=TimelineType(data['type']),
                  severity=Severity(data.get('severity', 'info')))
    return TimelineEvent(**values)


def _atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _escaped(text: str) -> str:
    text = html.escape(' '.join(text.split()), quote=False)
    return re.sub(r'([\\`*_{}\[\]()#+.!|>~-])', r'\\\1', text)


def _marker(record: TimelineEvent) -> str:
    return '<!-- tmv-event:' + hashlib.sha256(str(record.id).encode()).hexdigest() + ' -->'


def _markdown_line(record: TimelineEvent) -> str:
    stamp = record.time.astimezone().strftime('%H:%M')
    warning = '⚠ ' if record.severity in (Severity.WARNING, Severity.URGENT, Severity.CRITICAL) else ''
    text = f'- **{stamp}** · {_escaped(record.agent or record.source)} · {warning}{_escaped(record.type.value)}: {_escaped(record.message)}'
    if record.task_id:
        label = _escaped(record.task_id)
        try:
            safe_url = record.url and urlsplit(record.url).scheme in ('http', 'https')
        except ValueError:
            safe_url = False
        if safe_url:
            text += f' · [{label}](' + quote(record.url, safe=':/?&=%#@+') + ')'
        else:
            text += ' · ' + label
    return text + ' ' + _marker(record)


class TimelineStore:
    """One lock/persistence boundary for plain and categorized records, trim and export."""

    def __init__(self, project: Path, *, keep_days: int = 7, markdown: bool = True) -> None:
        self.root = repo_root(Path(project))
        self.path = self.root / LOG
        self.lock_path = self.path.with_suffix('.lock')
        self.keep_days = keep_days
        self.markdown = markdown
        self._last_trim: float | None = None

    def read(self) -> list[TimelineEvent]:
        if not self.path.exists():
            return []
        records = []
        with self.path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    records.append(decode_record(json.loads(line)))
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
        return records

    def append(self, record: TimelineEvent) -> None:
        data = asdict(record)
        data.update(time=record.time.isoformat(), type=record.type.value, severity=record.severity.value)
        self.append_data(data)

    def append_data(self, data: dict[str, object]) -> None:
        line = (json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        with file_lock(self.lock_path, timeout=10):
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(descriptor, 'ab') as stream:
                stream.write(line)
            if self.markdown:
                self._export_records([decode_record(data)])

    def _export_records(self, records: list[TimelineEvent]) -> int:
        days: dict[str, list[TimelineEvent]] = {}
        for record in records:
            days.setdefault(record.time.astimezone().date().isoformat(), []).append(record)
        added = 0
        for day, events in days.items():
            path = self.root / 'notes/timeline' / f'{day}.md'
            if not path.resolve().is_relative_to(self.root.resolve()):
                raise ValueError('timeline Markdown path is outside the project')
            text = path.read_text(encoding='utf-8') if path.exists() else f'# Timeline {day}\n\n'
            lines = text.splitlines()
            known = {match.group(): index for index, line in enumerate(lines)
                     if (match := re.search(r'<!-- tmv-event:[a-f0-9]{64} -->', line))}
            # Insert missing history before its next known event, preserving archived
            # records no longer in events.jsonl and the JSON log's append order.
            anchor = len(lines)
            changed = False
            for record in reversed(events):
                marker = _marker(record)
                if marker in known:
                    anchor = next(i for i, line in enumerate(lines) if marker in line)
                else:
                    lines.insert(anchor, _markdown_line(record))
                    known[marker] = anchor
                    changed = True
                    added += 1
            if changed:
                _atomic(path, ('\n'.join(lines) + '\n').encode('utf-8'))
        return added

    def export(self) -> int:
        if not self.markdown:
            return 0
        with file_lock(self.lock_path, timeout=10):
            return self._export_records(self.read())

    def maintain(self) -> int:
        now = time.monotonic()
        if self._last_trim is not None and now - self._last_trim < 3600:
            return 0
        removed = self.trim()
        self._last_trim = now
        return removed

    def trim(self, *, now: datetime | None = None) -> int:
        cutoff = (now or datetime.now(timezone.utc)).astimezone(timezone.utc) - timedelta(days=self.keep_days)
        with file_lock(self.lock_path, timeout=10):
            if not self.path.exists():
                return 0
            lines = self.path.read_bytes().splitlines(keepends=True)
            parsed: dict[int, TimelineEvent] = {}
            rules = AttentionRules()
            closed: dict[str, int] = {}
            for index, line in enumerate(lines):
                try:
                    record = decode_record(json.loads(line))
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
                parsed[index] = record
                for item in rules.apply(record):
                    closed[item.id] = index
            if self.markdown:
                self._export_records(list(parsed.values()))
            keep = {i for i, record in parsed.items() if record.time.astimezone(timezone.utc) >= cutoff
                    or record.id in rules.items}
            # An old resolver can close a newer retained trigger (timestamps may
            # arrive out of order). Retain that resolver to prevent ghost attention.
            keep.update(closed[parsed[i].id] for i in list(keep) if parsed[i].id in closed)
            keep.update(set(range(len(lines))) - parsed.keys())  # preserve opaque future/malformed lines
            result = b''.join(line for i, line in enumerate(lines) if i in keep)
            removed = len(lines) - len(keep)
            if removed:
                _atomic(self.path, result)
            return removed


class AttentionRules:
    """Derive unresolved human work from normalized timeline events."""

    REQUIRES_HUMAN = {
        TimelineType.BLOCKED,
        TimelineType.APPROVAL_NEEDED,
        TimelineType.LOGIN_NEEDED,
        TimelineType.MERGE_CONFLICT,
        TimelineType.AGENT_GONE,
    }
    PRIORITY = {
        Severity.INFO: 0,
        Severity.NORMAL: 1,
        Severity.WARNING: 2,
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
                returned = record.type is TimelineType.AGENT_APPEARED and 'left or exited' in item.reason
                resumed = record.type is TimelineType.RESUMED and same_agent
                if exact or same_task or resumed or returned:
                    resolved.append(self.items.pop(key))
        actionable = (record.type in self.REQUIRES_HUMAN or
                      (record.type is TimelineType.TASK_MOVED and record.severity is Severity.URGENT))
        if actionable:
            self.items[record.id] = AttentionItem(
                id=record.id,
                agent=record.agent,
                task_id=record.task_id,
                reason=record.message,
                created_at=record.time,
                pane_id=record.pane_id,
                url=record.url,
                severity=record.severity,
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
