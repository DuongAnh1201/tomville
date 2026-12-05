import asyncio
from datetime import datetime, timedelta, timezone

from tomville.core.models import (
    Agent, AgentAppeared, AgentStatusChanged, ReportedEvent, Severity, Status,
    TimelineType, WorkCategory,
)
from tomville.core.timeline import (
    AttentionRules, TimelineStore, normalize, resolution_record,
)


def test_blocked_event_round_trips_in_the_append_only_store(tmp_path):
    agent = Agent("codex1", "codex", Status.BLOCKED, "w4:p1")
    event = AgentStatusChanged("codex1", Status.WORKING, Status.BLOCKED)
    record = normalize(event, {agent.name: agent})
    store = TimelineStore(tmp_path)

    store.append(record)

    [saved] = store.read()
    assert saved == record
    assert saved.type is TimelineType.BLOCKED
    assert saved.severity is Severity.URGENT
    assert saved.pane_id == "w4:p1"
    assert saved.work_category is WorkCategory.BLOCKED
    assert saved.work_category_inferred


def test_timeline_reads_legacy_records_without_category_fields(tmp_path):
    path = tmp_path / '.tomville' / 'events.jsonl'
    path.parent.mkdir()
    path.write_text(
        '{"id":"legacy","time":"2026-12-01T00:00:00+00:00",'
        '"source":"herdr","type":"status_changed","message":"coder became working",'
        '"severity":"info","agent":"coder","task_id":null,"pane_id":null,'
        '"url":null,"related_event_id":null}\n'
    )
    [record] = TimelineStore(tmp_path).read()
    assert record.work_category is WorkCategory.UNKNOWN
    assert record.work_category_inferred


def test_timeline_category_is_explicit_or_inferred_and_persisted(tmp_path):
    explicit = ReportedEvent(
        "agent", TimelineType.MESSAGE_SENT, "coder assigned review", agent="coder",
        work_category=WorkCategory.TESTING,
    )
    [configured_agent] = [Agent("planner", "codex", Status.WORKING, "p1")]
    configured = normalize(
        AgentAppeared(configured_agent), {},
        agent_categories={"planner": WorkCategory.PLANNING},
    )
    explicit_record = normalize(explicit, {})
    message_record = normalize(
        ReportedEvent("telegram", TimelineType.MESSAGE_SENT, "tom → lead: assign issue"), {},
    )
    store = TimelineStore(tmp_path)
    for record in (explicit_record, configured, message_record):
        store.append(record)

    records = store.read()
    assert (records[0].work_category, records[0].work_category_inferred) == (WorkCategory.TESTING, False)
    assert (records[1].work_category, records[1].work_category_inferred) == (WorkCategory.PLANNING, False)
    assert (records[2].work_category, records[2].work_category_inferred) == (WorkCategory.COORDINATION, True)


def test_resumed_event_removes_attention_and_saves_resolution(tmp_path):
    agent = Agent("codex1", "codex", Status.BLOCKED, "w4:p1")
    rules = AttentionRules()
    store = TimelineStore(tmp_path)
    blocked = normalize(ReportedEvent(
        "hook", TimelineType.BLOCKED, "codex1 is blocked on a required decision",
        Severity.ACTION, agent="codex1", pane_id=agent.pane_id,
        needs_user_action=True, title="codex1 needs a decision", action="Open agent",
    ), {agent.name: agent})
    resumed = normalize(AgentStatusChanged("codex1", Status.BLOCKED, Status.IDLE), {agent.name: agent})
    store.append(blocked)
    assert rules.apply(blocked) == []
    [item] = rules.ordered()

    resolved = rules.apply(resumed)
    store.append(resumed)
    assert resolved == [item]
    saved = resolution_record(item, resumed)
    store.append(saved)

    restored = AttentionRules()
    restored.restore(store.read())
    assert restored.ordered() == []
    assert store.read()[-1].type is TimelineType.RESOLVED
    assert store.read()[-1].related_event_id == item.id


