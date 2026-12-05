"""The office floor widget: draws the world's map, then its pets, names and bubbles."""

from __future__ import annotations

from collections.abc import Callable
from time import perf_counter

from rich.cells import cell_len
from rich.text import Text
from textual.events import MouseDown
from textual.widget import Widget

from tomville.core.models import Column, Status
from tomville.core.presentation import agent_color_map
from tomville.core.shapes import OfficeMap
from tomville.core.sprites import Sprites
from tomville.core.world import BoardCell, World

ANIM_HZ = 4  # sprite frames per second, whatever the frame rate
MIN_RENDER_FPS = 5
RENDER_BUDGET = 0.65  # keep roughly one third of the loop free for input
BUBBLE_STYLE = "black on white"
PARCEL_STYLE = "bold white on blue"
FLOOR_BACKGROUND = "#050608"
FLOOR_STYLE = f"#4A6685 on {FLOOR_BACKGROUND}"
GRID_STYLE = f"#1B2A3A on {FLOOR_BACKGROUND}"
GRID_SPACING_X, GRID_SPACING_Y = 8, 4


def _truncate_cells(value: str, width: int) -> str:
    """Trim display text by terminal cells, using one cell for the ellipsis."""
    if width < 1:
        return ""
    if cell_len(value) <= width:
        return value
    if width == 1:
        return "…"
    out = []
    used = 0
    for char in value:
        char_width = cell_len(char)
        if used + char_width > width - 1:
            break
        out.append(char)
        used += char_width
    return "".join(out) + "…"


def _short_agent_label(name: str) -> str:
    """Keep a recognizable first name or compact numeric agent id."""
    pieces = name.replace("_", "-").split("-")
    first = pieces[0] if pieces else name
    if first.isalpha():
        return first.upper()
    prefix = "".join(char for char in first if char.isalpha())
    suffix = "".join(char for char in first if char.isdigit())
    if prefix and suffix:
        return f"{prefix[0].upper()}{suffix}"
    return first[:4].upper()


