"""The workspace UI's office floor (#202, from #125 by IamDavidLe).

On top of the classic OfficeView: a dark floor with a faint grid, names placed in free
cells (shortened when there is no room), and the wall board drawn as fixed-width columns
whose cards and overflow rows can be clicked. Pets keep their status colours and names
take the agent's colour, as in the classic office (idea.md, M20).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from rich.cells import cell_len
from rich.text import Text
from textual.events import MouseDown

from tomville.core.models import Status
from tomville.core.shapes import OfficeMap, Rect
from tomville.core.sprites import Sprites
from tomville.core.world import Appearance, World
from tomville.tui.office import ANIM_HZ, BUBBLE_STYLE, PARCEL_STYLE, STATUS_STYLE, OfficeView, Overlays
from tomville.tui.workspace.board import BoardCell, BoardLayout, board_layout, truncate

FLOOR_BACKGROUND = "#050608"
FLOOR_STYLE = f"#4A6685 on {FLOOR_BACKGROUND}"
GRID_STYLE = f"#1B2A3A on {FLOOR_BACKGROUND}"
GRID_SPACING_X, GRID_SPACING_Y = 8, 4

Box = tuple[int, int, int, int]  # x, y, width, height


def short_label(name: str) -> str:
    """A short form of an agent's name for crowded floors: CLAUDE, C1 for codex1."""
    first = name.replace("_", "-").split("-")[0] or name
    if first.isalpha():
        return first.upper()
    prefix = "".join(char for char in first if char.isalpha())
    suffix = "".join(char for char in first if char.isdigit())
    if prefix and suffix:
        return f"{prefix[0].upper()}{suffix}"
    return first[:4].upper()


def _overlap(a: Box, b: Box) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


