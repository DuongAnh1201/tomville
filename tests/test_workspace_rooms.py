"""The four-room office of the Workspace UI (#211, from #115 and #125 by IamDavidLe).

Planning, Dev Floor, Review and Library for a lead team, in the Workspace UI only; the
classic office and a pipeline's belt stay as they are. No herdr, no network.
"""
from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest

from test_office_sizes import SIZES as OFFICE_SIZES
from tomville.core.models import Agent, AgentStatusChanged, Card, CardChanged, Column, Status
from tomville.core.settings import AgentSpec, OfficeSettings
from tomville.core.shapes import LeadShape
from tomville.core.shapes.base import WALL
from tomville.core.shapes.pipeline import BELT, PipelineShape
from tomville.core.shapes.rooms import ROOM_OF_CATEGORY, RoomsShape
from tomville.core.world import World
from tomville.tui.app import TomvilleApp
from tomville.tui.switch import switched_app
from tomville.tui.workspace import WorkspaceApp

ROOM_ZONES = {"room:planning", "room:dev_floor", "room:review", "room:library"}
TITLES = ("PLANNING", "DEV FLOOR", "REVIEW", "LIBRARY")
PORTRAIT_OFFICES = [(40, 60), (48, 66), (60, 90)]
APP_SIZES = [(80, 24), (100, 30), (140, 40), (237, 64), (50, 70)]  # tests/test_workspace.py, both orientations
NAMES = ["claude", "codex1", "claude2", "codex2"]


def rooms_world(size: tuple[int, int] = (100, 30), status: Status = Status.WORKING) -> World:
    world = World(RoomsShape(), lead="claude", rng=random.Random(1), still=True)
    world.resize(*size)
    world.load([Agent(name, "claude" if name == "claude" else "codex", status, f"p-{name}") for name in NAMES], [])
    return world


def zone_of(world: World, name: str) -> str | None:
    """The room zone a pet stands in now, or "desk" at its own seat."""
    pet = world.pets[name]
    if world.office.seats.get(name) == pet.cell:
        return "desk"
    return next((zone for zone in ("planning", "review", "library", "lounge", "dev_floor")
                 if world.office.zones[zone].contains(*pet.cell)), None)


def settle(world: World) -> None:
    for _ in range(3):
        world.tick(0.5)


# --- the shape -----------------------------------------------------------------------------------

@pytest.mark.parametrize("size", OFFICE_SIZES + PORTRAIT_OFFICES)
def test_the_rooms_fit_every_office_size(size: tuple[int, int]) -> None:
    width, height = size
    world = rooms_world(size)
    office = world.office
    assert len(office.rows) == height and all(len(row) == width for row in office.rows)
    rooms = {name: rect for name, rect in office.zones.items() if name.startswith("room:")}
    if width >= 30 and height >= 16:
        assert set(rooms) == ROOM_ZONES
        for title in TITLES:
            assert title in office.text(), (size, title)
    else:
        assert not rooms  # too small for rooms: the classic name tags
    for rect in rooms.values():
        assert 0 < rect.x and rect.x + rect.w < width and 0 < rect.y and rect.y + rect.h < height, (size, rect)
    for name, (x, y) in office.seats.items():
        assert 0 < x < width - 1 and 0 < y < height - 1, (name, x, y)
    for name in NAMES[1:]:
        assert name in office.seats, (size, name)  # every worker has a place
    door = office.zones["door"]
    assert door.x == width - 1 and office.rows[door.y][door.x] != WALL
    for pet in world.pets.values():
        assert world._find_path(pet.cell, (door.x, door.y)) is not None, (size, pet.name)


@pytest.mark.parametrize("size", [(80, 24), (140, 40), (237, 64)])
def test_rooms_stay_bounded_on_wide_screens(size: tuple[int, int]) -> None:
    """From #125: usable rooms at the full-layout size, not empty halls on big screens."""
    rooms = {name: rect for name, rect in rooms_world(size).office.zones.items() if name.startswith("room:")}
    if size == (80, 24):
        assert rooms["room:planning"].w >= 30 and rooms["room:planning"].h >= 10
        assert rooms["room:review"].w >= 30 and rooms["room:review"].h >= 8
    if size == (237, 64):
        assert rooms["room:planning"].w <= 72 and rooms["room:dev_floor"].h <= 18
        assert rooms["room:review"].w <= 72 and rooms["room:library"].h <= 14


def test_tall_portrait_rooms_fill_the_office() -> None:
    office = rooms_world((48, 66)).office
    assert office.zones["room:review"].y + office.zones["room:review"].h >= 60


def test_the_lead_keeps_its_place_and_follows_a_resize() -> None:
    world = rooms_world((80, 24))
    working = world.pets["claude"].cell
    world.apply(AgentStatusChanged("claude", Status.WORKING, Status.BLOCKED))
    world.apply(AgentStatusChanged("claude", Status.BLOCKED, Status.WORKING))
    settle(world)
    assert world.pets["claude"].cell == working
    world.resize(160, 40)
    assert world.pets["claude"].cell == world.office.seats["claude"] != working


# --- routing -------------------------------------------------------------------------------------

@pytest.mark.parametrize(("category", "where"), [
    ("planning", "planning"), ("coordination", "planning"), ("development", "desk"), ("testing", "desk"),
    ("deployment", "desk"), ("review", "review"), ("research", "library"), ("documentation", "library"),
])
def test_a_working_agent_goes_to_its_categorys_room(category: str, where: str) -> None:
    world = rooms_world()
    world.set_work_categories({"codex1": category})
    settle(world)
    assert zone_of(world, "codex1") == where
    assert ROOM_OF_CATEGORY[category] == ("dev_floor" if where == "desk" else where)


