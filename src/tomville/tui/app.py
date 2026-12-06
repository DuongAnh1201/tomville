"""The Tomville app: office floor, Attention, Team, Board, Timeline, and key bar."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, replace
from pathlib import Path
from datetime import datetime
from rich.cells import cell_len
from rich.text import Text

from tomville.core.categories import CategoryScheme, CategorizedEvent, CategorizedTimeline, categorize
from tomville.core.events import EventReader
from tomville.core.models import Agent, AgentAppeared, AgentLeft, AgentStatusChanged, AttentionItem, Card, CardChanged, CardRemoved, BoardOffline, BoardOnline, DocChanged, MessageSent, ReportedEvent, Column, Event, Severity, Status, TimelineEvent, TimelineType, WorkCategory
from tomville.core.presentation import agent_color_map, parse_work_category
from tomville.core.settings import ReaderSettings, load_settings
from tomville.core.timeline import AttentionRules, TimelineStore, normalize, resolution_record

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, ScrollableContainer, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.events import MouseDown, MouseMove, MouseScrollLeft, MouseScrollRight, MouseUp
from textual.widgets import Button, Input, RichLog, Static

from tomville.core.sprites import Sprites
from tomville.core.world import World
from tomville.tui.office import OfficeView

# Terminal cells are roughly twice as tall as they are wide.
MIN_OFFICE_WIDTH = 30
MIN_OFFICE_HEIGHT = 10
MIN_SIDEBAR_HEIGHT = 15  # Four three-row panels plus three resize grips.

FPS_CHOICES = (5, 10, 15, 30, 60)
DEFAULT_FPS = 30
MAX_DT = 0.5  # a stalled frame never makes pets jump across the office
PERFORMANCE_RENDER_FPS = 15
# Rendering every cell is the expensive part of the office. These caps keep
# the Textual event loop free for input on high-resolution terminals.
LARGE_OFFICE_CELLS = 8_000
HUGE_OFFICE_CELLS = 20_000
MAX_BALANCED_RENDER_FPS = 30
MAX_LARGE_RENDER_FPS = 20
# Very large terminals still need headroom for pointer and keyboard events.
# 20 fps is substantially smoother while avoiding the input starvation that a
# full 60 fps redraw causes at this size.
MAX_HUGE_RENDER_FPS = 20
UI_EVENT_BATCH_SECONDS = 0.15
# Textual ships these two themes. The green-screen option keeps the dark base
# until Tomville owns a dedicated palette, rather than requesting a missing
# Textual theme and crashing the running workspace.
TEXTUAL_THEMES = {"night": "textual-dark", "game-boy": "textual-light", "green-screen": "textual-dark"}


@dataclass(frozen=True)
class AgentState:
    """The UI's status view, independent from EventReader's raw snapshot cache."""

    status: Status
    status_sequence: int
    source: str  # "event" or "snapshot"
    updated_at: float
    source_sequence: int | None = None


@dataclass(frozen=True)
class BoardOverflowTarget:
    """The bounded Overview row that opens one Board column."""

    column: Column


ACTIONABLE_TIMELINE_TYPES = frozenset({
    TimelineType.APPROVAL_NEEDED,
    TimelineType.LOGIN_NEEDED,
    TimelineType.MERGE_CONFLICT,
})
ATTENTION_RESOLUTION_TYPES = frozenset({
    TimelineType.RESUMED,
    TimelineType.RESOLVED,
    TimelineType.AGENT_APPEARED,
})


class MenuScreen(ModalScreen):
    """A compact btop-inspired command menu for the workspace."""

    CSS = """
    MenuScreen { align: center middle; background: $background 78%; }
    #menu-dialog { width: 52; height: auto; border: thick $accent; background: $surface; padding: 1 3; }
    #menu-title { content-align: center middle; color: $accent; text-style: bold; }
    #menu-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("up", "previous", show=False, priority=True), Binding("down", "next", show=False, priority=True),
                Binding("enter", "select", show=False), Binding("escape", "close", show=False),
                Binding("m", "close", show=False)]
    choices = ("Options", "Help", "Quit")

    def __init__(self) -> None:
        super().__init__()
        self.selected = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="menu-dialog"):
            yield Static("TOMVILLE", id="menu-title")
            yield Static("Workspace menu", id="menu-subtitle")
            yield Static(id="menu-items")
            yield Static("↑/↓ select · Enter open · Esc close", id="menu-hint")

    def on_mount(self) -> None:
        self._render_items()

    def _render_items(self) -> None:
        text = Text()
        for index, choice in enumerate(self.choices):
            text.append(("› " if index == self.selected else "  ") + choice + ("\n" if index < len(self.choices) - 1 else ""),
                        style="bold reverse" if index == self.selected else "")
        self.query_one("#menu-items", Static).update(text)

    def action_previous(self) -> None:
        self.selected = (self.selected - 1) % len(self.choices)
        self._render_items()

    def action_next(self) -> None:
        self.selected = (self.selected + 1) % len(self.choices)
        self._render_items()

    def action_select(self) -> None:
        choice = self.choices[self.selected]
        if choice == "Options":
            self.app.push_screen(OptionsScreen())
        elif choice == "Help":
            self.app.push_screen(HelpScreen())
        else:
            self.app.exit()

    def action_close(self) -> None:
        self.dismiss()


class TaskFilterScreen(ModalScreen[str | None]):
    """Small search prompt for filtering the task summary and full board."""

    CSS = """
    TaskFilterScreen { align: center middle; background: $background 78%; }
    #task-filter-dialog { width: 64; height: auto; max-width: 95%; border: round $accent; background: $surface; padding: 1 2; }
    #task-filter-hint { height: 1; color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False)]

    def __init__(self, current_filter: str | None = None) -> None:
        super().__init__()
        self.current_filter = current_filter or ""

    def compose(self) -> ComposeResult:
        with Vertical(id="task-filter-dialog"):
            yield Static("Filter tasks by ID, title, or agent")
            yield Input(value=self.current_filter, placeholder="Type to filter · Enter apply · Esc cancel", id="task-filter")
            yield Static("Leave empty to clear the filter", id="task-filter-hint")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_close(self) -> None:
        self.dismiss(None)


class OptionsScreen(ModalScreen):
    """Runtime-only preferences. Persisting a setting remains a CLI/config action."""

    CSS = """
    OptionsScreen { align: center middle; background: $background 78%; }
    #options-dialog { width: 94; height: auto; max-width: 95%; border: round $accent; background: $surface; padding: 0 1; }
    #options-tabs { height: 1; color: $text-muted; content-align: center middle; }
    #options-body { height: auto; min-height: 12; }
    #options-items { width: 38; min-width: 32; border-right: solid $accent; padding: 0 1; }
    #options-detail { width: 1fr; padding: 0 2; color: $text-muted; }
    #options-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("up", "previous", show=False, priority=True), Binding("down", "next", show=False, priority=True),
                Binding("left", "decrease", show=False), Binding("right", "increase", show=False),
                Binding("tab", "next_tab", show=False), Binding("shift+tab", "previous_tab", show=False),
                Binding("r", "refresh", show=False), Binding("escape", "close", show=False)]
    tabs = ("General", "Display", "Workspace")
    field_groups = (
        (("Theme", "theme", ("night", "game-boy", "green-screen")),
         ("Layout", "layout", ("auto", "landscape", "portrait"))),
        (("Sprite style", "style", ("emoji", "ascii", "blocks")),
         ("Frame rate", "fps", FPS_CHOICES),
         ("Performance mode", "performance_mode", ("balanced", "performance")),
         ("Render diagnostics", "diagnostics", ("open",))),
        (("Board refresh", "board", (15, 30, 60, 120)),),
    )
    descriptions = {
        "theme": "Choose the terminal colour treatment for this Tomville preview.",
        "layout": "Auto follows terminal size. Landscape keeps the office beside the activity panels.",
        "style": "Choose agent presentation. Blocks uses coloured pixel agents with role labels.",
        "fps": "Controls Office animation smoothness. Higher values use more terminal rendering work.",
        "performance_mode": "Performance caps animation at 15 fps so terminal input stays responsive. Balanced honours the selected frame rate, subject to canvas and render-cost caps.",
        "diagnostics": "Open the live Btop-style render panel. It shows requested and effective FPS, render cost, frame cost, canvas size, and cache state.",
        "board": "How often Tomville checks the configured board source. Press R to request one now.",
    }

    def __init__(self) -> None:
        super().__init__()
        self.tab = 0
        self.selected = 0

    @property
    def fields(self):
        return self.field_groups[self.tab]

    def compose(self) -> ComposeResult:
        with Vertical(id="options-dialog"):
            yield Static(id="options-tabs")
            with Horizontal(id="options-body"):
                yield Static(id="options-items")
                yield Static(id="options-detail")
            yield Static("↑/↓ select · ←/→ change · Tab category · R refresh · Esc back", id="options-hint")

    def on_mount(self) -> None:
        self.query_one("#options-dialog", Vertical).border_title = "Tomville · options"
        self._render_items()

    def _value(self, key):
        if key == "fps":
            return self.app.fps
        if key == "board":
            return self.app.reader.settings.check_seconds
        if key == "diagnostics":
            return "open"
        defaults = {"theme": "night", "layout": "auto", "style": "emoji", "performance_mode": "balanced"}
        return getattr(self.app.settings, key, defaults[key])

    def _render_items(self) -> None:
        tabs = Text("tab›  ")
        for index, label in enumerate(self.tabs):
            if index:
                tabs.append("   ")
            tabs.append(f"{index + 1} {label}", style="bold reverse" if index == self.tab else "")
        self.query_one("#options-tabs", Static).update(tabs)

        items = Text()
        for index, (label, key, _values) in enumerate(self.fields):
            value = self._value(key)
            items.append(f"{('› ' if index == self.selected else '  ')}{label:<20} ‹ {value} ›" + ("\n" if index < len(self.fields) - 1 else ""),
                         style="bold reverse" if index == self.selected else "")
        self.query_one("#options-items", Static).update(items)
        _label, key, values = self.fields[self.selected]
        value_list = ", ".join(str(value) for value in values)
        detail = Text()
        detail.append("Description\n", style="bold")
        detail.append(self.descriptions[key] + "\n\n")
        detail.append("Available values\n", style="bold")
        detail.append(value_list + "\n\n")
        detail.append("Runtime preview only. Use tmv config to persist settings.", style="dim")
        self.query_one("#options-detail", Static).update(detail)

    def action_previous(self) -> None:
        self.selected = (self.selected - 1) % len(self.fields)
        self._render_items()

    def action_next(self) -> None:
        self.selected = (self.selected + 1) % len(self.fields)
        self._render_items()

    def action_next_tab(self) -> None:
        self.tab = (self.tab + 1) % len(self.tabs)
        self.selected = 0
        self._render_items()

    def action_previous_tab(self) -> None:
        self.tab = (self.tab - 1) % len(self.tabs)
        self.selected = 0
        self._render_items()

    def _change(self, direction: int) -> None:
        _label, key, values = self.fields[self.selected]
        current = self._value(key)
        value = values[(values.index(current) + direction) % len(values)] if current in values else values[0]
        if key == "fps":
            self.app.fps = value
            self.app._start_timer(restart=True)
        elif key == "performance_mode":
            self.app.settings.performance_mode = value
            self.app._start_timer(restart=True)
            self.app.notify(f"{value.title()} render mode", title="Performance", timeout=2)
        elif key == "diagnostics":
            self.app.push_screen(PerformanceScreen())
            return
        elif key == "board":
            self.app.reader.settings.check_seconds = value
            self.app.reader.board_wake.set()
            self.app.query_one(BoardPanel).border_title = "TASK SUMMARY"
        elif key == "style":
            while self.app.sprites.style != value:
                self.app.sprites.cycle_style()
            self.app.settings.style = value
        else:
            setattr(self.app.settings, key, value)
            if key == "theme":
                self.app.theme = TEXTUAL_THEMES[value]
                if value == "green-screen":
                    self.app.notify("Green-screen palette preview uses the dark base for now", title="Theme", timeout=2)
            else:
                self.app._apply_layout(self.app.size.width, self.app.size.height)
        self._render_items()

    def action_decrease(self) -> None:
        self._change(-1)

    def action_increase(self) -> None:
        self._change(1)

    def action_refresh(self) -> None:
        self.app.reader.board_wake.set()
        self.app.notify("Requested a board refresh", title="Options", timeout=2)

    def action_close(self) -> None:
        self.dismiss()


