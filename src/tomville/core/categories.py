"""Optional category schemes and adapters; shared models and normalization stay unchanged."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from importlib.resources import files
import json
import os
import re
import tomllib
from typing import TYPE_CHECKING

from tomville.core.models import (
    Card, CardChanged, DocChanged, Event,
    MessageSent, ReportedEvent, Severity, TimelineEvent, TimelineType,
)
from tomville.core.timeline import TimelineStore

if TYPE_CHECKING:
    from tomville.core.settings import OfficeSettings

NAME = re.compile(r'[a-z][a-z0-9_-]*')
UNKNOWN = 'unknown'
RESERVED = {UNKNOWN, 'idle', 'blocked'}


@dataclass(frozen=True)
class Category:
    name: str
    label: str
    words: tuple[str, ...]
    labels: tuple[str, ...]


def validate(table: object, where: str) -> dict[str, dict[str, object]]:
    if not isinstance(table, dict):
        raise ValueError(f'{where}: categories must be a table')
    for name, spec in table.items():
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in RESERVED:
            raise ValueError(f'{where}: category {name!r} must match [a-z][a-z0-9_-]*; unknown, idle and blocked are reserved')
        if not isinstance(spec, dict):
            raise ValueError(f'{where}: categories.{name} must be a table')
        for key, value in spec.items():
            if key not in ('label', 'words', 'labels'):
                raise ValueError(f'{where}: categories.{name}.{key}: unknown key')
            if key == 'label':
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f'{where}: categories.{name}.label must be non-empty text')
            elif not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
                raise ValueError(f'{where}: categories.{name}.{key} must be an array of non-empty strings')
    return table


class CategoryScheme:
    def __init__(self, categories: list[Category], source: str,
                 skipped_stages: dict[str, str] | None = None) -> None:
        self.categories = {category.name: category for category in categories}
        self.source = source
        self.skipped_stages = skipped_stages or {}

    @classmethod
    def load(cls, settings: OfficeSettings) -> CategoryScheme:
        skipped: dict[str, str] = {}
        if settings.team == 'pipeline':
            data = {}
            for name in settings.stages:
                if not isinstance(name, str) or not NAME.fullmatch(name):
                    skipped[str(name)] = 'invalid category name (expected [a-z][a-z0-9_-]*)'
                elif name in RESERVED:
                    skipped[name] = 'reserved category name'
                else:
                    data[name] = {'label': name, 'words': [name], 'labels': [name]}
            where = 'team.stages'
        else:
            path = files('tomville') / 'categories' / f'{settings.team}.toml'
            where = str(path)
            data = tomllib.loads(path.read_text(encoding='utf-8'))
        base = validate(data, where)
        overrides = validate(settings.categories, '[categories] in ville.toml/config')
        merged = {name: dict(spec) for name, spec in base.items()}
        for name, spec in overrides.items():
            merged.setdefault(name, {}).update(spec)
        categories = [Category(name, spec.get('label', name), tuple(spec.get('words', [])),
                               tuple(spec.get('labels', [name]))) for name, spec in merged.items()]
        source = settings.team + (' + ville.toml' if overrides else '')
        return cls(categories, source, skipped)

    def names(self) -> list[str]:
        return list(self.categories)

    def get(self, name: str) -> Category:
        return self.categories.get(name, Category(UNKNOWN, 'Unknown', (), ()))

    def from_label(self, value: str | None) -> str:
        if isinstance(value, str):
            value = value.strip().removeprefix('category:').casefold()
            for category in self.categories.values():
                if value in [label.casefold() for label in category.labels]:
                    return category.name
        return UNKNOWN

    def guess(self, text: str) -> str:
        for category in self.categories.values():
            if any(re.search(r'(?<!\w)' + re.escape(word) + r'(?!\w)', text, re.IGNORECASE) for word in category.words):
                return category.name
        return UNKNOWN


@dataclass(frozen=True)
class CategorizedCard:
    card: Card
    category: str


@dataclass(frozen=True)
class CategorizedEvent:
    event: TimelineEvent
    category: str
    inferred: bool


def categorized_cards(cards: list[Card], scheme: CategoryScheme,
                      task_categories: Mapping[str, str]) -> list[CategorizedCard]:
    return [CategorizedCard(card, scheme.from_label(task_categories.get(card.id))) for card in cards]


def event_text(event: Event) -> str:
    """Use content, never the agent names embedded in normalize()'s display messages."""
    if isinstance(event, ReportedEvent):
        return event.message
    if isinstance(event, CardChanged):
        return event.card.title + ' ' + event.card.column.value
    if isinstance(event, MessageSent):
        return event.message.text
    if isinstance(event, DocChanged):
        return ' '.join([event.op, event.path, event.section or ''])
    return ''


def categorize(record: TimelineEvent, source_event: Event, scheme: CategoryScheme,
               task_categories: Mapping[str, str], agent_defaults: Mapping[str, str]) -> CategorizedEvent:
    if record.task_id in task_categories:
        category = scheme.from_label(task_categories[record.task_id])
        if category != UNKNOWN:
            return CategorizedEvent(record, category, False)
    default = agent_defaults.get(record.agent)
    if default in scheme.names():
        return CategorizedEvent(record, default, False)
    return CategorizedEvent(record, scheme.guess(event_text(source_event)), True)


class CategorizedTimeline:
    def __init__(self, store: TimelineStore) -> None:
        self.store = store
        self.path = store.path

    def append(self, item: CategorizedEvent) -> None:
        data = asdict(item.event)
        data.update(time=item.event.time.isoformat(), type=item.event.type.value, severity=item.event.severity.value,
                    work_category=item.category, work_category_inferred=item.inferred)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, (json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8'))
        finally:
            os.close(descriptor)

    def read(self) -> list[CategorizedEvent]:
        if not self.path.exists():
            return []
        records = []
        fields = TimelineEvent.__dataclass_fields__
        for line in self.path.read_text(encoding='utf-8').splitlines():
            try:
                raw = json.loads(line)
                data = {key: value for key, value in raw.items() if key in fields}
                data.update(time=datetime.fromisoformat(data['time']), type=TimelineType(data['type']),
                            severity=Severity(data.get('severity', 'info')))
                category = raw.get('work_category', UNKNOWN)
                inferred = raw.get('work_category_inferred', True)
                if not isinstance(category, str) or not NAME.fullmatch(category) or not isinstance(inferred, bool):
                    category, inferred = UNKNOWN, True
                records.append(CategorizedEvent(TimelineEvent(**data), category, inferred))
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        return records