class OfficeView(Widget):
    DEFAULT_CSS = """
    OfficeView {
        width: 1fr;
        height: 1fr;
    }
    """

    def __init__(self, world: World | None = None, sprites: Sprites | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.world = world or World()
        self.sprites = sprites or Sprites()
        self._floor_key: tuple[int, int, int] | None = None
        self._floor_rows: list[Text] = []
        self._label_geometry_key: tuple[int, int, int] | None = None
        self._label_blocked: set[tuple[int, int]] = set()
        self._last_animation_frame = -1
        self._last_refresh_at = 0.0
        self.last_render_seconds = 0.0
        self._render_seconds_ema = 0.0

    @property
    def office(self) -> OfficeMap | None:
        return self.world.office

    def render(self) -> Text:
        started = perf_counter()
        self.world.resize(self.size.width, self.size.height)
        office = self.world.office
        if office is None:
            return Text("")
        self._cache_floor(office)
        overlays = self._overlays()
        out = Text(no_wrap=True, overflow="crop")
        for y, row in enumerate(office.rows):
            if y:
                out.append("\n")
            if y not in overlays:
                out.append(self._floor_rows[y])
                continue
            cells = [(ch, FLOOR_STYLE) for ch in self._floor_rows[y].plain]
            for x, s, style in overlays[y]:
                for ch in s:
                    if 0 <= x < len(cells):
                        cell_style = style or cells[x][1]
                        if style and " on " not in style:
                            cell_style = f"{style} on {cells[x][1].rsplit(' on ', 1)[-1]}"
                        cells[x] = (ch, cell_style)
                    x += 1
                    if cell_len(ch) == 2 and 0 <= x < len(cells):
                        cells[x] = ("", cell_style)  # the second half of a wide character
                        x += 1
            for ch, style in cells:
                out.append(ch, style or None)
        self.last_render_seconds = perf_counter() - started
        self._render_seconds_ema = (
            self.last_render_seconds
            if self._render_seconds_ema == 0
            else self._render_seconds_ema * 0.75 + self.last_render_seconds * 0.25
        )
        return out

    def _cache_floor(self, office: OfficeMap) -> None:
        """Cache a dark floor and sparse grid accents once per layout."""
        key = (id(office), office.width, office.height)
        if key == self._floor_key:
            return
        rows: list[Text] = []
        hidden_panels = [
            office.zones[name]
            for name in ("summary_panel", "task_panel")
            if name in office.zones
        ]
        for y, row in enumerate(office.rows):
            cells = list(row)
            for panel in hidden_panels:
                if panel.y <= y < panel.y + panel.h:
                    for x in range(panel.x, panel.x + panel.w):
                        cells[x] = " "
            grid_cells = []
            if y % GRID_SPACING_Y == 0:
                for x in range(GRID_SPACING_X, len(cells) - 1, GRID_SPACING_X):
                    if cells[x] == " ":
                        cells[x] = "·"
                        grid_cells.append(x)
            text = Text("".join(cells), style=FLOOR_STYLE, no_wrap=True, overflow="crop")
            for x in grid_cells:
                text.stylize(GRID_STYLE, x, x + 1)
            rows.append(text)
        self._floor_key = key
        self._floor_rows = rows

    def render_fps(self, requested_fps: int) -> int:
        """Use recent render cost to leave time for input and Textual itself."""
        if self._render_seconds_ema <= 0:
            return requested_fps
        sustainable = max(MIN_RENDER_FPS, int(RENDER_BUDGET / self._render_seconds_ema))
        return min(requested_fps, sustainable)

    def on_mouse_down(self, event: MouseDown) -> None:
        """Open Task Focus when a user clicks a rendered mini-board card."""
        if event.button != 1:
            return
        self.focus()
        self.app._sync_focus_to(self)
        content = self.content_region
        x = event.x - (content.x - self.region.x)
        y = event.y - (content.y - self.region.y)
        cell = self._board_cell_at(x, y)
        if cell is None:
            return
        if cell.kind == "card" and cell.card is not None:
            self.app.focus_task(cell.card)
        else:
            self.app.open_board_column(cell.column)
        event.stop()

    def _board_cell_at(self, x: int, y: int) -> BoardCell | None:
        """Resolve a click through the same cells used to draw the mini-board."""
        return self.world.board_cell_at(x, y)

    def _cell_style(self, x: int, y: int, ch: str) -> str:
        """Return the flat floor style for compatibility with older callers."""
        return FLOOR_STYLE

    def needs_refresh(self, requested_fps: int) -> bool:
        """Refresh every movement frame, but animate stationary sprites at 4 Hz."""
        moving = any(pet.path for pet in self.world.pets.values()) or any(
            parcel.path for parcel in self.world.parcels.values()
        )
        animated = moving or any(
            pet.bubbles or pet.status in (Status.WORKING, Status.BLOCKED)
            for pet in self.world.pets.values()
        )
        expiring_parcel = any(parcel.stay is not None for parcel in self.world.parcels.values())
        if not animated and not expiring_parcel:
            return False
        target_fps = self.render_fps(requested_fps)
        if not moving:
            target_fps = min(target_fps, ANIM_HZ if animated else 1)
        now = perf_counter()
        if now - self._last_refresh_at < 1 / target_fps:
            return False
        frame = int(self.world.time * ANIM_HZ)
        if animated and not moving and frame == self._last_animation_frame:
            return False
        self._last_animation_frame = frame
        self._last_refresh_at = now
        return True

    def _overlays(self) -> dict[int, list[tuple[int, str, str]]]:
        """Everything drawn over the map, by row; later items win."""
        rows: dict[int, list[tuple[int, str, str]]] = {}

        def put(x: int, y: int, s: str, style: str) -> None:
            rows.setdefault(y, []).append((x, s, style))

        parcel_cells = self.world.parcel_cells()
        for x, y, label in parcel_cells:
            text = f"[{label}]"
            put(x - cell_len(text) // 2, y, text, PARCEL_STYLE)
        team = list(self.world.pets)
        colors = agent_color_map(team, self.world.agent_colors)
        apps = self.world.appearances()
        label_positions = self._place_agent_labels(apps, parcel_cells)
        for a in apps:
            style = colors.get(a.name, "#F59E0B")
            if self.sprites.style == "blocks":
                # The coloured cell background and two dark dots make a compact
                # pixel-agent face that stays exactly two terminal cells wide.
                put(a.x, a.y, "▪▪", f"black on {style}")
            else:
                frames = self.sprites.frames(a.name, a.kind)
                moving = a.moving or a.status is Status.WORKING
                frame = frames[int(self.world.time * ANIM_HZ) % len(frames)] if moving else frames[0]
                put(a.x, a.y, frame, style)
            label = label_positions.get(a.name)
            if label is not None:
                label_text, label_x, label_y = label
                label_style = f"bold {style}"
                if a.status is Status.BLOCKED:
                    label_style += " underline"
                put(label_x, label_y, label_text, label_style)
        self._draw_mini_board(put)
        self._draw_wide_room_summaries(put)
        for a in apps:
            rect = self.world.bubble_rect(a.name)
            if rect is not None:
                put(rect.x, rect.y, f" {a.bubble[:28]} ", BUBBLE_STYLE)
        return rows

    def _draw_wide_room_summaries(self, put) -> None:
        """Use one spare line per room for a bounded live summary on wide maps."""
        office = self.world.office
        if office is None or office.width < 160 or office.height < 28:
            return
        cards = list(self.world.cards.values())
        review_count = sum(card.column is Column.REVIEW for card in cards)
        research_count = sum(
            card.work_category is not None and card.work_category.value == "research"
            for card in cards
        )
        docs_count = sum(
            card.work_category is not None and card.work_category.value == "documentation"
            for card in cards
        )
        active_count = sum(pet.status is Status.WORKING for pet in self.world.pets.values())
        summaries = {
            "dev_floor": f"{len(self.world.pets)} agents · {active_count} active",
            "review": f"{review_count} review tasks",
            "library": f"{research_count} research · {docs_count} docs",
        }
        for name, summary in summaries.items():
            room = office.zones.get(f"room:{name}")
            y = room.y + 2 if room is not None else -1
            if room is None or y >= room.y + room.h - 1:
                continue
            # Desks or other furniture can occupy this line in a dense room.
            if any(office.rows[y][x] != " " for x in range(room.x + 1, room.x + room.w - 1)):
                continue
            put(room.x + 2, y, _truncate_cells(summary, room.w - 4), "dim")

    def _place_agent_labels(self, apps, parcel_cells):
        """Place complete names in blank cells without covering office details."""
        office = self.world.office
        if office is None:
            return {}
        key = (id(office), office.width, office.height)
        if key != self._label_geometry_key:
            self._label_geometry_key = key
            hidden_panels = tuple(
                office.zones[name]
                for name in ("summary_panel", "task_panel")
                if name in office.zones
            )
            self._label_blocked = {
                (x, y)
                for y, row in enumerate(office.rows)
                for x, ch in enumerate(row)
                if ch != " " and not any(panel.contains(x, y) for panel in hidden_panels)
            }
            furniture = list(office.desks.values())
            for name in ("board", "boss_desk"):
                rect = office.zones.get(name)
                if rect is not None:
                    furniture.append(rect)
            for rect in furniture:
                self._label_blocked.update(
                    (x, y)
                    for y in range(rect.y, rect.y + rect.h)
                    for x in range(rect.x, rect.x + rect.w)
                )

        dynamic_blocked = set()
        for x, y, label in parcel_cells:
            text = f"[{label}]"
            start = x - cell_len(text) // 2
            dynamic_blocked.update((cx, y) for cx in range(start, start + cell_len(text)))
        for name in self.world.pets:
            bubble = self.world.bubble_rect(name)
            if bubble is not None:
                dynamic_blocked.update(
                    (x, bubble.y)
                    for x in range(bubble.x, bubble.x + bubble.w)
                )
        if office.width >= 160 and office.height >= 28:
            for name in ("dev_floor", "review", "library"):
                room = office.zones.get(f"room:{name}")
                if room is None:
                    continue
                y = room.y + 2
                if y >= room.y + room.h - 1:
                    continue
                if any(office.rows[y][x] != " " for x in range(room.x + 1, room.x + room.w - 1)):
                    continue
                dynamic_blocked.update((x, y) for x in range(room.x + 1, room.x + room.w - 1))

        sprites = [(a.x, a.y, 2, 1) for a in apps]
        used_labels: list[tuple[int, int, int, int]] = []
        placed = {}

        def fits(x: int, y: int, text: str, bounds: tuple[int, int, int, int]) -> bool:
            width = cell_len(text)
            bx, by, bw, bh = bounds
            if width < 1 or y < by or y >= by + bh:
                return False
            if x < bx or x + width > bx + bw:
                return False
            rect = (x, y, width, 1)
            if any(self._rects_overlap(rect, other) for other in used_labels):
                return False
            if any(self._rects_overlap(rect, sprite) for sprite in sprites):
                return False
            if any((cx, y) in self._label_blocked or (cx, y) in dynamic_blocked
                   for cx in range(x, x + width)):
                return False
            return True

        for a in apps:
            full = a.label
            full_w = cell_len(full)
            room = next((r for name, r in office.zones.items()
                         if name.startswith("room:") and r.contains(a.x, a.y)), None)
            bounds = (
                (room.x + 1, room.y + 1, room.w - 2, room.h - 2)
                if room is not None
                else (1, 1, max(0, office.width - 2), max(0, office.height - 2))
            )
            options = (
                (a.x + 2, a.y),
                (a.x + 1 - full_w // 2, a.y - 1),
                (a.x + 1 - full_w // 2, a.y + 1),
                (a.x - full_w, a.y),
            )
            for x, y in options:
                if fits(x, y, full, bounds):
                    rect = (x, y, full_w, 1)
                    used_labels.append(rect)
                    placed[a.name] = (full, x, y)
                    break
            else:
                short = _short_agent_label(a.name)
                short_w = cell_len(short)
                x, y = a.x + 1 - short_w // 2, a.y + 1
                if fits(x, y, short, bounds):
                    used_labels.append((x, y, short_w, 1))
                    placed[a.name] = (short, x, y)
        return placed

    def _draw_mini_board(self, put: Callable[[int, int, str, str], None]) -> None:
        """Draw the bounded shared wall-board layout without recomputing it."""
        layout = self.world.board_layout()
        for column in layout.columns:
            put(column.rect.x, column.rect.y, _truncate_cells(column.title, column.rect.w), "bold white")
        for cell in layout.cells:
            if cell.kind == "overflow":
                put(cell.rect.x, cell.rect.y, _truncate_cells(cell.title, cell.rect.w), "dim")
                continue
            task_id = _truncate_cells(cell.task_id or "", cell.rect.w)
            if cell.assigned_agent is None:
                put(cell.rect.x, cell.rect.y, task_id, "dim")
                if cell.title and cell_len(task_id) + 1 < cell.rect.w:
                    put(cell.rect.x + cell_len(task_id) + 1, cell.rect.y, cell.title, "dim")
                continue
            card_style = f"bold {cell.assigned_agent_color or 'white'}"
            put(cell.rect.x, cell.rect.y, task_id, card_style)
            if cell.title and cell_len(task_id) + 1 < cell.rect.w:
                put(cell.rect.x + cell_len(task_id) + 1, cell.rect.y, cell.title, card_style)

    @staticmethod
    def _rects_overlap(a, b) -> bool:
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah
