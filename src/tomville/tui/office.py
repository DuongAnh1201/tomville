"""The office floor widget: draws the world's map, then its pets, names and bubbles."""

from __future__ import annotations

from time import perf_counter

from rich.cells import cell_len
from rich.text import Text
from textual.widget import Widget

from tomville.core.models import Status
from tomville.core.presentation import agent_color_map
from tomville.core.shapes import OfficeMap
from tomville.core.sprites import Sprites
from tomville.core.world import World

ANIM_HZ = 4  # sprite frames per second, whatever the frame rate
MIN_RENDER_FPS = 5
RENDER_BUDGET = 0.65  # keep roughly one third of the loop free for input
BUBBLE_STYLE = "black on white"
PARCEL_STYLE = "bold white on blue"
ROLE_LABELS = {
    "planning": "PLANNER",
    "development": "CODER",
    "research": "RESEARCHER",
    "review": "REVIEWER",
    "testing": "TESTER",
    "documentation": "WRITER",
    "deployment": "DEPLOYER",
    "coordination": "COORDINATOR",
}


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
        self._floor_cells: list[tuple[tuple[str, str], ...]] = []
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
            cells = list(self._floor_cells[y])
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
        """Build the expensive static floor once for each office layout."""
        key = (id(office), office.width, office.height)
        if key == self._floor_key:
            return
        rows: list[Text] = []
        cells_by_row: list[tuple[tuple[str, str], ...]] = []
        for y, row in enumerate(office.rows):
            cells = tuple((ch, self._cell_style(x, y, ch)) for x, ch in enumerate(row))
            text = Text(no_wrap=True, overflow="crop")
            for ch, style in cells:
                text.append(ch, style)
            rows.append(text)
            cells_by_row.append(cells)
        self._floor_key = key
        self._floor_rows = rows
        self._floor_cells = cells_by_row

    def render_fps(self, requested_fps: int) -> int:
        """Use recent render cost to leave time for input and Textual itself."""
        if self._render_seconds_ema <= 0:
            return requested_fps
        sustainable = max(MIN_RENDER_FPS, int(RENDER_BUDGET / self._render_seconds_ema))
        return min(requested_fps, sustainable)

    def needs_refresh(self, requested_fps: int) -> bool:
        """Refresh every movement frame, but animate stationary sprites at 4 Hz."""
        moving = any(pet.path for pet in self.world.pets.values()) or any(
            parcel.path for parcel in self.world.parcels.values()
        )
        animated = moving or any(
            pet.bubbles or pet.status is Status.WORKING for pet in self.world.pets.values()
        )
        if not animated:
            return False
        target_fps = self.render_fps(requested_fps)
        if not moving:
            target_fps = min(target_fps, ANIM_HZ)
        now = perf_counter()
        if now - self._last_refresh_at < 1 / target_fps:
            return False
        frame = int(self.world.time * ANIM_HZ)
        if not moving and frame == self._last_animation_frame:
            return False
        self._last_animation_frame = frame
        self._last_refresh_at = now
        return True

    def _cell_style(self, x: int, y: int, ch: str) -> str:
        """Paint the floor as a subtle grid with room fills and clear borders."""
        background = self._cell_background(x, y)
        office = self.world.office
        room = next((rect for name, rect in office.zones.items()
                     if name.startswith("room:") and rect.contains(x, y)), None)
        if ch in "┌┐└┘─│":
            foreground = "#405B79"
        elif room and y == room.y:
            foreground = "#70859F"
        elif ch == "▓" or x % 4 == 0 or y % 2 == 0:
            foreground = "#263548"
        else:
            foreground = background
        return f"{foreground} on {background}"

    def _cell_background(self, x: int, y: int) -> str:
        office = self.world.office
        in_room = any(name.startswith("room:") and rect.contains(x, y)
                      for name, rect in office.zones.items())
        return "#1B2938" if in_room else "#17212E"

    def _overlays(self) -> dict[int, list[tuple[int, str, str]]]:
        """Everything drawn over the map, by row; later items win."""
        rows: dict[int, list[tuple[int, str, str]]] = {}

        def put(x: int, y: int, s: str, style: str) -> None:
            rows.setdefault(y, []).append((x, s, style))

        for x, y, label in self.world.parcel_cells():
            text = f"[{label}]"
            put(x - cell_len(text) // 2, y, text, PARCEL_STYLE)
        team = list(self.world.pets)
        colors = agent_color_map(team, self.world.agent_colors)
        for x, y, text, agent in self.world.board_cells():
            put(x, y, text, f"bold {colors.get(agent, 'white')}" if agent else "dim")
        apps = self.world.appearances()
        for a in apps:
            style = colors.get(a.name, "#F59E0B")
            if self.sprites.style == "blocks":
                # The coloured cell background and two dark dots make a compact
                # pixel-agent face that stays exactly two terminal cells wide.
                put(a.x, a.y, "▪▪", f"black on {style}")
                category = self.world.pets[a.name].work_category.value
                role = ROLE_LABELS.get(category, a.kind.upper())
                role_y = a.y - 1 if a.y > 1 else a.y + 1
                put(a.x, role_y, role, f"bold {style}")
                if a.mark:
                    put(a.x + len(role) + 1, role_y, a.mark, f"bold {style}")
            else:
                frames = self.sprites.frames(a.name, a.kind)
                moving = a.moving or a.status is Status.WORKING
                frame = frames[int(self.world.time * ANIM_HZ) % len(frames)] if moving else frames[0]
                put(a.x, a.y, frame, style)
                label_style = f"bold {style}"
                if a.status is Status.BLOCKED:
                    label_style += " underline"
                put(a.label_x, a.y if a.label_y is None else a.label_y, a.label, label_style)
        for a in apps:
            rect = self.world.bubble_rect(a.name)
            if rect is not None:
                put(rect.x, rect.y, f" {a.bubble[:28]} ", BUBBLE_STYLE)
        return rows