class PerformanceScreen(ModalScreen):
    """Live, inexpensive render diagnostics for the Btop-style performance controls."""

    CSS = """
    PerformanceScreen { align: center middle; background: $background 78%; }
    #performance-dialog { width: 64; height: auto; max-width: 95%; border: round $success; background: $surface; padding: 0 2; }
    #performance-metrics { min-height: 10; }
    #performance-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("d", "close", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(id="performance-dialog"):
            yield Static(id="performance-metrics")
            yield Static("D or Esc back · metrics update while this panel is open", id="performance-hint")

    def on_mount(self) -> None:
        self.query_one("#performance-dialog", Vertical).border_title = "performance · live diagnostics"
        self._last_metrics_text = None
        self._render_metrics()
        self.set_interval(1.0, self._render_metrics)

    def _render_metrics(self) -> None:
        offices = list(self.app.query(OfficeView))
        office = offices[0] if offices else None
        if office is None:
            self.query_one("#performance-metrics", Static).update("Office renderer is not mounted.")
            return
        width, height = office.size.width, office.size.height
        target_fps = self.app._effective_fps(width, height)
        sustainable_fps = office.render_fps(target_fps)
        render_ms = office.last_render_seconds * 1000
        render_ema_ms = office._render_seconds_ema * 1000
        frame_ms = self.app._last_frame_seconds * 1000
        frame_ema_ms = self.app._frame_seconds_ema * 1000
        mode = getattr(self.app.settings, "performance_mode", "balanced")
        cache = "warm" if office._floor_key is not None else "cold"
        metrics = Text()
        metrics.append("Render mode     ", style="bold")
        metrics.append(f"{mode}\n", style="bold green" if mode == "performance" else "bold")
        metrics.append("Frame rate      ", style="bold")
        metrics.append(f"requested {self.app.fps} fps · active cap {target_fps} fps · sustainable {sustainable_fps} fps\n")
        metrics.append("Office render   ", style="bold")
        metrics.append(f"{render_ms:.1f} ms last · {render_ema_ms:.1f} ms average\n")
        metrics.append("App frame       ", style="bold")
        metrics.append(f"{frame_ms:.1f} ms last · {frame_ema_ms:.1f} ms average\n")
        metrics.append("Canvas          ", style="bold")
        metrics.append(f"{width} × {height} · {width * height:,} cells\n")
        metrics.append("Floor cache     ", style="bold")
        metrics.append(f"{cache} · modal animation paused")
        if metrics.plain == self._last_metrics_text:
            return
        self._last_metrics_text = metrics.plain
        self.query_one("#performance-metrics", Static).update(metrics)

    def action_close(self) -> None:
        self.dismiss()


class HelpScreen(ModalScreen):
    """In-app shortcut reference, modelled after btop's concise help overlay."""

    CSS = """
    HelpScreen { align: center middle; background: $background 78%; }
    #help-dialog { width: 96; height: auto; max-width: 95%; max-height: 95%; border: round $accent; background: $surface; padding: 0 2; }
    #help-items { height: auto; min-height: 16; }
    #help-keys { width: 22; min-width: 18; padding: 0 1; color: $accent; content-align: right top; }
    #help-descriptions { width: 1fr; padding: 0 2; }
    #help-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("question_mark", "close", show=False),
                Binding("up", "scroll_help_up", show=False, priority=True),
                Binding("down", "scroll_help_down", show=False, priority=True)]
    rows = (("Mouse 1", "Click the Menu button and choose an action."),
            ("m", "Open or close the workspace menu."),
            ("F2, o", "Open Options from the workspace."),
            ("F1, h, ?", "Open this help reference."),
            ("Esc", "Return to the previous overlay or workspace."),
            ("↑, ↓", "Select in Needs Attention, Team, and Task Summary."),
            ("Enter", "Inspect the selected agent, task, or attention item."),
            ("b", "Open the full task board from Task Summary."),
            ("/", "Filter tasks by ID, title, or agent."),
            ("Esc in Summary", "Clear the selected task."),
            ("Mouse 1", "Click an agent or office mini-board task to inspect it."),
            ("← / →", "Scroll the focused sidebar section horizontally."),
            ("Ctrl+Arrows", "Page-scroll the focused sidebar section in any direction."),
            ("Alt+← / →", "Narrow or widen the sidebar."),
            ("Drag grips", "Resize the sidebar width or adjacent section heights."),
            ("←, →", "Change the selected Option value."),
            ("Tab / Shift+Tab", "Cycle focus through Office, Attention, Agents, Board, and Timeline."),
            ("Tab in Options", "Move to the next Options category."),
            ("r", "Refresh board data from Options."),
            ("1 / 2 / 3", "Switch between Overview, Focus, and Board modes."),
            ("t", "Show or hide the workspace sidebar."),
            ("g", "Cycle the board refresh interval."),
            ("f", "Cycle Office animation frame rate."),
            ("d", "Open Btop-style performance diagnostics."),
            ("s", "Cycle agent sprite style."),
            ("q", "Quit Tomville from the workspace."))

    def compose(self) -> ComposeResult:
        keys = Text("Key:\n", style="bold")
        descriptions = Text("Description:\n", style="bold")
        for index, (key, description) in enumerate(self.rows):
            keys.append(key, style="bold")
            keys.append("\n" if index < len(self.rows) - 1 else "")
            descriptions.append(description + ("\n" if index < len(self.rows) - 1 else ""))
        with VerticalScroll(id="help-dialog"):
            with Horizontal(id="help-items"):
                yield Static(keys, id="help-keys")
                yield Static(descriptions, id="help-descriptions")
            yield Static("Esc or ? returns to the menu · Tomville workspace reference", id="help-hint")

    def on_mount(self) -> None:
        dialog = self.query_one("#help-dialog", VerticalScroll)
        dialog.border_title = "help"
        dialog.focus()

    def action_scroll_help_up(self) -> None:
        self.query_one("#help-dialog", VerticalScroll).scroll_up(animate=False)

    def action_scroll_help_down(self) -> None:
        self.query_one("#help-dialog", VerticalScroll).scroll_down(animate=False)

    def action_close(self) -> None:
        self.dismiss()


class FocusScreen(ModalScreen):
    """A compact inspector for the selected attention item."""

    CSS = """
    FocusScreen { align: center middle; background: $background 78%; }
    #focus-dialog { width: 72; height: auto; max-width: 95%; border: round $accent; background: $surface; padding: 1 2; }
    #focus-details { height: auto; min-height: 5; }
    #focus-hint { height: 1; color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("p", "focus_pane", show=False)]

    def __init__(self, item: AttentionItem) -> None:
        super().__init__()
        self.item = item

    def compose(self) -> ComposeResult:
        app = self.app
        agent = app._agents_by_name().get(self.item.agent or "")
        card = app.reader.cards.get(self.item.task_id or "")
        details = Text()
        details.append("Action\n", style="bold")
        details.append(self.item.reason + "\n\n")
        if agent:
            details.append("Agent\n", style="bold")
            details.append(f"{agent.name} · {agent.status} · {agent.kind}\n")
            if agent.workspace_id or agent.cwd:
                details.append(f"Workspace: {agent.workspace_id or Path(agent.cwd).name}\n")
            details.append("\n")
        if card:
            details.append("Task\n", style="bold")
            details.append(f"{card.id} · {card.title}\n")
            details.append(f"{card.column.value.title()} · {card.agent or 'unassigned'}")
        with Vertical(id="focus-dialog"):
            yield Static(details, id="focus-details")
            yield Static("P focus agent pane · Esc close", id="focus-hint")

    def on_mount(self) -> None:
        if self.item.task_id:
            title = f"TASK FOCUS · {self.item.task_id}"
        else:
            title = f"AGENT FOCUS · {self.item.agent or 'Action'}"
        self.query_one("#focus-dialog", Vertical).border_title = _fit_single_line(title, 60)

    def action_focus_pane(self) -> None:
        target = self.item.pane_id or self.item.agent
        if not target:
            return
        self.app.run_worker(
            lambda: subprocess.run(["herdr", "agent", "focus", target], cwd=self.app.project,
                                   capture_output=True, text=True, timeout=10),
            thread=True, name="focus-agent-pane",
        )
        self.dismiss()

    def action_close(self) -> None:
        self.dismiss()


class SidebarTextScroll(ScrollableContainer):
    """A panel whose full text remains reachable in both scroll directions."""

    BINDINGS = [
        Binding("left", "scroll_panel_left", show=False, priority=True),
        Binding("right", "scroll_panel_right", show=False, priority=True),
    ]

    DEFAULT_CSS = """
    SidebarTextScroll {
        layout: vertical;
        overflow-x: auto;
        overflow-y: auto;
        scrollbar-size-horizontal: 1;
    }
    SidebarTextScroll > Static { height: auto; }
    """

    def compose(self) -> ComposeResult:
        yield Static("", id="panel-content")

    def set_content(self, content: Text | str) -> None:
        plain = content.plain if isinstance(content, Text) else str(content)
        width = max((cell_len(line) for line in plain.splitlines()), default=0)
        self._content_width = width
        widget = self.query_one("#panel-content", Static)
        widget.styles.width = max(width, self.content_region.width)
        widget.update(content)

    def on_resize(self, event) -> None:
        if not self.is_mounted:
            return
        widget = self.query_one("#panel-content", Static)
        widget.styles.width = max(getattr(self, "_content_width", 0), self.content_region.width)

    def action_scroll_panel_left(self) -> None:
        self.scroll_page_left(animate=False)

    def action_scroll_panel_right(self) -> None:
        self.scroll_page_right(animate=False)

    def on_mouse_scroll_left(self, event: MouseScrollLeft) -> None:
        self.scroll_page_left(animate=False)
        event.stop()

    def on_mouse_scroll_right(self, event: MouseScrollRight) -> None:
        self.scroll_page_right(animate=False)
        event.stop()


