import asyncio
from datetime import datetime, timedelta, timezone

from tomville.core.models import (
    Agent, AgentAppeared, AgentStatusChanged, ReportedEvent, Severity, Status,
    TimelineType,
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


def test_resumed_event_removes_attention_and_saves_resolution(tmp_path):
    agent = Agent("codex1", "codex", Status.BLOCKED, "w4:p1")
    rules = AttentionRules()
    store = TimelineStore(tmp_path)
    blocked = normalize(AgentStatusChanged("codex1", Status.WORKING, Status.BLOCKED), {agent.name: agent})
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
        ReportedEvent("agent", TimelineType.BLOCKED, "urgent", Severity.URGENT, agent="a"),
        ReportedEvent("github", TimelineType.MERGE_CONFLICT, "first critical", Severity.CRITICAL, task_id="#1"),
        ReportedEvent("herdr", TimelineType.AGENT_GONE, "second critical", Severity.CRITICAL, agent="b"),
    ]
    for index, event in enumerate(events):
        rules.apply(normalize(event, {}, now=start + timedelta(minutes=index)))

    assert [item.reason for item in rules.ordered()] == [
        "first critical", "second critical", "urgent",
    ]


def test_attention_panel_tracks_blocked_and_resumed_events(tmp_path):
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
            assert len(panel.items) == 1
            assert panel.items[0].pane_id == agent.pane_id
            app.handle_event(AgentStatusChanged(agent.name, Status.BLOCKED, Status.IDLE))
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
