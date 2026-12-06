"""Fixes from #125 that every office UI gets (#202): herdr's status order, redraws, resize.

No herdr, no network: herdr data comes from tests/fixtures.
"""
from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path

import pytest

from tomville.core.events import EventReader, parse_agents
from tomville.core.models import Agent, AgentStatusChanged, Status
from tomville.core.settings import OfficeSettings, ReaderSettings
from tomville.core.shapes import LeadShape
from tomville.core.sprites import Sprites
from tomville.core.world import World
from tomville.tui.app import TomvilleApp
from tomville.tui.office import OfficeView

FIXTURES = Path(__file__).parent / 'fixtures'


def coder(status: Status, seq: int | None) -> Agent:
    return Agent('coder', 'codex', status, 'p1', state_change_seq=seq)


# --- herdr's state_change_seq --------------------------------------------------------------------

def test_agents_read_herdrs_sequence_without_changing_equality() -> None:
    [agent] = parse_agents(json.loads((FIXTURES / 'herdr_agent_list.json').read_text()))
    assert agent.state_change_seq == 34
    assert Agent.from_herdr({'pane_id': 'p', 'state_change_seq': 'x'}).state_change_seq is None
    assert Agent.from_herdr({'pane_id': 'p', 'state_change_seq': True}).state_change_seq is None
    assert coder(Status.IDLE, 1) == coder(Status.IDLE, 2)  # not part of equality
    assert AgentStatusChanged('a', Status.IDLE, Status.WORKING, 5) == AgentStatusChanged('a', Status.IDLE, Status.WORKING)


def reader(tmp_path: Path, first: Agent) -> EventReader:
    events = EventReader(tmp_path, ReaderSettings(source='tasks-md'))
    events.update_agents([first])
    return events


def test_a_stale_event_after_a_newer_snapshot_is_dropped(tmp_path: Path) -> None:
    # The stuck-blocked case: herdr said blocked (11) then working (12); the snapshot shows 12,
    # and the buffered "blocked" event (11) arrives afterwards.
    events = reader(tmp_path, coder(Status.WORKING, 12))
    assert events.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 11}) is None
    assert events.agents['p1'].status is Status.WORKING
    change = events.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 13})
    assert change == AgentStatusChanged('coder', Status.WORKING, Status.BLOCKED) and change.state_change_seq == 13


def test_a_newer_snapshot_clears_a_blocked_status_and_a_stale_one_does_not(tmp_path: Path) -> None:
    events = reader(tmp_path, coder(Status.WORKING, 10))
    events.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 11})
    assert events.update_agents([coder(Status.WORKING, 10)]) == []  # taken before the event
    assert events.agents['p1'].status is Status.BLOCKED and events.agents['p1'].state_change_seq == 11
    [change] = events.update_agents([coder(Status.WORKING, 12)])
    assert change == AgentStatusChanged('coder', Status.BLOCKED, Status.WORKING) and change.state_change_seq == 12
    assert events.agents['p1'].status is Status.WORKING


def test_without_herdrs_numbers_everything_works_as_before(tmp_path: Path) -> None:
    events = reader(tmp_path, coder(Status.WORKING, None))
    assert events.status_event({'pane_id': 'p1', 'agent_status': 'blocked'}) is not None
    assert events.update_agents([coder(Status.WORKING, None)])[0].new is Status.WORKING
    events.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 20})
    events.status_event({'pane_id': 'p1', 'agent_status': 'idle'})  # no number: order unknown again
    assert events.update_agents([coder(Status.WORKING, 3)])[0].new is Status.WORKING
    assert events.status_event({'pane_id': 'other', 'agent_status': 'idle'}) is None


def test_the_office_pet_is_not_left_blocked(tmp_path: Path) -> None:
    async def run() -> tuple[Status, Status]:
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(source='tasks-md'), live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            for event in app.reader.update_agents([coder(Status.WORKING, 12)]):
                app.handle_event(event)
            stale = app.reader.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 11})
            if stale:
                app.handle_event(stale)
            await pilot.pause()
            after_stale = app.world.pets['coder'].status
            newer = app.reader.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 13})
            assert newer
            app.handle_event(newer)
            for event in app.reader.update_agents([coder(Status.WORKING, 14)]):
                app.handle_event(event)
            await pilot.pause()
            return after_stale, app.world.pets['coder'].status

    assert asyncio.run(run()) == (Status.WORKING, Status.WORKING)


# --- redraws -------------------------------------------------------------------------------------

class Size:
    width, height = 100, 30


@pytest.fixture
def view(monkeypatch: pytest.MonkeyPatch) -> OfficeView:
    monkeypatch.setattr(OfficeView, 'size', property(lambda self: Size))
    world = World(LeadShape(), lead='claude', rng=random.Random(1), still=True)
    world.resize(Size.width, Size.height)
    world.load([Agent(n, 'claude', Status.IDLE, f'p-{n}') for n in ('claude', 'codex1')], [])
    office = OfficeView(world, Sprites('ascii'))
    office.render()
    return office


def test_a_still_office_is_not_redrawn(view: OfficeView) -> None:
    view._last_refresh_at = 0
    assert not view.needs_refresh(10)
    view.world.tick(.5)  # time passes, nothing on screen changes
    assert not view.needs_refresh(10)


def test_any_change_on_screen_is_redrawn(view: OfficeView) -> None:
    view.world.apply(AgentStatusChanged('codex1', Status.IDLE, Status.BLOCKED))
    view._last_refresh_at = 0
    assert view.needs_refresh(10)
    first = view.render().plain
    # A blocked pet blinks: later frames differ although no event arrives.
    blinked = False
    for _ in range(8):
        view.world.tick(.1)
        view._last_refresh_at = 0
        if view.needs_refresh(10):
            blinked = view.render().plain != first or blinked
    assert blinked


def test_a_rendered_frame_matches_one_drawn_from_scratch(view: OfficeView) -> None:
    view.world.apply(AgentStatusChanged('codex1', Status.IDLE, Status.WORKING))
    view._last_refresh_at = 0
    assert view.needs_refresh(10)  # works out the overlays ahead of the render
    ahead = view.render()
    view._next = None
    assert view.render().plain == ahead.plain


def test_redraws_are_capped_by_size_and_render_cost(tmp_path: Path, view: OfficeView) -> None:
    app = TomvilleApp(project=tmp_path, live=False, fps=30)
    assert (app._effective_fps(140, 40), app._effective_fps(200, 50), app._effective_fps(400, 50)) == (30, 30, 20)
    assert TomvilleApp(project=tmp_path, live=False)._effective_fps(400, 50) == 10  # default 10 stays
    assert app.fps == 30
    view._render_seconds_ema = .1
    assert view.render_fps(30) == 6 and view.render_fps(5) == 5
    view._render_seconds_ema = 1.0
    assert view.render_fps(30) == 5  # never below 5


# --- resize --------------------------------------------------------------------------------------

def test_the_office_follows_every_resize(tmp_path: Path) -> None:
    # From #125: closing a pane split must give the office its full size back at once.
    async def run() -> None:
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(), live=False)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            office = app.query_one(OfficeView)
            for size in ((50, 70), (40, 16), (148, 44), (80, 24)):
                await pilot.resize_terminal(*size)
                await pilot.pause()
                assert office.world.size == (office.size.width, office.size.height), size

    asyncio.run(run())