class SidebarResizeHandle(Static):
    """Mouse-drag grip that reallocates height between adjacent sections."""

    DEFAULT_CSS = """
    SidebarResizeHandle {
        height: 1;
        min-height: 1;
        max-height: 1;
        width: 1fr;
        content-align: center middle;
        color: #4A6685;
        background: $surface;
    }
    SidebarResizeHandle:hover { color: #E6EEF9; }
    """

    def __init__(self, above: str, below: str, **kwargs) -> None:
        super().__init__("····································", **kwargs)
        self.above, self.below = above, below
        self._last_screen_y: int | None = None
        self.tooltip = "Drag to resize adjacent sidebar sections"

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self.app._sidebar_resizing_allowed():
            return
        self._last_screen_y = int(event.screen_y if event.screen_y is not None else event.y + self.region.y)
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: MouseMove) -> None:
        if self._last_screen_y is None or event.button != 1:
            return
        if not self.app._sidebar_resizing_allowed():
            self._last_screen_y = None
            self.release_mouse()
            return
        screen_y = int(event.screen_y if event.screen_y is not None else event.y + self.region.y)
        delta = screen_y - self._last_screen_y
        if delta:
            self.app._resize_sidebar_split(self.above, self.below, delta)
            self._last_screen_y = screen_y
        event.stop()

    def on_mouse_up(self, event: MouseUp) -> None:
        if self._last_screen_y is not None:
            self._last_screen_y = None
            self.release_mouse()
            event.stop()


class SidebarWidthHandle(Static):
    """Drag the office/sidebar boundary to change the sidebar width."""

    DEFAULT_CSS = """
    SidebarWidthHandle {
        width: 1;
        min-width: 1;
        height: 1fr;
        content-align: center middle;
        color: #4A6685;
        background: $surface;
    }
    SidebarWidthHandle:hover { color: #E6EEF9; }
    SidebarWidthHandle.horizontal {
        width: 1fr;
        height: 1;
        min-height: 1;
        content-align: center middle;
    }
    """

    def __init__(self, **kwargs) -> None:
        super().__init__("┃", **kwargs)
        self._last_screen_x: int | None = None
        self._last_screen_y: int | None = None
        self.tooltip = "Drag left or right to resize the sidebar; in portrait, drag up or down to resize its height"

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self.app._sidebar_resizing_allowed():
            return
        self._last_screen_x = int(event.screen_x if event.screen_x is not None else event.x + self.region.x)
        self._last_screen_y = int(event.screen_y if event.screen_y is not None else event.y + self.region.y)
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: MouseMove) -> None:
        if self._last_screen_x is None or event.button != 1:
            return
        if not self.app._sidebar_resizing_allowed():
            self._last_screen_x = None
            self._last_screen_y = None
            self.release_mouse()
            return
        screen_x = int(event.screen_x if event.screen_x is not None else event.x + self.region.x)
        screen_y = int(event.screen_y if event.screen_y is not None else event.y + self.region.y)
        delta = self._last_screen_x - screen_x
        if delta:
            self.app._resize_sidebar_width(delta)
            self._last_screen_x = screen_x
        if self.app.query_one("#main").has_class("portrait") and self._last_screen_y is not None:
            height_delta = self._last_screen_y - screen_y
            if height_delta:
                self.app._resize_sidebar_height(height_delta)
                self._last_screen_y = screen_y
        event.stop()

    def on_mouse_up(self, event: MouseUp) -> None:
        if self._last_screen_x is not None:
            self._last_screen_x = None
            self._last_screen_y = None
            self.release_mouse()
            event.stop()