@pytest.mark.parametrize(("column", "where"), [(Column.TODO, "planning"), (Column.DOING, "desk"),
                                               (Column.REVIEW, "review"), (None, "desk")])
def test_without_categories_the_cards_column_picks_the_room(column: Column | None, where: str) -> None:
    world = rooms_world()
    if column is not None:
        world.apply(CardChanged(Card("T1", "task", column, "codex1"), None))
    settle(world)
    assert zone_of(world, "codex1") == where


def test_an_unknown_category_falls_back_to_the_board_and_a_doing_card_wins() -> None:
    world = rooms_world()
    world.apply(CardChanged(Card("T1", "task", Column.REVIEW, "codex1"), None))
    world.set_work_categories({"codex1": "art"})  # a custom category with no room
    settle(world)
    assert zone_of(world, "codex1") == "review"
    world.apply(CardChanged(Card("T2", "task", Column.DOING, "codex1"), None))
    settle(world)
    assert zone_of(world, "codex1") == "desk"


def test_status_still_comes_first() -> None:
    world = rooms_world()
    world.set_work_categories({"codex1": "research", "codex2": "research"})
    world.apply(AgentStatusChanged("codex1", Status.WORKING, Status.IDLE))
    world.apply(AgentStatusChanged("codex2", Status.WORKING, Status.DONE))
    settle(world)
    assert world.office.zones["lounge"].contains(*world.pets["codex1"].cell)
    assert world._zone_of(world.pets["codex2"]) == "review"
    settle(world)
    before = world.pets["claude2"].cell
    world.apply(AgentStatusChanged("claude2", Status.WORKING, Status.BLOCKED))
    world.set_work_categories({"codex1": "research", "codex2": "research", "claude2": "research"})
    settle(world)
    assert world.pets["claude2"].cell == before  # blocked stays where it is, as in the classic office


def test_card_moves_change_the_room_as_they_happen() -> None:
    world = rooms_world()
    world.apply(CardChanged(Card("T1", "task", Column.TODO, "codex1"), None))
    settle(world)
    assert zone_of(world, "codex1") == "planning"
    world.apply(CardChanged(Card("T1", "task", Column.REVIEW, "codex1"), Column.TODO))
    settle(world)
    assert zone_of(world, "codex1") == "review"


def test_the_classic_lead_office_ignores_rooms() -> None:
    world = World(LeadShape(), lead="claude", rng=random.Random(1), still=True)
    world.resize(100, 30)
    world.load([Agent("codex1", "codex", Status.WORKING, "p1")], [Card("T1", "task", Column.REVIEW, "codex1")])
    world.set_work_categories({"codex1": "research"})
    settle(world)
    assert not any(name.startswith("room:") for name in world.office.zones)
    assert world.pets["codex1"].cell == world.office.seats["codex1"]
    assert world.office.rows == LeadShape().layout(100, 30, "claude", ["codex1"]).rows


# --- the apps ------------------------------------------------------------------------------------

@pytest.mark.parametrize("size", APP_SIZES)
def test_the_workspace_draws_four_rooms_and_the_classic_office_does_not(tmp_path: Path, size: tuple[int, int]) -> None:
    async def run(kind: type[TomvilleApp]) -> tuple[str, World]:
        app = kind(project=tmp_path, settings=OfficeSettings(demo=True, style="ascii"), live=False)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            from tomville.tui.office import OfficeView
            return app.query_one(OfficeView).render().plain, app.world

    workspace, world = asyncio.run(run(WorkspaceApp))
    assert isinstance(world.shape, RoomsShape)
    for title in TITLES:
        assert title in workspace, (size, title)
    classic, world = asyncio.run(run(TomvilleApp))
    assert type(world.shape) is LeadShape and "PLANNING" not in classic and "LIBRARY" not in classic


@pytest.mark.parametrize("size", APP_SIZES)
def test_a_pipeline_keeps_its_belt_in_the_workspace(tmp_path: Path, size: tuple[int, int]) -> None:
    stages = ("planner", "coder", "tester")

    async def run() -> None:
        app = WorkspaceApp(project=tmp_path, settings=OfficeSettings(demo=True, style="ascii", team="pipeline",
                                                                     stages=stages), live=False)
        async with app.run_test(size=size) as pilot:
            app.world.load([Agent(name, "codex", Status.WORKING, f"p-{name}") for name in stages], [])
            await pilot.pause()
            office = app.world.office
            assert isinstance(app.world.shape, PipelineShape)
            assert not any(name.startswith("room:") for name in office.zones)
            assert office.rows == PipelineShape(stages).layout(office.width, office.height, None, list(app.world._workers)).rows
            text = app.office().render().plain
            if office.width >= 60 and office.height >= 12:  # room for stations
                assert BELT in text and "PLANNING" not in text

    asyncio.run(run())


def test_switching_redraws_the_team_in_each_uis_office(tmp_path: Path) -> None:
    classic = TomvilleApp(project=tmp_path, settings=OfficeSettings(demo=True), live=False)
    workspace = switched_app(classic, "workspace")
    assert workspace.world is classic.world and isinstance(workspace.world.shape, RoomsShape)
    back = switched_app(workspace, "classic")
    assert type(back.world.shape) is LeadShape


def test_the_workspace_routes_by_the_teams_work_categories(tmp_path: Path) -> None:
    async def run() -> None:
        settings = OfficeSettings(demo=True, work_categories=True,
                                  agents={"codex2": AgentSpec("codex2", kind="codex", work_category="research")})
        app = WorkspaceApp(project=tmp_path, settings=settings, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            assert app.world.work_categories.get("codex2") == "research"
            assert app.world._zone_of(app.world.pets["codex2"]) == "library"

    asyncio.run(run())