def test_attention_sorts_by_severity_then_oldest_first():
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rules = AttentionRules()
    events = [
        ReportedEvent("agent", TimelineType.BLOCKED, "generic blocked", Severity.URGENT, agent="a"),
        ReportedEvent("github", TimelineType.TASK_MOVED, "ordinary review", Severity.URGENT, task_id="#3"),
        ReportedEvent("github", TimelineType.MERGE_CONFLICT, "first critical", Severity.CRITICAL, task_id="#1"),
        ReportedEvent("herdr", TimelineType.AGENT_GONE, "second critical", Severity.CRITICAL, agent="b"),
    ]
    for index, event in enumerate(events):
        rules.apply(normalize(event, {}, now=start + timedelta(minutes=index)))

    assert [item.reason for item in rules.ordered()] == [
        "first critical", "second critical",
    ]


def test_explicit_user_action_preserves_display_and_source_contract():
    event = ReportedEvent(
        "hook", TimelineType.STATUS_CHANGED, "GitHub token is invalid",
        agent="codex1", task_id="T1", pane_id="w1:p1",
        needs_user_action=True, title="codex1 needs credentials", action="Open agent",
        source_event_sequence=11,
    )
    rules = AttentionRules()

    rules.apply(normalize(event, {}))
    item = rules.ordered()[0]

    assert item.title == "codex1 needs credentials"
    assert item.reason == "GitHub token is invalid"
    assert item.action == "Open agent"
    assert item.source_event_sequence == 11
    assert item.severity is Severity.ACTION


def test_attention_panel_ignores_generic_blocked_and_shows_actionable_events(tmp_path):
    from tomville.tui.app import AttentionPanel, TomvilleApp

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            agent = Agent("codex1", "codex", Status.WORKING, "w4:p1")
            app.reader.agents[agent.name] = agent
            app.handle_event(AgentAppeared(agent))
            app.handle_event(AgentStatusChanged(agent.name, Status.WORKING, Status.BLOCKED))
            panel = app.query_one(AttentionPanel)
            assert panel.items == []
            app.handle_event(ReportedEvent(
                "hook", TimelineType.STATUS_CHANGED, "Approval required for T1",
                Severity.INFO, agent=agent.name, task_id="T1", pane_id=agent.pane_id,
                needs_user_action=True, title="codex1 needs approval", action="Open agent",
            ))
            assert len(panel.items) == 1
            assert panel.items[0].pane_id == agent.pane_id
            assert panel.items[0].source_event_sequence is not None
            panel_text = panel.query_one("#panel-content").render().plain
            assert "codex1 needs approval" in panel_text
            assert "T1 · Approval required for T1" in panel_text
            assert "Enter: Open agent" in panel_text
            app.handle_event(AgentStatusChanged(agent.name, Status.BLOCKED, Status.IDLE))
            assert len(panel.items) == 1  # Generic recovery must not clear a different actionable request.
            action = panel.items[0]
            app.handle_event(ReportedEvent(
                "hook", TimelineType.RESOLVED, "Approval supplied", agent=agent.name,
                related_event_id=action.id,
            ))
            assert panel.items == []
            records = TimelineStore(tmp_path).read()
            assert records[-1].type is TimelineType.RESOLVED

    asyncio.run(run())


def test_enter_opens_the_selected_attention_pane(tmp_path, monkeypatch):
    from tomville.core import commands
    from tomville.core.models import AttentionItem
    from tomville.tui.app import AttentionPanel, TomvilleApp

    calls = []
    monkeypatch.setattr(commands, "run_command", lambda args, project: calls.append((args, project)))

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            app.query_one(AttentionPanel).set_items([
                AttentionItem(
                    id="blocked-1", agent="codex1", task_id=None,
                    reason="codex1 is blocked", created_at=datetime.now(timezone.utc),
                    pane_id="w4:p1", url=None, severity=Severity.URGENT,
                ),
            ])
            await pilot.press("enter")
            assert calls == [(["herdr", "agent", "focus", "w4:p1"], tmp_path.resolve())]

    asyncio.run(run())
