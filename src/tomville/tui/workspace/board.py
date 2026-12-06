"""The office wall board of the workspace UI: fixed-width columns and their click targets.

From #125 (IamDavidLe), moved out of the shared world so the classic office is unchanged.
One layout is used both to draw the cards and to find what a click hit.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from rich.cells import cell_len

from tomville.core.models import Card, Column
from tomville.core.shapes import OfficeMap, Rect
from tomville.core.world import World

COLUMNS = ((Column.TODO, "TODO"), (Column.DOING, "DOING"), (Column.REVIEW, "REVIEW"))


@dataclass(frozen=True)
class BoardColumn:
    """One fixed-width status column on the wall board."""

    column: Column
    title: str
    rect: Rect


@dataclass(frozen=True)
class BoardCell:
    """One visible card or overflow row on the wall board."""

    column: Column
    kind: Literal["card", "overflow"]
    task_id: str | None
    title: str
    assigned_agent: str | None
    assigned_agent_color: str | None
    rect: Rect
    card: Card | None = None
    overflow_count: int = 0


@dataclass(frozen=True)
class BoardLayout:
    """The whole wall board: columns and cells, for drawing and for clicks."""

    columns: tuple[BoardColumn, ...]
    cells: tuple[BoardCell, ...]

    def cell_at(self, x: int, y: int) -> BoardCell | None:
        return next((cell for cell in self.cells if cell.rect.contains(x, y)), None)


def capacity(office: OfficeMap) -> int:
    """Cards shown per column before the overflow row: 1 compact, 2 normal, 3 wide."""
    board = office.zones.get("board")
    if board is None:
        return 0
    if office.width >= 160 and office.height >= 28:
        return 3
    return 2 if board.h >= 6 else 1


def board_layout(world: World, colors: Mapping[str, str]) -> BoardLayout:
    """The bounded wall board: the full Board panel keeps every task, this shows a preview."""
    office = world.office
    board = office.zones.get("board") if office else None
    cards_zone = office.zones.get("board_cards") if office else None
    if office is None or board is None or cards_zone is None:
        return BoardLayout((), ())
    column_width = (board.w - 2) // 3
    if column_width < 1 or cards_zone.h < 1:
        return BoardLayout((), ())
    columns = tuple(BoardColumn(column, title, Rect(board.x + 1 + index * column_width, board.y + 1, column_width, 1))
                    for index, (column, title) in enumerate(COLUMNS))
    shown_rows = min(capacity(office), max(1, cards_zone.h - 1))
    cells: list[BoardCell] = []
    for board_column in columns:
        cards = sorted((card for card in world.cards.values() if card.column is board_column.column),
                       key=lambda card: (len(card.id), card.id))
        shown = cards[:shown_rows]
        for row, card in enumerate(shown):
            cells.append(BoardCell(
                column=board_column.column, kind="card", task_id=card.id,
                title=card_title(card.id, card.title, board_column.rect.w), assigned_agent=card.agent,
                assigned_agent_color=colors.get(card.agent) if card.agent else None,
                rect=Rect(board_column.rect.x, cards_zone.y + row, board_column.rect.w, 1), card=card))
        if overflow := len(cards) - len(shown):
            cells.append(BoardCell(
                column=board_column.column, kind="overflow", task_id=None,
                title=overflow_label(overflow, board_column.rect.w), assigned_agent=None,
                assigned_agent_color=None, rect=Rect(board_column.rect.x, cards_zone.y + len(shown),
                                                     board_column.rect.w, 1),
                overflow_count=overflow))
    return BoardLayout(columns, tuple(cells))


def card_title(task_id: str, title: str, width: int) -> str:
    """A card title trimmed to fit after its id inside its column."""
    remaining = width - cell_len(task_id)
    if remaining <= 1:
        return ""
    if cell_len(title) <= remaining - 1:
        return title
    if remaining == 2:
        return "…"
    out: list[str] = []
    used = 0
    for char in title:
        if used + cell_len(char) > remaining - 2:
            break
        out.append(char)
        used += cell_len(char)
    return "".join(out) + "…"


def overflow_label(count: int, width: int) -> str:
    """The hidden-card count, still readable in a narrow column."""
    for label in (f"+{count} more", f"+{count}", f"{count}+"):
        if cell_len(label) <= width:
            return label
    return f"{count}+"[:width]


def truncate(value: str, width: int) -> str:
    """Trim text to `width` terminal cells, the last one an ellipsis when cut."""
    if width < 1:
        return ""
    if cell_len(value) <= width:
        return value
    if width == 1:
        return "…"
    out: list[str] = []
    used = 0
    for char in value:
        if used + cell_len(char) > width - 1:
            break
        out.append(char)
        used += cell_len(char)
    return "".join(out) + "…"
