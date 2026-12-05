"""Lead-shape geometry and stable lead rendering."""

import random

import pytest

from tomville.core.models import Agent, AgentStatusChanged, Card, Column, Status
from tomville.core.shapes import LeadShape
from tomville.core.world import World
from tomville.core.sprites import Sprites
from tomville.tui.office import OfficeView


def world(size: tuple[int, int] = (80, 24)) -> World:
    value = World(LeadShape(), lead="claude", rng=random.Random(1), still=True)
    value.resize(*size)
    value.load([
        Agent("claude", "claude", Status.WORKING, "pane-claude"),
        Agent("codex1", "codex", Status.WORKING, "pane-codex1"),
    ], [])
    return value


def test_lead_status_changes_keep_the_rendered_coordinate_and_layout() -> None:
    value = world()
    office = value.office
    working = value.appearance(value.pets["claude"])

    value.apply(AgentStatusChanged("claude", Status.WORKING, Status.BLOCKED))
    blocked = value.appearance(value.pets["claude"])
    value.apply(AgentStatusChanged("claude", Status.BLOCKED, Status.WORKING))
    resumed = value.appearance(value.pets["claude"])

    assert office is value.office
    assert (blocked.x, blocked.y) == (working.x, working.y)
    assert (resumed.x, resumed.y) == (working.x, working.y)


def test_resize_recalculates_the_lead_seat() -> None:
    value = world((80, 24))
    before = value.office.seats["claude"]

    value.resize(160, 28)

    after = value.office.seats["claude"]
    assert value.pets["claude"].cell == after
    assert before != after


@pytest.mark.parametrize("size", [(80, 24), (140, 40), (237, 64)])
def test_lead_rooms_stay_in_canvas_and_respect_wide_bounds(size: tuple[int, int]) -> None:
    value = world(size)
    office = value.office
    width, height = size
    rooms = {name: rect for name, rect in office.zones.items() if name.startswith("room:")}

    assert set(rooms) == {"room:planning", "room:dev_floor", "room:review", "room:library"}
    for rect in rooms.values():
        assert 0 < rect.x and 0 < rect.y
        assert rect.x + rect.w < width
        assert rect.y + rect.h < height
    if size == (80, 24):
        assert rooms["room:planning"].w >= 30 and rooms["room:planning"].h >= 10
        assert rooms["room:review"].w >= 30 and rooms["room:review"].h >= 8
    if size == (237, 64):
        assert rooms["room:planning"].w <= 72 and rooms["room:dev_floor"].h <= 18
        assert rooms["room:review"].w <= 72 and rooms["room:library"].h <= 14


def test_wide_office_keeps_details_in_sidebar_instead_of_duplicate_panels(monkeypatch: pytest.MonkeyPatch) -> None:
    value = World(LeadShape(), lead="claude", rng=random.Random(1), still=True)
    value.resize(237, 64)
    value.load([
        Agent("claude", "claude", Status.WORKING, "pane-claude"),
        Agent("codex1", "codex", Status.BLOCKED, "pane-codex1"),
    ], [Card("T1", "Write docs", Column.DOING, "codex1")])

    class Size:
        width, height = 237, 64

    monkeypatch.setattr(OfficeView, "size", property(lambda _self: Size))
    rendered = OfficeView(value, Sprites("ascii")).render().plain

    assert "TEAM SUMMARY" not in rendered and "TASK SUMMARY" not in rendered
    assert "Agents 2" not in rendered and "Blocked 1" not in rendered