class WorkspaceOfficeView(OfficeView):
    can_focus = True

    def __init__(self, world: World | None = None, sprites: Sprites | None = None, *,
                 pet_colors: Mapping[str, str] | None = None, roster: Iterable[str] = (),
                 terminal_colors: bool = False, **kwargs: str | bool | None) -> None:
        super().__init__(world, sprites, pet_colors=pet_colors, roster=roster, terminal_colors=terminal_colors, **kwargs)
        self._floor_key: tuple[int, int, int, bool] | None = None
        self._floor: list[Text] = []
        self._blocked_key: tuple[int, int, int] | None = None
        self._blocked: set[tuple[int, int]] = set()

    # --- floor ----------------------------------------------------------------------------------

    def _cache_floor(self, office: OfficeMap) -> None:
        """A dark floor with a sparse grid, built once per layout. The board's inside is left
        empty: the board columns are drawn over it."""
        key = (id(office), office.width, office.height, self.terminal_colors)
        if key == self._floor_key:
            return
        board = office.zones.get("board")
        rows: list[Text] = []
        for y, row in enumerate(office.rows):
            cells = list(row)
            if board is not None and board.y < y < board.y + board.h - 1:
                for x in range(board.x + 1, board.x + board.w - 1):
                    cells[x] = " "
            grid: list[int] = []
            if y % GRID_SPACING_Y == 0:
                for x in range(GRID_SPACING_X, len(cells) - 1, GRID_SPACING_X):
                    # empty floor only: never the gap in a title such as "DEV FLOOR"
                    if cells[x - 1:x + 2] == [" ", " ", " "] and not (board and board.contains(x, y)):
                        cells[x] = "·"
                        grid.append(x)
            text = Text("".join(cells), style=self._floor_style(), no_wrap=True, overflow="crop")
            for x in grid:
                text.stylize("dim" if self.terminal_colors else GRID_STYLE, x, x + 1)
            rows.append(text)
        self._floor_key, self._floor = key, rows

    def _floor_row(self, office: OfficeMap, y: int) -> Text | str:
        self._cache_floor(office)
        return self._floor[y]

    def _floor_cells(self, office: OfficeMap, y: int) -> list[tuple[str, str]]:
        self._cache_floor(office)
        return [(ch, self._floor_style()) for ch in self._floor[y].plain]

    def _floor_style(self) -> str:
        return "" if self.terminal_colors else FLOOR_STYLE  # green-screen: the terminal's own colours

    def _paint(self, style: str, under: str) -> str:
        """Overlays keep the floor's background unless they bring their own."""
        if not style or not under:
            return style or under
        return style if " on " in style else f"{style} on {under.rsplit(' on ', 1)[-1]}"

    # --- what is drawn over it -------------------------------------------------------------------

    def board(self) -> BoardLayout:
        return board_layout(self.world, self.agent_colors())

    def _overlays(self) -> Overlays:
        rows: Overlays = {}

        def put(x: int, y: int, s: str, style: str) -> None:
            rows.setdefault(y, []).append((x, s, style))

        parcels = self.world.parcel_cells()
        for x, y, label in parcels:
            text = f"[{label}]"
            put(x - cell_len(text) // 2, y, text, PARCEL_STYLE)
        apps = self.world.appearances()
        labels = self._place_labels(apps, parcels)
        for a in apps:
            frames = self.sprites.frames(a.name, a.kind)
            moving = a.moving or a.status is Status.WORKING
            frame = frames[int(self.world.time * ANIM_HZ) % len(frames)] if moving else frames[0]
            put(a.x, a.y, frame, STATUS_STYLE[a.status])  # the pet keeps its status colour
            if a.name in labels:
                text, x, y = labels[a.name]
                blocked = a.status is Status.BLOCKED  # status wins: a blocked agent's name is red
                put(x, y, text, STATUS_STYLE[Status.BLOCKED] if blocked else f"bold {self.name_style(a.name) or 'white'}")
        self._draw_board(put)
        for a in apps:
            rect = self.world.bubble_rect(a.name)
            if rect is not None:
                put(rect.x, rect.y, f" {a.bubble[:28]} ", BUBBLE_STYLE)
        return rows

    def _draw_board(self, put: Callable[[int, int, str, str], None]) -> None:
        layout = self.board()
        for column in layout.columns:
            put(column.rect.x, column.rect.y, truncate(column.title, column.rect.w), "bold white")
        for cell in layout.cells:
            if cell.kind == "overflow":
                put(cell.rect.x, cell.rect.y, truncate(cell.title, cell.rect.w), "dim")
                continue
            task_id = truncate(cell.task_id or "", cell.rect.w)
            style = f"bold {cell.assigned_agent_color}" if cell.assigned_agent_color else "dim"
            put(cell.rect.x, cell.rect.y, task_id, style)
            if cell.title and cell_len(task_id) + 1 < cell.rect.w:
                put(cell.rect.x + cell_len(task_id) + 1, cell.rect.y, cell.title, style)

    def _place_labels(self, apps: list[Appearance], parcels: list[tuple[int, int, str]]) -> dict[str, tuple[str, int, int]]:
        """Whole names in free cells beside, above or below the pet; a short name if none fits."""
        office = self.world.office
        if office is None:
            return {}
        key = (id(office), office.width, office.height)
        if key != self._blocked_key:
            self._blocked_key = key
            self._blocked = {(x, y) for y, row in enumerate(office.rows) for x, ch in enumerate(row) if ch != " "}
            furniture: list[Rect] = list(office.desks.values())
            furniture += [office.zones[name] for name in ("board", "boss_desk") if name in office.zones]
            for rect in furniture:
                self._blocked.update((x, y) for y in range(rect.y, rect.y + rect.h) for x in range(rect.x, rect.x + rect.w))
        taken: set[tuple[int, int]] = set()
        for x, y, label in parcels:
            start = x - cell_len(f"[{label}]") // 2
            taken.update((cx, y) for cx in range(start, start + cell_len(label) + 2))
        for name in self.world.pets:
            bubble = self.world.bubble_rect(name)
            if bubble is not None:
                taken.update((x, bubble.y) for x in range(bubble.x, bubble.x + bubble.w))
        sprites: list[Box] = [(a.x, a.y, 2, 1) for a in apps]
        used: list[Box] = []
        bounds = (1, 1, max(0, office.width - 2), max(0, office.height - 2))

        def fits(x: int, y: int, text: str) -> bool:
            width = cell_len(text)
            box = (x, y, width, 1)
            return (width >= 1 and bounds[1] <= y < bounds[1] + bounds[3] and bounds[0] <= x
                    and x + width <= bounds[0] + bounds[2]
                    and not any(_overlap(box, other) for other in used + sprites)
                    and not any((cx, y) in self._blocked or (cx, y) in taken for cx in range(x, x + width)))

        def spots(a: Appearance, width: int) -> list[tuple[int, int]]:
            """Beside, centred above or below, then above or below flush with either edge (#227: near a wall)."""
            return [(a.x + 2, a.y), (a.x + 1 - width // 2, a.y - 1), (a.x + 1 - width // 2, a.y + 1), (a.x - width, a.y),
                    (a.x, a.y - 1), (a.x, a.y + 1), (a.x + 2 - width, a.y - 1), (a.x + 2 - width, a.y + 1)]

        placed: dict[str, tuple[str, int, int]] = {}
        for a in apps:
            for text in (a.label, short_label(a.name)):
                width = cell_len(text)
                spot = next(((x, y) for x, y in spots(a, width) if fits(x, y, text)), None)
                if spot is not None:
                    used.append((*spot, width, 1))
                    placed[a.name] = (text, *spot)
                    break
        return placed

    # --- clicks ---------------------------------------------------------------------------------

    def board_cell_at(self, x: int, y: int) -> BoardCell | None:
        """The card or overflow row drawn at an office cell: the same layout as the drawing."""
        return self.board().cell_at(x, y)

    def on_mouse_down(self, event: MouseDown) -> None:
        """Clicking a card opens it; clicking "+N more" opens the full board on that column."""
        if event.button != 1:
            return
        self.focus()
        app = self.app
        sync = getattr(app, "_sync_focus_to", None)
        if sync:
            sync(self)
        content = self.content_region
        cell = self.board_cell_at(event.x - (content.x - self.region.x), event.y - (content.y - self.region.y))
        if cell is None:
            return
        if cell.kind == "card" and cell.card is not None:
            app.focus_task(cell.card)  # type: ignore[attr-defined]
        else:
            app.open_board_column(cell.column)  # type: ignore[attr-defined]
        event.stop()
