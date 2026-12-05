"""The bounded cards on the office wall board."""

import random

from tomville.core.models import Agent, Card, CardChanged, Column, Status
from tomville.core.shapes import LeadShape
from tomville.core.sprites import Sprites
from tomville.core.world import BoardCell, World
from tomville.tui.office import OfficeView

NAMES = ["claude", "codex1", "claude2"]


def make(cards: list[Card], size: tuple[int, int] = (80, 24)) -> World:
    world = World(LeadShape(), lead="claude", rng=random.Random(1), still=True)
    world.resize(*size)
    world.load([Agent(name, "claude", Status.IDLE, f"p-{name}") for name in NAMES], cards)
    world.set_agent_presentation({"codex1": "#123ABC", "claude2": "#C0FFEE"}, {})
    return world


def render(world: World, monkeypatch) -> tuple[OfficeView, list[str]]:
    monkeypatch.setattr(
        OfficeView,
        "size",
        property(lambda self: type("S", (), {"width": world.office.width, "height": world.office.height})()),
    )
    view = OfficeView(world, Sprites("ascii"))
    return view, view.render().plain.split("\n")


def card(number: int, column: Column, agent: str | None = None, title: str | None = None) -> Card:
    return Card(f"#{number}", title or f"task {number}", column, agent)


def cells(world: World, column: Column, kind: str = "card") -> list[BoardCell]:
    return [cell for cell in world.board_cells() if cell.column is column and cell.kind == kind]


def test_normal_board_shows_two_cards_and_overflow_per_column(monkeypatch) -> None:
    world = make([
        card(3, Column.TODO, "codex1", "Docs"),
        card(4, Column.TODO, "claude2", "Update README"),
        card(5, Column.TODO, "codex1"),
        card(6, Column.TODO, "codex1"),
        card(1, Column.DOING, "claude2"),
        card(2, Column.REVIEW),
        card(7, Column.DONE),
    ])

    assert [cell.task_id for cell in cells(world, Column.TODO)] == ["#3", "#4"]
    assert [cell.title for cell in cells(world, Column.TODO, "overflow")] == ["+2 more"]
    assert [cell.task_id for cell in cells(world, Column.DOING)] == ["#1"]
    assert [cell.task_id for cell in cells(world, Column.REVIEW)] == ["#2"]
    assert not cells(world, Column.DONE)

    view, rows = render(world, monkeypatch)
    board = world.office.zones["board"]
    assert "#3" in rows[board.y + 2] and "#4" in rows[board.y + 3]
    assert "+2 more" in rows[board.y + 4]
    styles = {text: style for row in view._overlays().values() for _, text, style in row}
    assert styles["#3"] == "bold #123ABC"
    assert styles["#4"] == "bold #C0FFEE"
    assert styles["Docs"] == "bold #123ABC"
    assert styles["#2"] == "dim"
    assert styles["task 2"] == "dim"


def test_board_layout_keeps_every_cell_inside_its_fixed_column() -> None:
    world = make([
        card(number, column, "codex1", "a deliberately long title for clipping")
        for number, column in zip(range(10, 30), [Column.TODO, Column.DOING, Column.REVIEW] * 7)
    ])
    layout = world.board_layout()
    board = world.office.zones["board"]

    for cell in layout.cells:
        column = next(column for column in layout.columns if column.column is cell.column)
        assert cell.rect.x == column.rect.x
        assert cell.rect.w == column.rect.w
        assert board.x < cell.rect.x
        assert cell.rect.x + cell.rect.w <= board.x + board.w - 1
        assert board.y < cell.rect.y < board.y + board.h - 1
    assert all(
        left.rect.x + left.rect.w <= right.rect.x or right.rect.x + right.rect.w <= left.rect.x
        for index, left in enumerate(layout.columns)
        for right in layout.columns[index + 1:]
    )


def test_card_move_changes_the_shared_wall_layout_column() -> None:
    world = make([card(5, Column.TODO, "codex1")])
    todo = cells(world, Column.TODO)[0]
    world.apply(CardChanged(card(5, Column.DOING, "codex1"), Column.TODO))
    doing = cells(world, Column.DOING)[0]
    assert doing.rect.x > todo.rect.x


def test_click_targets_are_the_rendered_card_or_overflow() -> None:
    world = make([card(number, Column.TODO, "codex1") for number in range(1, 5)])
    view = OfficeView(world, Sprites("ascii"))
    visible = cells(world, Column.TODO)[1]
    overflow = cells(world, Column.TODO, "overflow")[0]

    assert view._board_cell_at(visible.rect.x, visible.rect.y) == visible
    assert view._board_cell_at(overflow.rect.x, overflow.rect.y) == overflow
    assert view._board_cell_at(0, 0) is None


def test_compact_board_shows_one_card_and_overflow() -> None:
    world = make([card(number, Column.TODO, "codex1") for number in range(1, 4)], (50, 20))
    assert [cell.task_id for cell in cells(world, Column.TODO)] == ["#1"]
    assert cells(world, Column.TODO, "overflow")[0].title == "+2 more"


def test_minimum_width_board_keeps_a_meaningful_overflow_count() -> None:
    world = make([card(number, Column.TODO, "codex1") for number in range(1, 4)], (30, 16))
    overflow = cells(world, Column.TODO, "overflow")[0]
    assert overflow.title in {"+2 more", "+2", "2+"}
    assert len(overflow.title) <= overflow.rect.w


def test_wide_board_shows_three_cards_and_overflow() -> None:
    world = make([card(number, Column.TODO, "codex1") for number in range(1, 6)], (160, 28))
    assert [cell.task_id for cell in cells(world, Column.TODO)] == ["#1", "#2", "#3"]
    assert cells(world, Column.TODO, "overflow")[0].title == "+2 more"