class TeamPanel(SidebarTextScroll):
    can_focus = True
    BINDINGS = [
        Binding("left", "scroll_panel_left", show=False, priority=True),
        Binding("right", "scroll_panel_right", show=False, priority=True),
        Binding("ctrl+up", "scroll_panel_up", show=False),
        Binding("ctrl+down", "scroll_panel_down", show=False),
    ]
    DEFAULT_CSS = """
    TeamPanel { height: 1fr; min-height: 3; border: round $secondary; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "TEAM SUMMARY"
        self.selected = 0
        self.visible_agents = []
        self._agent_rows = []
        self.set_content("No agents yet")

    def set_agents(self, agents, colors, categories, pets=None, cards=(), attention_count=0) -> None:
        selected_name = self.visible_agents[self.selected].name if self.visible_agents and self.selected < len(self.visible_agents) else None
        self._agents, self._colors, self._categories = dict(agents), colors, categories
        self._pets, self._cards, self._attention_count = pets or {}, tuple(cards), attention_count
        ordered_agents = sorted(
            agents.values(),
            key=lambda agent: (0 if agent.status is Status.BLOCKED else 1 if agent.status is Status.WORKING else 2, agent.name),
        )
        available_rows = max(2, self.size.height)
        visible_count = min(3, available_rows // 2)
        if len(ordered_agents) > visible_count:
            visible_count = max(1, min(3, (available_rows - 1) // 2))
        self.visible_agents = ordered_agents[:visible_count]
        self.selected = next((i for i, agent in enumerate(self.visible_agents) if agent.name == selected_name), 0)
        working = sum(agent.status is Status.WORKING for agent in agents.values())
        blocked = sum(agent.status is Status.BLOCKED for agent in agents.values())
        self.border_title = "TEAM SUMMARY"
        if not agents:
            self._agent_rows = []
            self.set_content("No agents yet")
            return
        assigned: dict[str, list] = {}
        for card in cards:
            if card.agent and card.column is not Column.DONE:
                assigned.setdefault(card.agent, []).append(card)
        text = Text()
        if working or blocked:
            text.append(f"{working} working · {blocked} blocked\n", style="dim")
        self._agent_rows = []
        for index, agent in enumerate(self.visible_agents):
            if index:
                text.append("\n")
            self._agent_rows.append(1 + index * 2 if working or blocked else index * 2)
            text.append("› " if index == self.selected else "● ", style=colors.get(agent.name, "#F59E0B"))
            text.append(agent.name + " ")
            status_style = "bold red" if agent.status is Status.BLOCKED else "bold blue" if agent.status is Status.WORKING else "dim"
            text.append(f"{str(agent.status).upper():<8}\n", style=status_style)
            pet = (pets or {}).get(agent.name)
            task_card = next((card for card in assigned.get(agent.name, ())
                              if card.column in (Column.DOING, Column.REVIEW)), None)
            task_card = task_card or next(iter(assigned.get(agent.name, ())), None)
            pet_category = pet.work_category if pet else WorkCategory.UNKNOWN
            category = (
                task_card.work_category if task_card and task_card.work_category
                else pet_category if pet_category is not WorkCategory.UNKNOWN
                else categories.get(agent.name, WorkCategory.UNKNOWN)
            )
            task = task_card.id if task_card else "no task"
            detail = f"  {category.value} · {task}"
            text.append(detail, style="dim")
        extra = len(agents) - len(self.visible_agents)
        if extra:
            text.append(f"\n+{extra} more", style="dim")
        self.set_content(text)

    def move(self, step: int) -> None:
        if self.visible_agents:
            self.selected = (self.selected + step) % len(self.visible_agents)
            self.set_agents(self._agents, self._colors, self._categories, self._pets, self._cards, self._attention_count)

    def action_move_previous(self) -> None:
        self.move(-1)

    def action_move_next(self) -> None:
        self.move(1)

    def action_scroll_panel_up(self) -> None:
        self.scroll_page_up(animate=False)

    def action_scroll_panel_down(self) -> None:
        self.scroll_page_down(animate=False)

    def selected_agent(self):
        return self.visible_agents[self.selected] if self.visible_agents else None

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1:
            return
        content = self.content_region
        row = max(0, int(event.y - (content.y - self.region.y) + self.scroll_y))
        index = next((i for i, start in enumerate(self._agent_rows) if start <= row <= start + 1), None)
        if index is None or index >= len(self.visible_agents):
            return
        self.selected = index
        self.set_agents(self._agents, self._colors, self._categories, self._pets, self._cards, self._attention_count)
        self.focus()
        self.app._sync_focus_to(self)
        self.app.action_open_attention()
        event.stop()


def _fit_single_line(value: str, width: int) -> str:
    """Keep sidebar data on one row and signal deliberate abbreviation."""
    value = " ".join(str(value).split())
    if cell_len(value) <= width:
        return value
    if width < 2:
        return "…" if width else ""
    output = []
    used = 0
    for character in value:
        character_width = cell_len(character)
        if used + character_width > width - 1:
            break
        output.append(character)
        used += character_width
    return "".join(output) + "…"


class BoardPanel(VerticalScroll):
    can_focus = True
    BINDINGS = [
        Binding("left", "scroll_panel_left", show=False, priority=True),
        Binding("right", "scroll_panel_right", show=False, priority=True),
        Binding("up", "move_selection_previous", show=False, priority=True),
        Binding("down", "move_selection_next", show=False, priority=True),
        Binding("enter", "inspect_selected", show=False, priority=True),
        Binding("b", "open_full_board", show=False, priority=True),
        Binding("slash", "filter_tasks", show=False, priority=True),
        Binding("escape", "clear_selection", show=False, priority=True),
    ]
    DEFAULT_CSS = """
    BoardPanel { height: 1fr; min-height: 3; overflow-x: auto; overflow-y: auto; scrollbar-size-horizontal: 1; border: round $secondary; padding: 0 1; }
    """

    def compose(self) -> ComposeResult:
        yield Static("No cards yet")

    def on_mount(self) -> None:
        self.border_title = "TASK SUMMARY"
        self.click_rows = []
        self.summary_tasks: list[Card] = []
        self.selected_task_id: str | None = None
        self._selection_cleared = False
        self._last_content = None

    def update(self, content) -> None:
        plain = content.plain if isinstance(content, Text) else str(content)
        if plain == self._last_content:
            return
        self._last_content = plain
        widget = self.query_one(Static)
        self._content_width = max((cell_len(line) for line in plain.splitlines()), default=0)
        widget.styles.width = max(self._content_width, self.content_region.width)
        widget.update(content)

    def on_resize(self, event) -> None:
        if not self.is_mounted:
            return
        self.query_one(Static).styles.width = max(getattr(self, "_content_width", 0), self.content_region.width)

    def action_scroll_panel_left(self) -> None:
        self.scroll_page_left(animate=False)

    def action_scroll_panel_right(self) -> None:
        self.scroll_page_right(animate=False)

    def on_mouse_scroll_left(self, event: MouseScrollLeft) -> None:
        self.scroll_page_left(animate=False)
        event.stop()

    def on_mouse_scroll_right(self, event: MouseScrollRight) -> None:
        self.scroll_page_right(animate=False)
        event.stop()

    def set_click_rows(self, targets: list[Card | BoardOverflowTarget | None]) -> None:
        """Associate each rendered row with its explicit click action."""
        self.click_rows = list(targets)

    def set_summary_tasks(self, tasks: list[Card]) -> None:
        """Update the keyboard selection to the currently visible priority tasks."""
        self.summary_tasks = list(tasks)
        task_ids = {task.id for task in tasks}
        if self.selected_task_id is not None and self.selected_task_id not in task_ids:
            self.selected_task_id = None
            self._selection_cleared = False
        if self.selected_task_id is None and tasks and not self._selection_cleared:
            self.selected_task_id = tasks[0].id

    def move_selection(self, step: int) -> None:
        if not self.summary_tasks:
            return
        task_ids = [task.id for task in self.summary_tasks]
        if self.selected_task_id in task_ids:
            index = task_ids.index(self.selected_task_id)
        else:
            index = -1 if step > 0 else 0
        self.selected_task_id = task_ids[(index + step) % len(task_ids)]
        self._selection_cleared = False
        self.app._show_state()

    def action_move_selection_previous(self) -> None:
        self.move_selection(-1)

    def action_move_selection_next(self) -> None:
        self.move_selection(1)

    def action_inspect_selected(self) -> None:
        card = next((task for task in self.summary_tasks if task.id == self.selected_task_id), None)
        if card is not None:
            self.app.focus_task(card)

    def action_open_full_board(self) -> None:
        self.app.action_board_mode()

    def action_filter_tasks(self) -> None:
        self.app.action_filter_tasks()

    def action_clear_selection(self) -> None:
        self.selected_task_id = None
        self._selection_cleared = True
        self.app._show_state()

    def _activate_click_row(self, index: int) -> bool:
        """Run the action represented by a rendered Board row."""
        if not 0 <= index < len(self.click_rows):
            return False
        target = self.click_rows[index]
        if isinstance(target, Card):
            self.app.focus_task(target)
        elif isinstance(target, BoardOverflowTarget):
            self.app.open_board_column(target.column)
        else:
            return False
        return True

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1:
            return
        self.focus()
        self.app._sync_focus_to(self)
        content = self.content_region
        index = max(0, int(event.y - (content.y - self.region.y) + self.scroll_y))
        if index >= len(self.click_rows):
            return
        if self._activate_click_row(index):
            event.stop()


class EventsPanel(RichLog):
    can_focus = True
    BINDINGS = [
        Binding("left", "scroll_panel_left", show=False, priority=True),
        Binding("right", "scroll_panel_right", show=False, priority=True),
    ]
    DEFAULT_CSS = """
    EventsPanel { height: 1fr; min-height: 3; overflow-x: auto; border: round $secondary; }
    """

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("max_lines", 6)
        kwargs.setdefault("min_width", 1)
        kwargs.setdefault("wrap", False)
        super().__init__(**kwargs)

    def on_mount(self) -> None:
        self.border_title = "Timeline"
        self.entries: list[Text] = []

    def action_scroll_panel_left(self) -> None:
        self.scroll_page_left(animate=False)

    def action_scroll_panel_right(self) -> None:
        self.scroll_page_right(animate=False)

    def on_mouse_scroll_left(self, event: MouseScrollLeft) -> None:
        self.scroll_page_left(animate=False)
        event.stop()

    def on_mouse_scroll_right(self, event: MouseScrollRight) -> None:
        self.scroll_page_right(animate=False)
        event.stop()

    def set_entries(self, entries: list[Text]) -> None:
        self.entries = list(entries[-6:])
        self.clear()
        for entry in reversed(self.entries):
            self.write(entry, scroll_end=False)

    def add_entries(self, entries: list[Text]) -> None:
        if entries:
            self.set_entries([*self.entries, *entries])


class AttentionPanel(SidebarTextScroll):
    can_focus = True
    BINDINGS = [
        Binding("up", "move_previous", show=False, priority=True),
        Binding("down", "move_next", show=False, priority=True),
        Binding("left", "scroll_panel_left", show=False, priority=True),
        Binding("right", "scroll_panel_right", show=False, priority=True),
        Binding("ctrl+up", "scroll_panel_up", show=False),
        Binding("ctrl+down", "scroll_panel_down", show=False),
    ]
    DEFAULT_CSS = """
    AttentionPanel { height: auto; min-height: 3; max-height: 14; border: round $warning; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "Needs Attention"
        self.items: list[AttentionItem] = []
        self.selected = 0
        self._render_width = self.size.width
        self._max_panel_height = 14
        self._programmatic_scroll_target: int | None = None
        self._attention_rows: list[tuple[int, int]] = []
        self.render_items()

    def set_items(self, items: list[AttentionItem]) -> None:
        title = f"Needs Attention · {len(items)}"
        desired_height = min(self._max_panel_height, max(3, len(items) * 3 + 2))
        resized_height = getattr(self.app, "_sidebar_panel_heights", {}).get("attention")
        panel_height = min(self._max_panel_height, resized_height) if resized_height else desired_height
        if (items == self.items and title == self.border_title and self.size.width == self._render_width
                and self.region.height == panel_height):
            return
        self.items = items
        self.selected = min(self.selected, max(0, len(items) - 1))
        count = len(items)
        self.border_title = title
        self.styles.height = panel_height
        self.styles.min_height = 3
        self.render_items()
        self._render_width = self.size.width

    def move(self, step: int) -> None:
        if self.items:
            self.selected = (self.selected + step) % len(self.items)
            self.render_items()
            self._ensure_selected_visible()

    def on_resize(self, event) -> None:
        super().on_resize(event)
        self.call_after_refresh(self._ensure_selected_visible)

    def _ensure_selected_visible(self) -> None:
        """Keep Enter's selected attention item inside the visible viewport."""
        if not self.items or self.selected >= len(self._attention_rows):
            return
        viewport = max(1, self.content_region.height)
        top = int(self.scroll_y)
        target = top
        row_start, row_end = self._attention_rows[self.selected]
        if row_end - row_start + 1 > viewport:
            target = row_start
        elif row_start < top:
            target = row_start
        elif row_end >= top + viewport:
            target = row_end - viewport + 1
        self._programmatic_scroll_target = target
        self.scroll_to(y=target, animate=False)
        if int(self.scroll_y) == target:
            self._programmatic_scroll_target = None

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        if not getattr(self, "items", None):
            return
        if self._programmatic_scroll_target is not None and int(new_value) == self._programmatic_scroll_target:
            self._programmatic_scroll_target = None
            return
        row = int(new_value)
        selected = next(
            (index for index, (start, end) in enumerate(self._attention_rows) if start <= row <= end),
            min(range(len(self._attention_rows)), key=lambda index: abs(self._attention_rows[index][0] - row)),
        )
        if selected != self.selected:
            self.selected = selected
            self.render_items()

    def action_move_previous(self) -> None:
        self.move(-1)

    def action_move_next(self) -> None:
        self.move(1)

    def action_scroll_panel_up(self) -> None:
        self.scroll_page_up(animate=False)

    def action_scroll_panel_down(self) -> None:
        self.scroll_page_down(animate=False)

    def selected_item(self) -> AttentionItem | None:
        return self.items[self.selected] if self.items else None

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self.items:
            return
        content = self.content_region
        row = max(0, int(event.y - (content.y - self.region.y) + self.scroll_y))
        index = next((i for i, (start, end) in enumerate(self._attention_rows) if start <= row <= end), None)
        if index is None:
            return
        self.selected = index
        self.render_items()
        self.focus()
        self.app._sync_focus_to(self)
        self.app.action_open_attention()
        event.stop()

    def render_items(self) -> None:
        self._attention_rows = []
        if not self.items:
            self.set_content("No actions required")
            return
        text = Text()
        for index, item in enumerate(self.items):
            reason = " ".join(item.reason.split())
            title = " ".join((item.title or reason).split())
            marker = "› " if index == self.selected else "  "
            style = "bold reverse" if index == self.selected else "bold red" if item.severity in (Severity.ACTION, Severity.URGENT, Severity.CRITICAL) else ""
            lines = [marker + title]
            detail = f"{item.task_id} · {reason}" if item.task_id else (reason if reason != title else "")
            if detail:
                lines.append("  " + detail)
            lines.append(f"  Enter: {item.action or ('Open agent' if item.agent else 'Review task')}")
            row_start = sum(end - start + 1 for start, end in self._attention_rows)
            row_end = row_start + len(lines) - 1
            self._attention_rows.append((row_start, row_end))
            for line_number, line in enumerate(lines):
                text.append(line, style=style if line_number == 0 else "dim")
                if line_number < len(lines) - 1 or index < len(self.items) - 1:
                    text.append("\n")
        self.set_content(text)


# Keep the widget's established name for callers while presenting it as the timeline.
TimelinePanel = EventsPanel


def timeline_line(record, colors: dict[str, str], category: str | None = None) -> Text:
    """Render an activity entry with identity and category on separate spans."""
    text = Text(f"{record.time.astimezone():%H:%M:%S} ")
    message = record.message
    agent = record.agent
    position = message.find(agent) if agent else -1
    if position >= 0:
        text.append(message[:position])
        text.append(agent, style=colors.get(agent, "#F59E0B"))
        text.append(message[position + len(agent):])
    else:
        text.append(message)
    text.append(f"  ·  {category or record.work_category.value}", style="dim")
    return text


def make_world(settings, lead: str | None = None) -> World:
    """The world for the configured team shape. A pipeline has no boss unless one is set."""
    from tomville.core.shapes import PipelineShape

    configured = lead if lead is not None else getattr(settings, "lead", None)
    still = bool(getattr(settings, "still", False))
    if getattr(settings, "team", "lead") == "pipeline":
        return World(shape=PipelineShape(getattr(settings, "stages", ())), lead=configured, still=still)
    return World(lead=configured or "claude", still=still)


class MenuButton(Button):
    """A header menu control that remains outside keyboard focus order.

    The app handles its normal ``Button.Pressed`` message, so one completed
    mouse click opens the menu without changing keyboard focus first.
    """

    # The workspace-wide Enter binding must remain available as soon as the
    # office opens. Header controls are pointer controls, not tab stops.
    can_focus = False


class CommandButton(Button):
    """A pointer-only shortcut shown in the command bar.

    Making these buttons non-focusable prevents them from swallowing global
    keyboard bindings such as Enter, which opens the selected attention pane.
    """

    can_focus = False


class TomvilleApp(App):
    CSS = """
    #office-header { height: 1; layout: horizontal; background: $surface; }
    #office-title { width: 1fr; content-align: center middle; text-style: bold; }
    #command-bar { height: 1; layout: horizontal; background: $surface; }
    #command-context { width: 1fr; min-width: 12; height: 1; color: $text-muted; padding: 0 1; }
    #command-bar Button { width: auto; min-width: 0; height: 1; padding: 0 1; border: none; }
    OfficeView { border: solid $surface; }
    OfficeView:focus, AttentionPanel:focus, TeamPanel:focus, BoardPanel:focus, EventsPanel:focus { border: solid #E6EEF9; }
    #main { layout: horizontal; }
    #sidebar { width: 36; }
    #office-options {
        width: 13;
        min-width: 13;
        height: 1;
        padding: 0 1;
        border: none;
    }
    #main.portrait { layout: vertical; }
    #main.portrait OfficeView { height: 1fr; }
    #main.sidebar-overlay #sidebar { overlay: screen; position: absolute; }
    #main.sidebar-overlay SidebarWidthHandle { display: none; }
    """

    BINDINGS = [
        Binding("m", "menu", "Menu"),
        Binding("1", "overview_mode", "Overview", show=False),
        Binding("2", "focus_mode", "Focus", show=False),
        Binding("3", "board_mode", "Board", show=False),
        Binding("tab", "next_panel", "Next panel", show=False),
        Binding("shift+tab", "previous_panel", "Previous panel", show=False),
        Binding("ctrl+left", "sidebar_scroll_left", "Scroll sidebar left", show=False),
        Binding("ctrl+right", "sidebar_scroll_right", "Scroll sidebar right", show=False),
        Binding("alt+left", "sidebar_narrower", "Narrow sidebar", show=False),
        Binding("alt+right", "sidebar_wider", "Widen sidebar", show=False),
        Binding("t", "toggle_sidebar", "Sidebar"),
        Binding("g", "board_interval", "Board interval"),
        Binding("up", "attention_previous", "Previous attention", show=False),
        Binding("down", "attention_next", "Next attention", show=False),
        Binding("enter", "open_attention", "Open attention"),
        Binding("q", "quit", "Quit"),
        Binding("f", "cycle_fps", "FPS"),
        Binding("d", "diagnostics", "Stats"),
        Binding("s", "cycle_style", "Style"),
        Binding("question_mark", "help", "Help", key_display="?"),
    ]

    def __init__(
        self,
        project: Path | None = None,
        ville: str = "Tomville",
        settings: ReaderSettings | None = None,
        live: bool = True,
        lead: str | None = None,
        fps: int | None = None,
        sprites: Sprites | None = None,
    ) -> None:
        super().__init__()
        self.project = (project or Path.cwd()).resolve()
        self.ville = ville
        self.settings = settings or load_settings(self.project)
        self.ville = getattr(self.settings, 'name', '') or ville
        self.reader = EventReader(self.project, self.settings)
        self.reader.snapshot = self.load_snapshot
        self.timeline = TimelineStore(self.project)
        self.category_scheme = CategoryScheme.load(self.settings) if getattr(self.settings, 'work_categories', False) else None
        self.categorized_timeline = CategorizedTimeline(self.timeline) if getattr(self.settings, 'work_categories', False) else None
        self.attention_rules = AttentionRules()
        self.live = live
        self.world = make_world(self.settings, lead)
        self._sync_agent_presentation()
        self.sprites = sprites or Sprites.from_settings(self.settings)
        self.fps = fps if fps is not None else getattr(self.settings, "fps", DEFAULT_FPS)
        self._sidebar_visible: bool | None = None  # None follows available space
        self._sidebar_width_override: int | None = None
        self._sidebar_height_override: int | None = None
        self._sidebar_panel_heights: dict[str, int] = {}
        self._sidebar_resize_enabled = False
        self._frame_timer = None
        self._scheduled_frame_fps: int | None = None
        self._last_frame = time.monotonic()
        self._last_frame_seconds = 0.0
        self._frame_seconds_ema = 0.0
        self._pending_ui_events: list[Event] = []
        self._event_batch_timer = None
        self._active_attention_count = 0
        self._office_refresh_pending = False
        self._agent_state: dict[str, AgentState] = {}
        self._agent_status_sequence = 0
        self._source_event_sequence = 0
        self._focused_panel_index = 0
        self._board_column_filter: Column | None = None
        self._task_filter: str | None = None
        self._header_branch = "unknown branch"
        self._connection_state = "DEMO" if getattr(self.settings, "demo", False) else ("SYNCING" if live else "OFFLINE")
        self._clock_timer = None
        self.workspace_mode = "overview"

    def compose(self) -> ComposeResult:
        with Horizontal(id="office-header"):
            yield Static("Tomville", id="office-title")
            yield MenuButton("Menu", id="office-options", tooltip="Open the workspace menu")
        with Container(id="main"):
            office = OfficeView(self.world, self.sprites)
            office.can_focus = True
            yield office
            yield SidebarWidthHandle(id="sidebar-width-handle")
            with Vertical(id="sidebar"):
                yield AttentionPanel()
                yield SidebarResizeHandle("attention", "team", id="resize-attention-team")
                yield TeamPanel()
                yield SidebarResizeHandle("team", "board", id="resize-team-board")
                yield BoardPanel()
                yield SidebarResizeHandle("board", "timeline", id="resize-board-timeline")
                yield TimelinePanel()
        with Horizontal(id="command-bar"):
            yield Static("Focused: Office · Tab panels", id="command-context")
            yield CommandButton("m Menu", id="command-menu")
            yield CommandButton("t Sidebar", id="command-sidebar")
            yield CommandButton("g Board interval", id="command-board")
            yield CommandButton("↵ Open attention", id="command-attention")
            yield CommandButton("q Quit", id="command-quit")
            yield CommandButton("f FPS", id="command-fps")
            yield CommandButton("d Stats", id="command-diagnostics")
            yield CommandButton("s Style", id="command-style")
            yield CommandButton("? Help", id="command-help")

    def on_mount(self) -> None:
        try:
            branch = subprocess.run(["git", "-C", str(self.project), "branch", "--show-current"], capture_output=True, text=True, timeout=3).stdout.strip() or "detached"
        except (OSError, subprocess.SubprocessError):
            branch = "unknown branch"
        self._header_branch = branch
        self._update_header()
        self._clock_timer = self.set_interval(60, self._update_header)
        self.screen_change_signal.subscribe(self, self._handle_screen_change)
        self._apply_layout(self.size.width, self.size.height)
        self._focus_panel(0)
        categorized_records = self.categorized_timeline.read() if self.categorized_timeline else None
        records = ([item.event for item in categorized_records]
                   if categorized_records is not None else self.timeline.read())
        for record in records:
            self._apply_attention_record(record)
        timeline = self.query_one(TimelinePanel)
        visible_records = categorized_records[-6:] if categorized_records is not None else records[-6:]
        timeline.set_entries([
            timeline_line(item.event, self.world.agent_colors, item.category)
            if categorized_records is not None else timeline_line(item, self.world.agent_colors)
            for item in visible_records
        ])
        if not records:
            timeline.set_entries([Text("Office open. Waiting for agents…")])
        self._show_attention()
        self._start_timer()
        self.theme = TEXTUAL_THEMES.get(getattr(self.settings, 'theme', 'night'), 'textual-dark')
        if getattr(self.settings, 'demo', False):
            from tomville.core.status import demo_data
            agents, cards = demo_data()
            self.reader.update_agents(agents)
            self.reader.cards = {card.id: card for card in cards}
            self.load_snapshot(agents, cards)
        if self.live:
            self.run_worker(self.reader.run(self.queue_event), name="live-data")

    def _effective_fps(self, width: int, height: int) -> int:
        """Return a responsive render rate for the current terminal area."""
        selected_fps = self.fps
        if getattr(self.settings, "performance_mode", "balanced") == "performance":
            selected_fps = min(selected_fps, PERFORMANCE_RENDER_FPS)
        else:
            selected_fps = min(selected_fps, MAX_BALANCED_RENDER_FPS)
        cells = max(0, width) * max(0, height)
        if cells >= HUGE_OFFICE_CELLS:
            return min(selected_fps, MAX_HUGE_RENDER_FPS)
        if cells >= LARGE_OFFICE_CELLS:
            return min(selected_fps, MAX_LARGE_RENDER_FPS)
        return selected_fps

    def _start_timer(self, *, restart: bool = False) -> int:
        if restart:
            self._stop_frame_timer()
        offices = list(self.query(OfficeView))
        office = offices[0] if offices else None
        render_fps = self._effective_fps(office.size.width, office.size.height) if office else self.fps
        if not self._screen_stack:
            self._stop_frame_timer()
            return render_fps
        if isinstance(self.screen, ModalScreen):
            self._stop_frame_timer()
            return render_fps
        activity_fps = self._office_frame_rate(office, render_fps) if office else None
        self._set_frame_timer(activity_fps)
        return activity_fps or render_fps

    @staticmethod
    def _office_frame_rate(office: OfficeView, effective_fps: int) -> int | None:
        """Return a low-work frame rate, or None when the office can sleep."""
        moving = any(pet.path for pet in office.world.pets.values()) or any(
            parcel.path for parcel in office.world.parcels.values()
        )
        if moving:
            return min(15, effective_fps)
        animated = any(
            pet.bubbles or pet.status in (Status.WORKING, Status.BLOCKED)
            for pet in office.world.pets.values()
        )
        if animated:
            return min(5, max(4, effective_fps))
        # A stationary parcel can still expire, but it needs only a coarse tick.
        if any(parcel.stay is not None for parcel in office.world.parcels.values()):
            return 1
        # Keep one coarse wakeup so newly arrived state can start animation
        # without continuous idle polling. OfficeView itself remains clean.
        return 1

    def _set_frame_timer(self, fps: int | None) -> None:
        if fps == self._scheduled_frame_fps:
            return
        self._stop_frame_timer()
        if fps is None or fps <= 0:
            return
        self._last_frame = time.monotonic()
        self._scheduled_frame_fps = fps
        self._frame_timer = self.set_interval(1 / fps, self._frame)

    def _stop_frame_timer(self) -> None:
        if self._frame_timer is not None:
            self._frame_timer.stop()
            self._frame_timer = None
        self._scheduled_frame_fps = None

    def _frame(self) -> None:
        # Modal menus do not need the animated office behind them. Avoiding
        # those full-screen refreshes keeps menu selection responsive on a
        # busy workspace or a smaller terminal.
        if not self._screen_stack:
            return
        if isinstance(self.screen, ModalScreen):
            self._stop_frame_timer()
            return
        if self._office_refresh_pending:
            self._office_refresh_pending = False
            for view in self.query(OfficeView):
                view.refresh()
        now = time.monotonic()
        self.world.tick(min(now - self._last_frame, MAX_DT))
        self._last_frame = now
        self._flush_notes()
        for view in self.query(OfficeView):  # none left while the app shuts down
            render_fps = self._effective_fps(view.size.width, view.size.height)
            if view.needs_refresh(render_fps):
                view.refresh()
        self._last_frame_seconds = time.monotonic() - now
        self._frame_seconds_ema = (
            self._last_frame_seconds
            if self._frame_seconds_ema == 0
            else self._frame_seconds_ema * 0.75 + self._last_frame_seconds * 0.25
        )
        offices = list(self.query(OfficeView))
        office = offices[0] if offices else None
        effective_fps = self._effective_fps(office.size.width, office.size.height) if office else self.fps
        self._set_frame_timer(self._office_frame_rate(office, effective_fps) if office else None)

    def _handle_screen_change(self, screen) -> None:
        """Stop office work under modals and restart one timer when they close."""
        if isinstance(screen, ModalScreen):
            self._stop_frame_timer()
        elif screen is self.screen:
            self._start_timer(restart=True)

    def _flush_notes(self) -> None:
        for note in self.sprites.take_notes():
            for log in self.query(TimelinePanel):
                log.write(note)

    def action_cycle_style(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.notify(f"{self.sprites.cycle_style()} sprites", title="Style", timeout=2)

    def action_menu(self) -> None:
        # A click and its matching key event (or a double-click) must never
        # stack two modal screens. Nested menus leave the workspace appearing
        # frozen until each hidden modal is dismissed.
        if isinstance(self.screen, ModalScreen):
            return
        self.push_screen(MenuScreen())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Route every visible workspace control to the matching action."""
        if event.button.id == "office-options":
            event.stop()
            self.action_menu()
            return
        commands = {
            "command-menu": self.action_menu,
            "command-sidebar": self.action_toggle_sidebar,
            "command-board": self.action_board_interval,
            "command-attention": self.action_open_attention,
            "command-quit": self.exit,
            "command-fps": self.action_cycle_fps,
            "command-diagnostics": self.action_diagnostics,
            "command-style": self.action_cycle_style,
            "command-help": self.action_help,
        }
        command = commands.get(event.button.id)
        if command is not None:
            event.stop()
            command()

    def on_unmount(self) -> None:
        self._stop_frame_timer()
        if self._event_batch_timer is not None:
            self._event_batch_timer.stop()
            self._event_batch_timer = None
        if self._clock_timer is not None:
            self._clock_timer.stop()
            self._clock_timer = None

    def _update_header(self) -> None:
        """Refresh the compact project, connection, and local-time header."""
        available = max(20, self.size.width - 15)
        tail = f" · {self.workspace_mode.title()} · {self._connection_state} · {datetime.now().astimezone():%H:%M}"
        head = f"{self.ville.upper()} · {self.project.name} · {self._header_branch}"
        label = _fit_single_line(head, max(1, available - len(tail))) + tail
        self.query_one("#office-title", Static).update(label)

    def _set_connection_state(self, state: str) -> None:
        if self._connection_state == state:
            return
        self._connection_state = state
        self._update_header()

    def action_cycle_fps(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        i = FPS_CHOICES.index(self.fps) if self.fps in FPS_CHOICES else -1
        self.fps = FPS_CHOICES[(i + 1) % len(FPS_CHOICES)]
        render_fps = self._start_timer(restart=True)
        detail = f"{self.fps} fps" if render_fps == self.fps else f"{self.fps} fps · rendering at {render_fps} fps"
        self.notify(detail, title="Frame rate", timeout=2)

    def action_diagnostics(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.push_screen(PerformanceScreen())

    def on_resize(self, event) -> None:
        self._apply_layout(event.size.width, event.size.height)
        # A terminal pane split changes the available OfficeView dimensions.
        # Textual may defer its next render until after the terminal has
        # already finished closing the sibling pane, leaving the old room map
        # visible for a frame (or indefinitely in still mode). Rebuild once
        # layout has settled so closing a split immediately restores the
        # original full-width office arrangement.
        self.call_after_refresh(self._restore_office_layout)

    def _restore_office_layout(self) -> None:
        for office in self.query(OfficeView):
            office.world.resize(office.size.width, office.size.height)
            office.refresh()
        self._show_attention()
        self._show_state()
        self._start_timer(restart=True)

    def _apply_layout(self, width: int, height: int) -> None:
        layout = getattr(self.settings, "layout", "auto")
        portrait = layout == "portrait" or (layout == "auto" and height * 2 > width)
        main = self.query_one("#main")
        sidebar = self.query_one("#sidebar")
        main.set_class(portrait, "portrait")
        available_height = max(0, height - 2)  # Header and Footer
        self._sidebar_resize_enabled = available_height >= 15
        default_sidebar_width = max(24, min(36, width // 4))
        sidebar_width = self._sidebar_width_override or default_sidebar_width
        maximum_sidebar_width = width if portrait else max(24, width - MIN_OFFICE_WIDTH - 1)
        sidebar_width = max(24, min(maximum_sidebar_width, sidebar_width))
        sidebar_height = available_height // 3 if portrait else available_height
        if portrait and self._sidebar_height_override is not None:
            minimum_height = MIN_SIDEBAR_HEIGHT
            maximum_height = max(minimum_height, available_height - MIN_OFFICE_HEIGHT)
            sidebar_height = max(minimum_height, min(maximum_height, self._sidebar_height_override))
        fits = (width >= MIN_OFFICE_WIDTH and
                sidebar_height >= MIN_SIDEBAR_HEIGHT and
                (available_height - sidebar_height >= MIN_OFFICE_HEIGHT if portrait
                 else width - sidebar_width - 1 >= MIN_OFFICE_WIDTH))
        visible = fits if self._sidebar_visible is None else self._sidebar_visible
        # Explicitly revealing panels on a tiny screen overlays them, preserving
        # the office's minimum size. Press t again to return to the office.
        # A vertical split in portrait steals rows from the Office. Keep the
        # office at its usable height and float the sidebar above it instead.
        overlay = visible and (portrait or not fits)
        main.set_class(overlay, "sidebar-overlay")
        sidebar.styles.offset = (max(0, width - sidebar_width), 0) if overlay else (0, 0)
        sidebar.display = visible
        sidebar.styles.width = (
            sidebar_width
            if not portrait or overlay or self._sidebar_width_override is not None
            else width
        )
        sidebar.styles.height = available_height if overlay or not portrait else sidebar_height
        effective_sidebar_height = available_height if overlay or not portrait else sidebar_height
        attention = self.query_one(AttentionPanel)
        other_minimum = 12 if self.workspace_mode == "overview" and self._sidebar_resize_enabled else 9
        if self.workspace_mode == "focus":
            other_minimum = 4 if self._sidebar_resize_enabled else 3
        attention_max_height = min(14, max(3, effective_sidebar_height - other_minimum))
        attention._max_panel_height = attention_max_height
        attention.styles.max_height = attention_max_height
        for panel in (attention, self.query_one(TeamPanel), self.query_one(BoardPanel), self.query_one(TimelinePanel)):
            panel.styles.max_height = max(3, effective_sidebar_height)
        width_handle = self.query_one("#sidebar-width-handle")
        width_handle.set_class(False, "horizontal")
        width_handle.update("┃")
        width_handle.display = self._sidebar_resizing_allowed()
        self._apply_workspace_mode()

    def _apply_workspace_mode(self) -> None:
        """Show only the panels needed for the active workspace mode."""
        office = self.query_one(OfficeView)
        sidebar = self.query_one("#sidebar")
        attention = self.query_one(AttentionPanel)
        team = self.query_one(TeamPanel)
        board = self.query_one(BoardPanel)
        timeline = self.query_one(TimelinePanel)
        handles = (
            self.query_one("#resize-attention-team"),
            self.query_one("#resize-team-board"),
            self.query_one("#resize-board-timeline"),
        )
        if self.workspace_mode == "focus":
            office.display = attention.display = team.display = True
            board.display = timeline.display = False
            sidebar.styles.width = self._sidebar_width_override or min(36, max(24, self.size.width // 4))
            handles[0].display = self._sidebar_resizing_allowed()
            handles[1].display = handles[2].display = False
        elif self.workspace_mode == "board":
            office.display = attention.display = team.display = timeline.display = False
            board.display = True
            sidebar.display = True
            for handle in handles:
                handle.display = False
            sidebar.styles.width = max(24, self.size.width - 2)
            sidebar.styles.height = max(1, self.size.height - 2)
            board.styles.height = "1fr"
            board.styles.max_height = self.size.height
        else:
            office.display = attention.display = team.display = board.display = timeline.display = True
            board.styles.height = self._sidebar_panel_heights.get("board", "1fr")
            board.styles.max_height = self.size.height
            for handle in handles:
                handle.display = self._sidebar_resizing_allowed()
            width_handle = self.query_one("#sidebar-width-handle")
            width_handle.display = self._sidebar_resizing_allowed()
        self._update_header()
        self._focus_panel(self._focused_panel_index)

    def _sidebar_resizing_allowed(self) -> bool:
        """Whether the current layout has a real split boundary to resize."""
        return (
            self._sidebar_resize_enabled
            and self.workspace_mode != "board"
            and self.query_one("#sidebar").display
            and not self.query_one("#main").has_class("sidebar-overlay")
        )

    def _focusable_panels(self):
        return [widget for widget in (
            self.query_one(OfficeView), self.query_one(AttentionPanel),
            self.query_one(TeamPanel), self.query_one(BoardPanel),
            self.query_one(TimelinePanel),
        ) if widget.display]

    def _current_panel(self):
        """Return the workspace panel selected by Tab or a panel interaction."""
        panels = self._focusable_panels()
        return panels[self._focused_panel_index % len(panels)] if panels else None

    def _focus_panel(self, index: int) -> None:
        panels = self._focusable_panels()
        if not panels:
            return
        self._focused_panel_index = index % len(panels)
        panel = panels[self._focused_panel_index]
        panel.focus()
        self._update_focus_context(panel)

    def _sync_focus_to(self, panel) -> None:
        panels = self._focusable_panels()
        if panel in panels:
            self._focused_panel_index = panels.index(panel)
        self._update_focus_context(panel)

    def _update_focus_context(self, panel) -> None:
        short = {
            OfficeView: "Office", AttentionPanel: "Attention", TeamPanel: "Agents",
            BoardPanel: "Board", TimelinePanel: "Timeline",
        }.get(type(panel), "Workspace")
        context = f"Mode: {self.workspace_mode.title()} · Focus: {short}"
        if self.size.width >= 120:
            context += " · 1 Overview · 2 Focus · 3 Board · Tab Next panel"
        self.query_one("#command-context", Static).update(context)
        self._update_command_bar()

    def _update_command_bar(self) -> None:
        compact = self.size.width < 120
        labels = {
            "command-menu": ("m", "m Menu"),
            "command-sidebar": ("t", "t Sidebar"),
            "command-board": ("g", "g Board interval"),
            "command-attention": ("↵", "↵ Open attention"),
            "command-quit": ("q", "q Quit"),
            "command-fps": ("f", "f FPS"),
            "command-diagnostics": ("d", "d Stats"),
            "command-style": ("s", "s Style"),
            "command-help": ("?", "? Help"),
        }
        for button_id, pair in labels.items():
            self.query_one(f"#{button_id}", CommandButton).label = pair[0 if compact else 1]

    def action_next_panel(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self._focus_panel(self._focused_panel_index + 1)

    def action_previous_panel(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self._focus_panel(self._focused_panel_index - 1)

    def action_sidebar_scroll_left(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        panel = self.screen.focused
        if not isinstance(panel, ScrollableContainer):
            panel = next((item for item in self._focusable_panels()
                          if isinstance(item, ScrollableContainer)), None)
        if isinstance(panel, ScrollableContainer):
            panel.scroll_page_left(animate=False)

    def action_sidebar_scroll_right(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        panel = self.screen.focused
        if not isinstance(panel, ScrollableContainer):
            panel = next((item for item in self._focusable_panels()
                          if isinstance(item, ScrollableContainer)), None)
        if isinstance(panel, ScrollableContainer):
            panel.scroll_page_right(animate=False)

    def action_sidebar_narrower(self) -> None:
        self._resize_sidebar_width(-2)

    def action_sidebar_wider(self) -> None:
        self._resize_sidebar_width(2)

    def _resize_sidebar_width(self, change: int) -> None:
        if not self._sidebar_resizing_allowed():
            return
        current = self._sidebar_width_override
        if current is None:
            current = max(24, min(36, self.size.width // 4))
        portrait = self.query_one("#main").has_class("portrait")
        maximum = self.size.width if portrait else self.size.width - MIN_OFFICE_WIDTH - 1
        maximum = max(24, maximum)
        self._sidebar_width_override = max(24, min(maximum, current + change))
        self._apply_layout(self.size.width, self.size.height)

    def _resize_sidebar_height(self, change: int) -> None:
        if not change or not self._sidebar_resizing_allowed():
            return
        if not self.query_one("#main").has_class("portrait"):
            return
        available_height = max(0, self.size.height - 2)
        minimum = MIN_SIDEBAR_HEIGHT
        maximum = max(minimum, available_height - MIN_OFFICE_HEIGHT)
        current = self._sidebar_height_override or self.query_one("#sidebar").region.height
        self._sidebar_height_override = max(minimum, min(maximum, current + change))
        self._apply_layout(self.size.width, self.size.height)

    def _resize_sidebar_split(self, above_name: str, below_name: str, delta: int) -> None:
        if not delta or not self._sidebar_resizing_allowed():
            return
        panels = {
            "attention": self.query_one(AttentionPanel),
            "team": self.query_one(TeamPanel),
            "board": self.query_one(BoardPanel),
            "timeline": self.query_one(TimelinePanel),
        }
        above, below = panels[above_name], panels[below_name]
        minimum = {"attention": 3, "team": 3, "board": 3, "timeline": 3}
        above_height, below_height = above.region.height, below.region.height
        delta = max(-(above_height - minimum[above_name]),
                    min(delta, below_height - minimum[below_name]))
        if not delta:
            return
        available = max(1, self.query_one("#sidebar").size.height)
        above.styles.max_height = available
        below.styles.max_height = available
        above_height += delta
        below_height -= delta
        self._sidebar_panel_heights[above_name] = above_height
        self._sidebar_panel_heights[below_name] = below_height
        above.styles.height = above_height
        below.styles.height = below_height

    def action_overview_mode(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.workspace_mode = "overview"
        self._board_column_filter = None
        self._apply_layout(self.size.width, self.size.height)
        self._show_state()

    def action_focus_mode(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.workspace_mode = "focus"
        self._sidebar_visible = True
        self._apply_layout(self.size.width, self.size.height)

    def action_board_mode(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self._board_column_filter = None
        self.workspace_mode = "board"
        self._apply_layout(self.size.width, self.size.height)
        self._show_state()

    def open_board_column(self, column: Column) -> None:
        """Open the full Board view filtered to an overflow card's column."""
        self._board_column_filter = column
        self.workspace_mode = "board"
        self._apply_layout(self.size.width, self.size.height)
        self._show_state()

    def action_filter_tasks(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.push_screen(TaskFilterScreen(self._task_filter), self._apply_task_filter)

    def _apply_task_filter(self, value: str | None) -> None:
        if value is None:
            return
        self._task_filter = " ".join(value.casefold().split()) or None
        self._show_state()

    def action_toggle_sidebar(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self._sidebar_visible = not self.query_one("#sidebar").display
        self._apply_layout(self.size.width, self.size.height)

    def action_help(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.push_screen(HelpScreen())

    def action_attention_previous(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        team = self.query_one(TeamPanel)
        focused = self._current_panel()
        if focused is team:
            team.move(-1)
            return
        attention = self.query_one(AttentionPanel)
        if focused is attention:
            attention.move(-1)

    def action_attention_next(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        team = self.query_one(TeamPanel)
        focused = self._current_panel()
        if focused is team:
            team.move(1)
            return
        attention = self.query_one(AttentionPanel)
        if focused is attention:
            attention.move(1)

    def action_open_attention(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        team = self.query_one(TeamPanel)
        if self._current_panel() is team:
            agent = team.selected_agent()
            if agent is None:
                return
            card = next((card for card in self.reader.cards.values()
                         if card.agent == agent.name and card.column is not Column.DONE), None)
            item = AttentionItem(
                id=f"agent-focus:{agent.name}", agent=agent.name,
                task_id=card.id if card else None,
                reason=f"{agent.name} · {agent.status}" + (f" · {card.id}" if card else ""),
                created_at=datetime.now().astimezone(), pane_id=agent.pane_id,
                url=card.url if card else None,
                severity=Severity.URGENT if agent.status is Status.BLOCKED else Severity.INFO,
            )
            self.push_screen(FocusScreen(item))
            return
        item = self.query_one(AttentionPanel).selected_item()
        if item is None:
            return
        target = item.pane_id or item.agent
        if target is None:
            self.push_screen(FocusScreen(item))
            return
        from tomville.core.commands import run_command

        try:
            run_command(["herdr", "agent", "focus", target], self.project)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.notify(str(error), title="Could not open pane")

    def focus_task(self, card) -> None:
        """Open the inspector for a task selected from the office mini-board."""
        agent = self._agents_by_name().get(card.agent or "")
        status = agent.status.value if agent else ("unassigned" if not card.agent else "offline")
        item = AttentionItem(
            id=f"task-focus:{card.id}", agent=card.agent, task_id=card.id,
            reason=f"{card.id} · {card.title} · {status}",
            created_at=datetime.now().astimezone(), pane_id=agent.pane_id if agent else None,
            url=card.url or None,
            severity=Severity.URGENT if status == "blocked" else Severity.INFO,
        )
        self.push_screen(FocusScreen(item))

    def action_board_interval(self):
        if isinstance(self.screen, ModalScreen):
            return
        choices = (15, 30, 60, 120)
        current = self.reader.settings.check_seconds
        self.reader.settings.check_seconds = next((n for n in choices if n > current), choices[0])
        self.reader.board_wake.set()
        self.query_one(BoardPanel).border_title = "TASK SUMMARY"
        self.notify(f"Board check: {self.reader.settings.check_seconds} s")

    def load_snapshot(self, agents: list[Agent], cards: list[Card]) -> None:
        """Merge a reader snapshot without letting it replace a newer live status."""
        if self.live:
            self._set_connection_state("LIVE")
        status_changes = self._merge_snapshot_agents(agents)
        effective_agents = self._effective_agents_from(agents)
        self._sync_agent_presentation(effective_agents)
        self.world.load(effective_agents, cards)
        timeline_lines: list[Text] = []
        for event in status_changes:
            self.world.apply(event)
            timeline_lines.extend(self._record_timeline_event(event))
        if timeline_lines:
            self.query_one(TimelinePanel).add_entries(timeline_lines)
        self._show_attention()
        self._show_state()
        self._refresh_offices()

    def handle_event(self, event: Event) -> None:
        """Apply one event immediately for direct callers and focused interactions."""
        self._apply_event_batch([event])

    def queue_event(self, event: Event) -> None:
        """Collect live source events for one compact UI update."""
        self._set_connection_state("LIVE")
        self._pending_ui_events.append(event)
        if self._event_batch_timer is None:
            self._event_batch_timer = self.set_timer(UI_EVENT_BATCH_SECONDS, self._flush_ui_events)

    def _flush_ui_events(self) -> None:
        self._event_batch_timer = None
        if not self._pending_ui_events:
            return
        pending, self._pending_ui_events = self._pending_ui_events, []
        self._apply_event_batch(self._deduplicate_ui_events(pending))

    @staticmethod
    def _deduplicate_ui_events(events: list[Event]) -> list[Event]:
        """Drop exact duplicate status and message events within this batch."""
        last_status: dict[str, tuple[object, object]] = {}
        seen_messages: set[MessageSent] = set()
        result = []
        for event in events:
            if isinstance(event, AgentStatusChanged):
                key = (event.old, event.new)
                if last_status.get(event.name) == key:
                    continue
                last_status[event.name] = key
            elif isinstance(event, AgentAppeared):
                last_status.pop(event.agent.name, None)
            elif isinstance(event, AgentLeft):
                last_status.pop(event.name, None)
            elif isinstance(event, MessageSent):
                if event in seen_messages:
                    continue
                seen_messages.add(event)
            result.append(event)
        return result

    def _apply_event_batch(self, events: list[Event]) -> None:
        """Preserve timeline and attention ordering, then refresh the UI once."""
        events = [event for event in events if isinstance(event, (
            AgentAppeared, AgentStatusChanged, AgentLeft, CardChanged, CardRemoved,
            BoardOffline, BoardOnline, DocChanged, MessageSent, ReportedEvent,
        ))]
        if not events:
            return
        normalized_events: list[Event] = []
        for event in events:
            if isinstance(event, AgentAppeared):
                self.reader.agents[event.agent.pane_id] = event.agent
                self._set_agent_state(
                    event.agent.name,
                    event.agent.status,
                    "event",
                    event.agent.state_change_seq,
                )
            elif isinstance(event, AgentStatusChanged):
                old = self._set_agent_state(
                    event.name,
                    event.new,
                    "event",
                    event.state_change_seq,
                )
                event = replace(event, old=old)
                pane = next((pane for pane, agent in self.reader.agents.items() if agent.name == event.name), None)
                if pane is not None:
                    self.reader.agents[pane] = replace(self.reader.agents[pane], status=event.new)
            elif isinstance(event, AgentLeft):
                self._agent_state.pop(event.name, None)
                if event.pane_id:
                    self.reader.agents.pop(event.pane_id, None)
                else:
                    pane = next((pane for pane, agent in self.reader.agents.items() if agent.name == event.name), None)
                    if pane is not None:
                        self.reader.agents.pop(pane, None)
            normalized_events.append(event)
        events = normalized_events
        agent_or_task_events = (AgentAppeared, AgentStatusChanged, AgentLeft, CardChanged, CardRemoved)
        presentation_dirty = any(isinstance(event, agent_or_task_events) for event in events)
        panel_dirty = presentation_dirty or any(isinstance(event, (BoardOffline, BoardOnline)) for event in events)
        attention_dirty = presentation_dirty or any(isinstance(event, ReportedEvent) for event in events)
        office_dirty = presentation_dirty or any(isinstance(event, (MessageSent, DocChanged)) for event in events)
        if presentation_dirty:
            self._sync_agent_presentation(self._effective_agents().values())
        timeline_lines: list[Text] = []
        for event in events:
            timeline_lines.extend(self._record_timeline_event(event))
            self.world.apply(event)
        self.query_one(TimelinePanel).add_entries(timeline_lines)
        if attention_dirty:
            self._show_attention()
        if panel_dirty:
            self._show_state()
        if office_dirty:
            self._refresh_offices()

    def _refresh_offices(self) -> None:
        """Paint data changes immediately; the frame loop handles animation."""
        if isinstance(self.screen, ModalScreen):
            self._office_refresh_pending = True
            return
        for office in self.query(OfficeView):
            office.refresh()

    def _record_timeline_event(self, event: Event) -> list[Text]:
        """Persist one event and return its visible timeline rows.

        Snapshot recoveries call this same path as live events so their
        Timeline and Attention effects cannot drift from one another.
        """
        self._source_event_sequence += 1
        agent_categories = {
            name: pet.work_category
            for name, pet in self.world.pets.items()
            if pet.work_category is not WorkCategory.UNKNOWN
        }
        normalize_options = {"agent_categories": agent_categories} if agent_categories else {}
        record = normalize(
            event,
            self._agents_by_name(),
            getattr(self.reader.settings, "source", "github"),
            **normalize_options,
        )
        event_sequence = (
            event.state_change_seq if isinstance(event, AgentStatusChanged) else None
        )
        source_sequence = record.source_event_sequence
        if source_sequence is None:
            source_sequence = event_sequence
        if source_sequence is None:
            source_sequence = self._source_event_sequence
        else:
            self._source_event_sequence = max(self._source_event_sequence, source_sequence)
        record = replace(record, source_event_sequence=source_sequence)
        categorized = None
        if self.categorized_timeline is not None:
            categorized = categorize(
                record,
                event,
                self.category_scheme,
                getattr(self.reader.board, "categories", {}),
                {
                    name: spec.work_category
                    for name, spec in self.reader.settings.agents.items()
                    if spec.work_category is not None
                },
            )
            self.categorized_timeline.append(categorized)
        else:
            self.timeline.append(record)
        resolved = self._apply_attention_record(record)
        lines = [timeline_line(
            record, self.world.agent_colors,
            categorized.category if categorized is not None else None,
        )]
        if resolved and record.type is not TimelineType.RESOLVED:
            for item in resolved:
                resolution = resolution_record(item, record)
                if categorized is not None:
                    self.categorized_timeline.append(
                        CategorizedEvent(resolution, categorized.category, categorized.inferred),
                    )
                else:
                    self.timeline.append(resolution)
                self._apply_attention_record(resolution)
                lines.append(timeline_line(
                    resolution, self.world.agent_colors,
                    categorized.category if categorized is not None else None,
                ))
        return lines

    def _set_agent_state(
        self,
        name: str,
        status: Status,
        source: str,
        source_sequence: int | None = None,
    ) -> Status:
        """Record the newest UI status and return the previously effective status."""
        previous = self._agent_state.get(name)
        self._agent_status_sequence += 1
        self._agent_state[name] = AgentState(
            status=status,
            status_sequence=self._agent_status_sequence,
            source=source,
            updated_at=time.monotonic(),
            source_sequence=source_sequence,
        )
        return previous.status if previous is not None else status

    def _merge_snapshot_agents(self, agents: list[Agent]) -> list[AgentStatusChanged]:
        """Merge snapshots only when their source ordering proves they are newer."""
        changes: list[AgentStatusChanged] = []
        for agent in agents:
            previous = self._agent_state.get(agent.name)
            incoming_sequence = agent.state_change_seq
            if previous is not None and previous.source == "event" and (
                incoming_sequence is None
                or previous.source_sequence is None
                or incoming_sequence <= previous.source_sequence
            ):
                # An unsequenced snapshot cannot prove that it follows a live
                # event; retain the live status until an ordered recovery does.
                continue
            if (
                previous is not None
                and incoming_sequence is not None
                and previous.source_sequence is not None
                and incoming_sequence <= previous.source_sequence
            ):
                continue
            old = self._set_agent_state(
                agent.name, agent.status, "snapshot", incoming_sequence,
            )
            if previous is not None and old is not agent.status:
                changes.append(AgentStatusChanged(
                    agent.name, old, agent.status, incoming_sequence,
                ))
        return changes

    def _effective_agents_from(self, agents: list[Agent]) -> list[Agent]:
        """Overlay event-authoritative statuses on reader metadata."""
        return [replace(agent, status=self._agent_state.get(agent.name, AgentState(
            agent.status, 0, "snapshot", 0.0,
        )).status) for agent in agents]

    def _effective_agents(self) -> dict[str, Agent]:
        """Return the current effective agents keyed by pane, not raw snapshots."""
        return {
            pane: replace(agent, status=self._agent_state.get(agent.name, AgentState(
                agent.status, 0, "snapshot", 0.0,
            )).status)
            for pane, agent in self.reader.agents.items()
        }

    def _apply_attention_record(self, record: TimelineEvent) -> list[AttentionItem]:
        """Apply only explicit human-work records to the app's Attention panel."""
        if record.needs_user_action or record.type in ACTIONABLE_TIMELINE_TYPES | ATTENTION_RESOLUTION_TYPES:
            return self.attention_rules.apply(record)
        return []
    def _show_attention(self) -> None:
        agents = self._agents_by_name()
        cards_by_agent: dict[str, list] = {}
        for card in self.reader.cards.values():
            if card.agent and card.column is not Column.DONE:
                cards_by_agent.setdefault(card.agent, []).append(card)

        items: list[AttentionItem] = []
        for item in self.attention_rules.ordered():
            if item.agent and item.task_id is None and item.agent not in agents and cards_by_agent.get(item.agent):
                card = cards_by_agent[item.agent][0]
                item = replace(item, task_id=card.id, reason=f"{item.agent} offline while assigned {card.id}")
            items.append(item)

        items.sort(key=lambda item: (-AttentionRules.PRIORITY[item.severity], item.created_at, item.id))
        self._active_attention_count = len(items)
        self.world.set_attention(items)
        self.query_one(AttentionPanel).set_items(items)

    def _agents_by_name(self) -> dict[str, Agent]:
        return {agent.name: agent for agent in self._effective_agents().values()}

    def _show_state(self) -> None:
        colors = self.world.agent_colors
        categories = self.world.agent_categories
        self.query_one(TeamPanel).set_agents(
            self._effective_agents(), colors, categories, self.world.pets,
            self.reader.cards.values(), attention_count=self._active_attention_count,
        )
        board = self.query_one(BoardPanel)
        text = Text(no_wrap=True)
        cards = sorted(self.reader.cards.values(), key=lambda card: (len(card.id), card.id))
        agents_by_name = self._agents_by_name()
        matching_cards = cards
        if self._task_filter:
            matching_cards = [
                card for card in cards
                if self._task_filter in " ".join((
                    card.id, card.title, card.agent or "", card.column.value,
                    agents_by_name[card.agent].status.value if card.agent in agents_by_name else "",
                )).casefold()
            ]
        blocked_tasks = [
            card for card in matching_cards
            if card.column is not Column.DONE
            and card.agent in agents_by_name
            and agents_by_name[card.agent].status is Status.BLOCKED
        ]
        review_tasks = [card for card in matching_cards if card.column is Column.REVIEW]
        next_review_task = next(
            (card for card in review_tasks if not blocked_tasks or card.id != blocked_tasks[0].id),
            None,
        )
        filter_label = f" · {self._task_filter}" if self._task_filter else ""
        column_label = f" · {self._board_column_filter.value.title()}" if self._board_column_filter else ""
        if self.workspace_mode == "board":
            board.border_title = f"FULL BOARD{column_label}{filter_label}"
            selectable_tasks = [
                card for card in matching_cards
                if self._board_column_filter is None or card.column is self._board_column_filter
            ]
        else:
            board.border_title = f"TASK SUMMARY{filter_label}"
            if self._task_filter:
                selectable_tasks = matching_cards[:3]
            else:
                # Overview stays bounded: show one representative card per
                # column, with an explicit overflow action for the full list.
                selectable_tasks = [
                    card for column in Column
                    if (card := next((item for item in cards if item.column is column), None)) is not None
                ]
        board.set_summary_tasks(selectable_tasks)
        click_rows: list[Card | BoardOverflowTarget | None] = []

        status_styles = {
            "todo": "cyan", "doing": "blue", "review": "magenta",
            "done": "dim", "blocked": "bold red",
        }

        def append_card(card: Card, *, task_status: str) -> None:
            selected = board.selected_task_id == card.id
            prefix = f"{'›' if selected else ' '} {card.id}  "
            title_width = max(1, board.content_region.width - cell_len(prefix))
            title = _fit_single_line(card.title, title_width)
            text.append(prefix, style="bold #F5C451" if selected else "dim")
            text.append(title + "\n", style="bold" if selected else "#D8DEE9")
            click_rows.append(card)
            text.append(f"  {card.agent or 'unassigned'} · ")
            text.append(task_status.upper() + "\n", style=status_styles.get(task_status, "dim"))
            click_rows.append(card)
            if self.workspace_mode == "board":
                owner = card.agent or "unassigned"
                category = card.work_category or categories.get(owner)
                if category:
                    text.append(f"  Category · {category.value}\n", style="dim")
                    click_rows.append(card)

        if self.workspace_mode == "board":
            filtered_columns = (self._board_column_filter,) if self._board_column_filter else (
                Column.TODO, Column.DOING, Column.REVIEW, Column.DONE,
            )
            for column in filtered_columns:
                group = [card for card in selectable_tasks if card.column is column]
                text.append(f"{column.value.upper()} · {len(group)}\n", style=status_styles[column.value])
                click_rows.append(None)
                for card in group:
                    agent = agents_by_name.get(card.agent or "")
                    task_status = "blocked" if agent and agent.status is Status.BLOCKED else column.value
                    append_card(card, task_status=task_status)
        else:
            counts = {column: sum(card.column is column for card in cards) for column in Column}
            blocked_count = sum(
                card.column is not Column.DONE
                and card.agent in agents_by_name
                and agents_by_name[card.agent].status is Status.BLOCKED
                for card in cards
            )
            active_count = counts[Column.DOING] + counts[Column.REVIEW]
            text.append(f"Total {len(cards)} · Active {active_count} · Blocked {blocked_count}\n")
            for row_columns in ((Column.TODO, Column.DOING), (Column.REVIEW, Column.DONE)):
                for index, column in enumerate(row_columns):
                    if index:
                        text.append(" · ")
                    text.append(column.value.upper(), style=status_styles[column.value])
                    text.append(f" {counts[column]}")
                text.append("\n")
            if self._task_filter:
                text.append(f"MATCHES {len(matching_cards)} · {self._task_filter}\n", style="bold")
                for card in selectable_tasks:
                    agent = agents_by_name.get(card.agent or "")
                    task_status = "blocked" if agent and agent.status is Status.BLOCKED else card.column.value
                    append_card(card, task_status=task_status)
                if len(matching_cards) > len(selectable_tasks):
                    text.append(f"+{len(matching_cards) - len(selectable_tasks)} more · b Board\n", style="dim")
                if not matching_cards:
                    text.append("No matching tasks\n", style="dim")
            else:
                for column in Column:
                    group = [card for card in cards if card.column is column]
                    if not group:
                        continue
                    text.append(f"{column.value.upper()} · {len(group)}\n", style=status_styles[column.value])
                    card = group[0]
                    agent = agents_by_name.get(card.agent or "")
                    task_status = "blocked" if agent and agent.status is Status.BLOCKED else column.value
                    append_card(card, task_status=task_status)
                    if len(group) > 1:
                        text.append(f"+{len(group) - 1} more\n", style="dim")
                        click_rows.append(BoardOverflowTarget(column))
                if not cards:
                    text.append("No tasks on the board\n", style="dim")
            text.append("↑↓ Select · ↵ Inspect · b Board · / Filter", style="dim")
            click_rows.append(None)
        if self.reader.offline_since:
            text = Text(f"Board offline since {self.reader.offline_since:%H:%M:%S} UTC\n", no_wrap=True) + text
            click_rows.insert(0, None)
        board.set_summary_tasks(selectable_tasks)
        board.set_click_rows(click_rows)
        board.update(text)

    def _sync_agent_presentation(self, agents=None) -> None:
        """Share one persistent color/category map across the office and panels."""
        configured = getattr(self.settings, "agents", {}) or {}
        names = set(configured)
        names.update(agent.name for agent in (agents if agents is not None else self.reader.agents.values()))
        configured_colors = {name: spec.color for name, spec in configured.items() if getattr(spec, "color", "")}
        configured_colors.update({
            name: color for name, color in self.world.agent_colors.items()
            if name in names and name not in configured_colors
        })
        categories = {
            name: category
            for name, spec in configured.items()
            if (category := parse_work_category(getattr(spec, "work_category", None))) is not None
        }
        self.world.set_agent_presentation(agent_color_map(names, configured_colors), categories)
