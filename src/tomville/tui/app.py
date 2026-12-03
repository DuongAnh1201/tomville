"""The Tomville app: office floor, Attention, Team, Board, Timeline, and key bar."""

from __future__ import annotations

import re
import subprocess
import time
import webbrowser
from pathlib import Path
from datetime import datetime
from rich.text import Text

from tomville.core import docs
from tomville.core.events import EventReader
from tomville.core.models import AgentAppeared, AgentLeft, AgentStatusChanged, AttentionItem, CardChanged, CardRemoved, BoardOffline, BoardOnline, DocChanged, MessageSent, ReportedEvent, Column, Event, WorkCategory
from tomville.core.presentation import agent_color_map
from tomville.core.settings import load_settings
from tomville.core.timeline import AttentionRules, TimelineStore, normalize, resolution_record

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, RichLog, Static

from tomville.core.sprites import Sprites
from tomville.core.world import World
from tomville.tui.office import OfficeView

# Terminal cells are roughly twice as tall as they are wide.
MIN_OFFICE_WIDTH = 30
MIN_OFFICE_HEIGHT = 10
MIN_SIDEBAR_HEIGHT = 18  # Attention 4 + Team 5 + Board 3 + Timeline 6 (including borders)

FPS_CHOICES = (5, 10, 15, 30, 60)
DEFAULT_FPS = 30
MAX_DT = 0.5  # a stalled frame never makes pets jump across the office
# Rendering every cell is the expensive part of the office. These caps keep
# the Textual event loop free for input on high-resolution terminals.
LARGE_OFFICE_CELLS = 8_000
HUGE_OFFICE_CELLS = 20_000
MAX_LARGE_RENDER_FPS = 30
# Very large terminals still need headroom for pointer and keyboard events.
# 20 fps is substantially smoother while avoiding the input starvation that a
# full 60 fps redraw causes at this size.
MAX_HUGE_RENDER_FPS = 20
# Textual ships these two themes. The green-screen option keeps the dark base
# until Tomville owns a dedicated palette, rather than requesting a missing
# Textual theme and crashing the running workspace.
TEXTUAL_THEMES = {"night": "textual-dark", "game-boy": "textual-light", "green-screen": "textual-dark"}


