"""Retention, generated history and concurrency; no network or live agents."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading

import pytest

from tomville.cli import main
from tomville.core import docs, timeline, watch
from tomville.core.categories import CategorizedEvent, CategorizedTimeline
from tomville.core.models import ReportedEvent, Severity, TimelineEvent, TimelineType
from tomville.core.settings import OfficeSettings, settings_from_data

NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
ROOTS = ('.', 'notes')


def record(identity: str, days: int = 0, kind: TimelineType = TimelineType.MESSAGE_SENT,
           agent: str | None = None, task: str | None = None) -> TimelineEvent:
    return replace(timeline.normalize(ReportedEvent('fixture', kind, identity, agent=agent, task_id=task),
                                     {}, now=NOW - timedelta(days=days)), id=identity)


def test_trim_preserves_attention_dependencies_and_category_fields(tmp_path: Path) -> None:
    store = timeline.TimelineStore(tmp_path, markdown=False)
    events = [record('closed-old', 10, TimelineType.BLOCKED, 'a'), record('close-old', 9, TimelineType.RESUMED, 'a'),
              record('open-old', 10, TimelineType.BLOCKED, 'b'), record('recent', 1),
              record('new-trigger', 1, TimelineType.BLOCKED, 'c'), record('late-old-resolution', 9, TimelineType.RESUMED, 'c')]
    wrapped = CategorizedTimeline(store)
    for item in events:
        wrapped.append(CategorizedEvent(item, 'code_review', False))
    before = timeline.AttentionRules()
    before.restore(store.read())
    assert store.trim(now=NOW) == 2
    assert [r.id for r in store.read()] == ['open-old', 'recent', 'new-trigger', 'late-old-resolution']
    after = timeline.AttentionRules()
    after.restore(store.read())
    assert before.ordered() == after.ordered()
    assert all(i.category == 'code_review' and not i.inferred for i in wrapped.read())
    assert not (tmp_path / 'notes').exists()


@pytest.mark.parametrize('categorized', [False, True])
def test_trim_and_both_appenders_share_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, categorized: bool) -> None:
    store = timeline.TimelineStore(tmp_path, markdown=False)
    store.append(record('old', 10))
    store.append(record('recent', 1))
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    atomic = timeline._atomic

    def paused(path: Path, data: bytes) -> None:
        if path == store.path:
            entered.set()
            assert release.wait(5)
        atomic(path, data)

    monkeypatch.setattr(timeline, '_atomic', paused)

    def append() -> None:
        started.set()
        late = record('racing')
        if categorized:
            CategorizedTimeline(timeline.TimelineStore(tmp_path, markdown=False)).append(CategorizedEvent(late, 'testing', True))
        else:
            timeline.TimelineStore(tmp_path, markdown=False).append(late)

    with ThreadPoolExecutor(max_workers=2) as workers:
        trimming = workers.submit(store.trim, now=NOW)
        assert entered.wait(5)
        writing = workers.submit(append)
        try:
            assert started.wait(5)
            with pytest.raises(TimeoutError):
                writing.result(timeout=.15)
        finally:
            release.set()
        assert trimming.result(timeout=5) == 1
        writing.result(timeout=5)
    assert [r.id for r in store.read()] == ['recent', 'racing']
    if categorized:
        assert CategorizedTimeline(store).read()[-1].category == 'testing'


def test_markdown_escaping_export_order_and_retention(tmp_path: Path) -> None:
    disabled = timeline.TimelineStore(tmp_path, markdown=False)
    first = replace(record('first'), message='**bold**\n# heading [link](x) <script> `code`',
                    severity=Severity.URGENT, task_id='#164', url='https://example.test/a(b)')
    disabled.append(first)
    enabled = timeline.TimelineStore(tmp_path)
    second = record('second')
    enabled.append(second)  # newer entry gets archived before an explicit backfill
    assert enabled.export() == 1
    assert enabled.export() == 0
    path = tmp_path / 'notes/timeline' / (first.time.astimezone().date().isoformat() + '.md')
    text = path.read_text()
    assert text.startswith('# Timeline ')
    assert text.index(timeline._marker(first)) < text.index(timeline._marker(second))
    assert '\\*\\*bold\\*\\*' in text and '\\# heading' in text and '&lt;script&gt;' in text
    assert '\\`code\\`' in text and 'a%28b%29' in text and '⚠' in text
    assert text.count('<!-- tmv-event:') == 2
    enabled.trim(now=NOW + timedelta(days=20))
    assert enabled.read() == [] and path.read_text() == text


def test_disabled_export_and_hourly_maintenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = timeline.TimelineStore(tmp_path, markdown=False)
    store.append(record('old', 10))
    assert store.export() == 0 and not (tmp_path / 'notes').exists()
    clock = [100.0]

    def monotonic() -> float:
        return clock[0]

    monkeypatch.setattr(timeline.time, 'monotonic', monotonic)
    calls: list[int] = []

    def trim(*, now: datetime | None = None) -> int:
        calls.append(1)
        return 3

    monkeypatch.setattr(store, 'trim', trim)
    assert store.maintain() == 3
    clock[0] += 3599
    assert store.maintain() == 0 and calls == [1]
    clock[0] += 1
    assert store.maintain() == 3 and calls == [1, 1]


def test_generated_docs_visible_without_versions_or_notices(tmp_path: Path) -> None:
    settings = OfficeSettings()
    assert watch.doc_changes(tmp_path, settings) == []
    store = timeline.TimelineStore(tmp_path)
    store.append(record('history'))
    [item] = docs.list_docs(tmp_path, ROOTS)
    assert item['path'].startswith('notes/timeline/')
    assert 'history' in docs.read_doc(tmp_path, ROOTS, item['path'])['text']
    assert docs.search_docs(tmp_path, ROOTS, 'history')
    assert watch.doc_changes(tmp_path, settings) == []
    assert docs.log_doc(tmp_path, ROOTS, item['path']) == []
    assert not (tmp_path / '.tomville/doc-objects').exists()
    assert not (tmp_path / docs.LOG).exists()
    store.append(record('again'))
    (tmp_path / 'notes/alias.md').symlink_to(tmp_path / item['path'])
    with pytest.raises(docs.DocError, match='generated timeline history; read-only'):
        docs.delete_doc(tmp_path, ROOTS, 'notes/alias.md')
    docs.scan_outside(tmp_path, ROOTS)
    assert watch.doc_changes(tmp_path, settings) == []
    assert not (tmp_path / '.tomville/doc-objects').exists()


@pytest.mark.parametrize('operation', ['edit', 'move', 'move-into', 'delete', 'new', 'revert', 'resolve'])
def test_generated_docs_are_read_only(tmp_path: Path, operation: str) -> None:
    store = timeline.TimelineStore(tmp_path)
    store.append(record('history'))
    path = next((tmp_path / 'notes/timeline').glob('*.md')).relative_to(tmp_path).as_posix()
    with pytest.raises(docs.DocError, match='generated timeline history; read-only'):
        if operation == 'edit':
            docs.edit_doc(tmp_path, ROOTS, path, 'bad', 'new text')
        elif operation == 'move':
            docs.move_doc(tmp_path, ROOTS, path, 'notes/other.md')
        elif operation == 'move-into':
            docs.new_doc(tmp_path, ROOTS, 'notes/other.md', 'Other')
            docs.move_doc(tmp_path, ROOTS, 'notes/other.md', 'notes/timeline/new.md')
        elif operation == 'delete':
            docs.delete_doc(tmp_path, ROOTS, path)
        elif operation == 'new':
            docs.new_doc(tmp_path, ROOTS, 'notes/timeline/new.md', 'Other')
        elif operation == 'revert':
            docs.revert_doc(tmp_path, ROOTS, path, 'bad')
        else:
            docs.resolve_doc_conflicts(tmp_path, ROOTS, path)


def test_cli_export_twice_and_markdown_false(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'config.toml'))
    store = timeline.TimelineStore(tmp_path, markdown=False)
    store.append(record('backfill'))
    assert main(['timeline', 'export', '--json', '-C', str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)['exported'] == 1
    assert main(['timeline', 'export', '--json', '-C', str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)['exported'] == 0
    before = {path: path.read_bytes() for path in (tmp_path / 'notes/timeline').glob('*.md')}
    (tmp_path / '.tomville/ville.toml').write_text('[timeline]\nmarkdown = false\n')
    store.append(record('not-exported'))
    assert main(['timeline', 'export', '--json', '-C', str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)['exported'] == 0
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.parametrize('value', [{'keep_days': True}, {'keep_days': 0}, {'keep_days': 366},
                                    {'keep_days': 1.5}, {'markdown': 'yes'}, {'extra': 1}])
def test_invalid_timeline_settings(value: dict[str, object]) -> None:
    with pytest.raises(ValueError, match='timeline'):
        settings_from_data({'timeline': value})