class MenuScreen(ModalScreen):
    """A compact btop-inspired command menu for the workspace."""

    CSS = """
    MenuScreen { align: center middle; background: $background 78%; }
    #menu-dialog { width: 52; height: auto; border: thick $accent; background: $surface; padding: 1 3; }
    #menu-title { content-align: center middle; color: $accent; text-style: bold; }
    #menu-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("up", "previous", show=False), Binding("down", "next", show=False),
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
    BINDINGS = [Binding("up", "previous", show=False), Binding("down", "next", show=False),
                Binding("left", "decrease", show=False), Binding("right", "increase", show=False),
                Binding("tab", "next_tab", show=False), Binding("shift+tab", "previous_tab", show=False),
                Binding("r", "refresh", show=False), Binding("escape", "close", show=False)]
    tabs = ("General", "Display", "Workspace")
    field_groups = (
        (("Theme", "theme", ("night", "game-boy", "green-screen")),
         ("Layout", "layout", ("auto", "landscape", "portrait"))),
        (("Sprite style", "style", ("emoji", "ascii", "blocks")),
         ("Frame rate", "fps", FPS_CHOICES)),
        (("Board refresh", "board", (15, 30, 60, 120)),),
    )
    descriptions = {
        "theme": "Choose the terminal colour treatment for this Tomville preview.",
        "layout": "Auto follows terminal size. Landscape keeps the office beside the activity panels.",
        "style": "Choose agent presentation. Blocks uses coloured pixel agents with role labels.",
        "fps": "Controls Office animation smoothness. Higher values use more terminal rendering work.",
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
        defaults = {"theme": "night", "layout": "auto", "style": "emoji"}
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
            self.app._start_timer()
        elif key == "board":
            self.app.reader.settings.check_seconds = value
            self.app.reader.board_wake.set()
            self.app.query_one(BoardPanel).border_title = f"Board · {value:g} s"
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


class HelpScreen(ModalScreen):
    """In-app shortcut reference, modelled after btop's concise help overlay."""

    CSS = """
    HelpScreen { align: center middle; background: $background 78%; }
    #help-dialog { width: 96; height: auto; max-width: 95%; border: round $accent; background: $surface; padding: 0 2; }
    #help-items { height: auto; min-height: 16; }
    #help-keys { width: 22; min-width: 18; padding: 0 1; color: $accent; content-align: right top; }
    #help-descriptions { width: 1fr; padding: 0 2; }
    #help-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("question_mark", "close", show=False)]
    rows = (("Mouse 1", "Click the Menu button and choose an action."),
            ("m", "Open or close the workspace menu."),
            ("F2, o", "Open Options from the workspace."),
            ("F1, h, ?", "Open this help reference."),
            ("Esc", "Return to the previous overlay or workspace."),
            ("↑, ↓", "Move selection in menus and Needs Attention."),
            ("Enter", "Open the selected menu item or attention target."),
            ("←, →", "Change the selected Option value."),
            ("Tab", "Move to the next Options category."),
            ("r", "Refresh board data from Options."),
            ("t", "Show or hide the workspace sidebar."),
            ("g", "Cycle the board refresh interval."),
            ("f", "Cycle Office animation frame rate."),
            ("s", "Cycle agent sprite style."),
            ("q", "Quit Tomville from the workspace."))

    def compose(self) -> ComposeResult:
        keys = Text("Key:\n", style="bold")
        descriptions = Text("Description:\n", style="bold")
        for index, (key, description) in enumerate(self.rows):
            keys.append(key, style="bold")
            keys.append("\n" if index < len(self.rows) - 1 else "")
            descriptions.append(description + ("\n" if index < len(self.rows) - 1 else ""))
        with Vertical(id="help-dialog"):
            with Horizontal(id="help-items"):
                yield Static(keys, id="help-keys")
                yield Static(descriptions, id="help-descriptions")
            yield Static("Esc or ? returns to the menu · Tomville workspace reference", id="help-hint")

    def on_mount(self) -> None:
        self.query_one("#help-dialog", Vertical).border_title = "help"

    def action_close(self) -> None:
        self.dismiss()


class TeamPanel(Static):
    DEFAULT_CSS = """
    TeamPanel { height: 1fr; min-height: 5; max-height: 8; border: round $secondary; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "Team"
        self.update("No agents yet")

    def set_agents(self, agents, colors, categories, pets=None, cards=()) -> None:
        if not agents:
            self.update("No agents yet")
            return
        text = Text()
        for index, agent in enumerate(agents.values()):
            if index:
                text.append("\n")
            text.append(agent.name, style=colors.get(agent.name, "#F59E0B"))
            text.append(f"  {agent.kind}  ")
            pet = (pets or {}).get(agent.name)
            category = pet.work_category if pet else categories.get(agent.name, WorkCategory.UNKNOWN)
            text.append(category.value, style="dim")
            text.append(f"  ·  {agent.status}", style="bold red" if agent.status.value == "blocked" else "dim")
            assigned = [card.id for card in cards if card.agent == agent.name and card.column is not Column.DONE]
            workspace = agent.workspace_id or (Path(agent.cwd).name if agent.cwd else "")
            if assigned or workspace:
                text.append("\n  " + (", ".join(assigned) if assigned else "no active task"), style="dim")
                if workspace:
                    text.append(f"  ·  {workspace}", style="dim")
        self.update(text)


class BoardPanel(VerticalScroll):
    DEFAULT_CSS = """
    BoardPanel { height: 1fr; min-height: 3; max-height: 15; overflow-y: auto; border: round $secondary; padding: 0 1; }
    """

    def compose(self) -> ComposeResult:
        yield Static("No cards yet")

    def on_mount(self):
        self.border_title = "Board"

    def update(self, content) -> None:
        self.query_one(Static).update(content)


class EventsPanel(RichLog):
    DEFAULT_CSS = """
    EventsPanel { height: 1fr; min-height: 6; border: round $secondary; }
    """

    def on_mount(self) -> None:
        self.border_title = "Timeline"


class AttentionPanel(Static):
    DEFAULT_CSS = """
    AttentionPanel { height: auto; min-height: 4; max-height: 10; border: round $warning; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "Needs Attention"
        self.items: list[AttentionItem] = []
        self.selected = 0
        self.render_items()

    def set_items(self, items: list[AttentionItem]) -> None:
        self.items = items
        self.selected = min(self.selected, max(0, len(items) - 1))
        self.render_items()

    def move(self, step: int) -> None:
        if self.items:
            self.selected = (self.selected + step) % len(self.items)
            self.render_items()

    def selected_item(self) -> AttentionItem | None:
        return self.items[self.selected] if self.items else None

    def render_items(self) -> None:
        if not self.items:
            self.update("Nothing needs attention")
            return
        text = Text()
        for index, item in enumerate(self.items):
            marker = "› " if index == self.selected else "  "
            target = item.task_id or item.agent or "event"
            line = f"{marker}{item.severity.value.upper()} · {target}: {item.reason}"
            text.append(line + ("\n" if index < len(self.items) - 1 else ""), style="bold reverse" if index == self.selected else "")
        self.update(text)


# Keep the widget's established name for callers while presenting it as the timeline.
TimelinePanel = EventsPanel


def timeline_line(record, colors: dict[str, str]) -> Text:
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
    text.append(f"  ·  {record.work_category.value}", style="dim")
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
    """A header control that opens its menu on the first mouse press.

    Some terminal mouse integrations focus a normal Button on the first click
    and dispatch its pressed action only after another click. The header menu
    should behave like a menu bar: open as soon as it is pressed.
    """

    # The workspace-wide Enter binding must remain available as soon as the
    # office opens. Header controls are pointer controls, not tab stops.
    can_focus = False

    def on_mouse_down(self, event) -> None:
        if event.button == 1:
            self.app.action_menu()
            event.stop()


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
    #command-bar Button { width: auto; min-width: 0; height: 1; padding: 0 1; border: none; }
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
    """

    BINDINGS = [
        Binding("m", "menu", "Menu"),
        Binding("t", "toggle_sidebar", "Sidebar"),
        Binding("g", "board_interval", "Board interval"),
        Binding("up", "attention_previous", "Previous attention", show=False),
        Binding("down", "attention_next", "Next attention", show=False),
        Binding("enter", "open_attention", "Open attention"),
        Binding("q", "quit", "Quit"),
        Binding("f", "cycle_fps", "FPS"),
        Binding("s", "cycle_style", "Style"),
        Binding("question_mark", "help", "Help", key_display="?"),
    ]

    def __init__(
        self,
        project: Path | None = None,
        ville: str = "Tomville",
        settings=None,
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
        self.attention_rules = AttentionRules()
        self.live = live
        self.world = make_world(self.settings, lead)
        self._sync_agent_presentation()
        self.sprites = sprites or Sprites.from_settings(self.settings)
        self.fps = fps if fps is not None else getattr(self.settings, "fps", DEFAULT_FPS)
        self._sidebar_visible: bool | None = None  # None follows available space
        self._frame_timer = None
        self._last_frame = time.monotonic()

    def compose(self) -> ComposeResult:
        with Horizontal(id="office-header"):
            yield Static("Tomville", id="office-title")
            yield MenuButton("Menu", id="office-options", tooltip="Open the workspace menu")
        with Container(id="main"):
            yield OfficeView(self.world, self.sprites)
            with Vertical(id="sidebar"):
                yield AttentionPanel()
                yield TeamPanel()
                yield BoardPanel()
                yield TimelinePanel()
        with Horizontal(id="command-bar"):
            yield CommandButton("m Menu", id="command-menu")
            yield CommandButton("t Sidebar", id="command-sidebar")
            yield CommandButton("g Board interval", id="command-board")
            yield CommandButton("↵ Open attention", id="command-attention")
            yield CommandButton("q Quit", id="command-quit")
            yield CommandButton("f FPS", id="command-fps")
            yield CommandButton("s Style", id="command-style")
            yield CommandButton("? Help", id="command-help")

    def on_mount(self) -> None:
        try:
            branch = subprocess.run(["git", "-C", str(self.project), "branch", "--show-current"], capture_output=True, text=True, timeout=3).stdout.strip() or "detached"
        except (OSError, subprocess.SubprocessError):
            branch = "unknown branch"
        self.title = f"{self.ville} · {self.project.name} · {branch}"
        self.query_one("#office-title", Static).update(self.title)
        self._apply_layout(self.size.width, self.size.height)
        records = self.timeline.read()
        self.attention_rules.restore(records)
        timeline = self.query_one(TimelinePanel)
        for record in records:
            timeline.write(timeline_line(record, self.world.agent_colors))
        if not records:
            timeline.write("Office open. Waiting for agents…")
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
            self.run_worker(self.reader.run(self.handle_event), name="live-data")

    def _effective_fps(self, width: int, height: int) -> int:
        """Return a responsive render rate for the current terminal area."""
        cells = max(0, width) * max(0, height)
        if cells >= HUGE_OFFICE_CELLS:
            return min(self.fps, MAX_HUGE_RENDER_FPS)
        if cells >= LARGE_OFFICE_CELLS:
            return min(self.fps, MAX_LARGE_RENDER_FPS)
        return self.fps

    def _start_timer(self) -> int:
        if self._frame_timer is not None:
            self._frame_timer.stop()
        self._last_frame = time.monotonic()
        offices = list(self.query(OfficeView))
        office = offices[0] if offices else None
        render_fps = self._effective_fps(office.size.width, office.size.height) if office else self.fps
        self._frame_timer = self.set_interval(1 / render_fps, self._frame)
        return render_fps

    def _frame(self) -> None:
        # Modal menus do not need the animated office behind them. Avoiding
        # those full-screen refreshes keeps menu selection responsive on a
        # busy workspace or a smaller terminal.
        if not self._screen_stack:
            return
        if isinstance(self.screen, ModalScreen):
            self._last_frame = time.monotonic()
            return
        now = time.monotonic()
        self.world.tick(min(now - self._last_frame, MAX_DT))
        self._last_frame = now
        self._flush_notes()
        for view in self.query(OfficeView):  # none left while the app shuts down
            render_fps = self._effective_fps(view.size.width, view.size.height)
            if view.needs_refresh(render_fps):
                view.refresh()

    def _flush_notes(self) -> None:
        for note in self.sprites.take_notes():
            for log in self.query(TimelinePanel):
                log.write(note)

    def action_cycle_style(self) -> None:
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
            "command-style": self.action_cycle_style,
            "command-help": self.action_help,
        }
        command = commands.get(event.button.id)
        if command is not None:
            event.stop()
            command()

    def on_unmount(self) -> None:
        if self._frame_timer is not None:
            self._frame_timer.stop()

    def action_cycle_fps(self) -> None:
        i = FPS_CHOICES.index(self.fps) if self.fps in FPS_CHOICES else -1
        self.fps = FPS_CHOICES[(i + 1) % len(FPS_CHOICES)]
        render_fps = self._start_timer()
        detail = f"{self.fps} fps" if render_fps == self.fps else f"{self.fps} fps · rendering at {render_fps} fps"
        self.notify(detail, title="Frame rate", timeout=2)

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
        self._start_timer()

    def _apply_layout(self, width: int, height: int) -> None:
        layout = getattr(self.settings, "layout", "auto")
        portrait = layout == "portrait" or (layout == "auto" and height * 2 > width)
        main = self.query_one("#main")
        sidebar = self.query_one("#sidebar")
        main.set_class(portrait, "portrait")
        available_height = max(0, height - 2)  # Header and Footer
        sidebar_width = max(24, min(36, width // 4))
        sidebar_height = available_height // 3 if portrait else available_height
        fits = (width >= MIN_OFFICE_WIDTH and
                sidebar_height >= MIN_SIDEBAR_HEIGHT and
                (available_height - sidebar_height >= MIN_OFFICE_HEIGHT if portrait
                 else width - sidebar_width >= MIN_OFFICE_WIDTH))
        visible = fits if self._sidebar_visible is None else self._sidebar_visible
        # Explicitly revealing panels on a tiny screen overlays them, preserving
        # the office's minimum size. Press t again to return to the office.
        overlay = visible and not fits
        main.set_class(overlay, "sidebar-overlay")
        sidebar.styles.offset = (max(0, width - sidebar_width), 0) if overlay else (0, 0)
        sidebar.display = visible
        sidebar.styles.width = sidebar_width if not portrait or overlay else width
        sidebar.styles.height = available_height if overlay or not portrait else sidebar_height

    def action_toggle_sidebar(self) -> None:
        self._sidebar_visible = not self.query_one("#sidebar").display
        self._apply_layout(self.size.width, self.size.height)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_attention_previous(self) -> None:
        self.query_one(AttentionPanel).move(-1)

    def action_attention_next(self) -> None:
        self.query_one(AttentionPanel).move(1)

    def action_open_attention(self) -> None:
        item = self.query_one(AttentionPanel).selected_item()
        if item is None:
            return
        if item.url:
            webbrowser.open(item.url)
            return
        target = item.pane_id or item.agent
        if not target:
            self.notify("This attention item has no pane or task link", title="Needs Attention")
            return
        try:
            from tomville.core.commands import run_command
            run_command(["herdr", "agent", "focus", target], self.project)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.notify(str(error), title="Could not open pane")

    def action_board_interval(self):
        choices = (15, 30, 60, 120)
        current = self.reader.settings.check_seconds
        self.reader.settings.check_seconds = next((n for n in choices if n > current), choices[0])
        self.reader.board_wake.set()
        self.query_one(BoardPanel).border_title = f"Board · {self.reader.settings.check_seconds:g} s"
        self.notify(f"Board check: {self.reader.settings.check_seconds} s")

    def load_snapshot(self, agents, cards) -> None:
        """The reader's first state: pets and cards appear in place, with no handovers."""
        self._sync_agent_presentation(agents)
        self.world.load(agents, cards)
        self._show_state()
        self._refresh_offices()

    def handle_event(self, event: Event) -> None:
        """Every event from the reader: the world moves pets, the panels show it."""
        if isinstance(event, AgentAppeared):
            message = f"{event.agent.name} appeared ({event.agent.status})"
        elif isinstance(event, AgentStatusChanged):
            message = f"{event.name} became {event.new}"
        elif isinstance(event, AgentLeft):
            message = f"{event.name} left"
        elif isinstance(event, CardChanged):
            message = f"{event.card.id} → {event.card.column}" + (f" ({event.card.agent})" if event.card.agent else "")
        elif isinstance(event, CardRemoved):
            message = f"{event.id} removed"
        elif isinstance(event, BoardOffline):
            message = f"Board offline since {event.since:%H:%M:%S}"
        elif isinstance(event, BoardOnline):
            message = "Board online"
        elif isinstance(event, DocChanged):
            message = f"{docs.event_text(dict(who=event.who, path=event.path, op=event.op, section=event.section))}"
        elif isinstance(event, MessageSent):
            m = event.message
            text = re.sub(r"<[^>]+>", "", m.text).strip().replace("\n", " ") if m.via.startswith("telegram") else m.text
            message = f"{'📱 ' if m.via.startswith('telegram') else ''}{m.sender or '?'} → {m.to}: {text}"
        elif isinstance(event, ReportedEvent):
            message = event.message
        else:
            return
        current_agents = list(self.reader.agents.values())
        if isinstance(event, AgentAppeared) and all(agent.name != event.agent.name for agent in current_agents):
            current_agents.append(event.agent)
        self._sync_agent_presentation(current_agents)
        agent_categories = {
            name: pet.work_category
            for name, pet in self.world.pets.items()
            if pet.work_category is not WorkCategory.UNKNOWN
        }
        record = normalize(
            event,
            self.reader.agents,
            getattr(self.reader.settings, "source", "github"),
            agent_categories=agent_categories,
        )
        self.timeline.append(record)
        resolved = self.attention_rules.apply(record)
        timeline = self.query_one(TimelinePanel)
        timeline.write(timeline_line(record, self.world.agent_colors))
        if resolved and record.type.value != "resolved":
            for item in resolved:
                resolution = resolution_record(item, record)
                self.timeline.append(resolution)
                self.attention_rules.apply(resolution)
                timeline.write(timeline_line(resolution, self.world.agent_colors))
        self.world.apply(event)
        self._sync_agent_presentation()
        self._show_attention()
        self._show_state()
        self._refresh_offices()

    def _refresh_offices(self) -> None:
        """Paint data changes immediately; the frame loop handles animation."""
        for office in self.query(OfficeView):
            office.refresh()

    def _show_attention(self) -> None:
        items = self.attention_rules.ordered()
        self.world.set_attention(items)
        self.query_one(AttentionPanel).set_items(items)

    def _show_state(self) -> None:
        colors = self.world.agent_colors
        categories = self.world.agent_categories
        self.query_one(TeamPanel).set_agents(self.reader.agents, colors, categories, self.world.pets, self.reader.cards.values())
        board = self.query_one(BoardPanel)
        board.border_title = f"Board · {self.reader.settings.check_seconds:g} s"
        text = Text()
        cards = sorted(self.reader.cards.values(), key=lambda c: list(Column).index(c.column))
        for index, card in enumerate(cards):
            if index:
                text.append("\n\n")
            text.append(f"{card.id}  {card.title}\n", style="bold")
            text.append(f"{card.column.value.upper():<6}", style="bold cyan")
            if card.agent:
                text.append("  ·  ")
                text.append(card.agent, style=colors.get(card.agent, "#F59E0B"))
            category = card.work_category or categories.get(card.agent or "", WorkCategory.UNKNOWN)
            text.append(f"  ·  {category.value}", style="dim")
            agent = self.reader.agents.get(card.agent or "")
            status = agent.status.value if agent else ("unassigned" if not card.agent else "offline")
            text.append(f"  ·  {status}", style="bold red" if status == "blocked" else "dim")
        if not cards:
            text = Text("No cards yet")
        if self.reader.offline_since:
            text = Text(f"offline since {self.reader.offline_since:%H:%M:%S} UTC\n") + text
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
            name: spec.work_category
            for name, spec in configured.items()
            if getattr(spec, "work_category", None) is not None
        }
        self.world.set_agent_presentation(agent_color_map(names, configured_colors), categories)
