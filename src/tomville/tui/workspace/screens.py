"""Modal screens of the workspace UI (#202, from #125 by IamDavidLe): menu, options, help,
task filter, render diagnostics and the agent/task inspector.

Options change this run only; `tmv config set` saves a setting.
"""
from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from tomville.core.models import AttentionItem
from tomville.tui.office import OfficeView
from tomville.tui.workspace.panels import fit_line

if TYPE_CHECKING:
    from tomville.tui.workspace.app import WorkspaceApp

BOARD_CHOICES = (15, 30, 60, 120)


class WorkspaceModal(ModalScreen[None]):
    """A modal over the workspace. The office behind it stops animating while it is open."""

    @property
    def workspace(self) -> WorkspaceApp:
        return self.app  # type: ignore[return-value]

    def action_close(self) -> None:
        self.dismiss()


class MenuScreen(WorkspaceModal):
    """The workspace menu: Options, Office UI, Help, Quit."""

    CSS = """
    MenuScreen { align: center middle; background: $background 78%; }
    #menu-dialog { width: 52; height: auto; border: thick $accent; background: $surface; padding: 1 3; }
    #menu-title { content-align: center middle; color: $accent; text-style: bold; }
    #menu-subtitle, #menu-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("up", "previous", show=False, priority=True), Binding("down", "next", show=False, priority=True),
                Binding("enter", "select", show=False), Binding("escape", "close", show=False),
                Binding("m", "close", show=False)]
    choices = ("Options", "Office UI", "Help", "Quit")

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
            chosen = index == self.selected
            text.append(("› " if chosen else "  ") + choice, style="bold reverse" if chosen else "")
            if index < len(self.choices) - 1:
                text.append("\n")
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
        elif choice == "Office UI":
            self.workspace.action_choose_ui()  # over the menu: Esc comes back here
        elif choice == "Help":
            self.app.push_screen(HelpScreen())
        else:
            self.app.exit()


class TaskFilterScreen(ModalScreen[str | None]):
    """Filter the Task Summary and the full board by id, title, agent or status."""

    CSS = """
    TaskFilterScreen { align: center middle; background: $background 78%; }
    #task-filter-dialog { width: 64; height: auto; max-width: 95%; border: round $accent; background: $surface; padding: 1 2; }
    #task-filter-hint { height: 1; color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False)]

    def __init__(self, current: str | None = None) -> None:
        super().__init__()
        self.current = current or ""

    def compose(self) -> ComposeResult:
        with Vertical(id="task-filter-dialog"):
            yield Static("Filter tasks by id, title, agent or status")
            yield Input(value=self.current, placeholder="Type to filter · Enter apply · Esc cancel", id="task-filter")
            yield Static("Leave empty to clear the filter", id="task-filter-hint")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_close(self) -> None:
        self.dismiss(None)


Field = tuple[str, str, tuple[str | int, ...]]  # label, key, values


class OptionsScreen(WorkspaceModal):
    """Preferences for this run, in tabs. `tmv config set` saves them."""

    CSS = """
    OptionsScreen { align: center middle; background: $background 78%; }
    #options-dialog { width: 94; height: auto; max-width: 95%; border: round $accent; background: $surface; padding: 0 1; }
    #options-tabs { height: 1; color: $text-muted; content-align: center middle; }
    #options-body { height: auto; min-height: 10; }
    #options-items { width: 38; min-width: 32; border-right: solid $accent; padding: 0 1; }
    #options-detail { width: 1fr; padding: 0 2; color: $text-muted; }
    #options-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("up", "previous", show=False, priority=True), Binding("down", "next", show=False, priority=True),
                Binding("left", "decrease", show=False), Binding("right", "increase", show=False),
                Binding("tab", "next_tab", show=False, priority=True),
                Binding("shift+tab", "previous_tab", show=False, priority=True),
                Binding("r", "refresh", show=False), Binding("escape", "close", show=False)]
    tabs = ("General", "Display", "Workspace")
    descriptions = {
        "theme": "The colour theme of this office.",
        "layout": "Auto follows the terminal's shape. Landscape keeps the office beside the panels.",
        "style": "How the pets are drawn: emoji, ascii or blocks.",
        "fps": "How smoothly the office animates. Higher values cost more CPU; big offices are capped.",
        "diagnostics": "Open the live render panel: frame rate, render cost and canvas size.",
        "board": "How often Tomville checks the board. Press R to check now.",
    }

    def __init__(self) -> None:
        super().__init__()
        self.tab = 0
        self.selected = 0

    @property
    def fields(self) -> tuple[Field, ...]:
        from tomville.tui.app import FPS_CHOICES
        groups: tuple[tuple[Field, ...], ...] = (
            (("Theme", "theme", ("night", "game-boy", "green-screen")),
             ("Layout", "layout", ("auto", "landscape", "portrait"))),
            (("Sprite style", "style", ("emoji", "ascii", "blocks")),
             ("Frame rate", "fps", FPS_CHOICES),
             ("Render diagnostics", "diagnostics", ("open",))),
            (("Board check (s)", "board", BOARD_CHOICES),),
        )
        return groups[self.tab]

    def compose(self) -> ComposeResult:
        with Vertical(id="options-dialog"):
            yield Static(id="options-tabs")
            with Horizontal(id="options-body"):
                yield Static(id="options-items")
                yield Static(id="options-detail")
            yield Static("↑/↓ select · ←/→ change · Tab category · R check board · Esc back", id="options-hint")

    def on_mount(self) -> None:
        self.query_one("#options-dialog", Vertical).border_title = "Tomville · options"
        self._render_items()

    def _value(self, key: str) -> str | int:
        app = self.workspace
        if key == "fps":
            return app.fps
        if key == "board":
            return int(app.reader.settings.check_seconds)
        if key == "diagnostics":
            return "open"
        if key == "style":
            return app.sprites.style
        return str(getattr(app.settings, key, ""))

    def _render_items(self) -> None:
        tabs = Text("tab›  ")
        for index, label in enumerate(self.tabs):
            if index:
                tabs.append("   ")
            tabs.append(f"{index + 1} {label}", style="bold reverse" if index == self.tab else "")
        self.query_one("#options-tabs", Static).update(tabs)
        items = Text()
        for index, (label, key, _values) in enumerate(self.fields):
            chosen = index == self.selected
            items.append(f"{'› ' if chosen else '  '}{label:<20} ‹ {self._value(key)} ›", style="bold reverse" if chosen else "")
            if index < len(self.fields) - 1:
                items.append("\n")
        self.query_one("#options-items", Static).update(items)
        _label, key, values = self.fields[self.selected]
        detail = Text()
        detail.append("Description\n", style="bold")
        detail.append(self.descriptions[key] + "\n\n")
        detail.append("Values\n", style="bold")
        detail.append(", ".join(str(value) for value in values) + "\n\n")
        detail.append(f"For this run only. To keep it: tmv config set {key if key != 'board' else 'board.check_seconds'} …",
                      style="dim")
        self.query_one("#options-detail", Static).update(detail)

    def action_previous(self) -> None:
        self.selected = (self.selected - 1) % len(self.fields)
        self._render_items()

    def action_next(self) -> None:
        self.selected = (self.selected + 1) % len(self.fields)
        self._render_items()

    def action_next_tab(self) -> None:
        self.tab, self.selected = (self.tab + 1) % len(self.tabs), 0
        self._render_items()

    def action_previous_tab(self) -> None:
        self.tab, self.selected = (self.tab - 1) % len(self.tabs), 0
        self._render_items()

    def _change(self, step: int) -> None:
        _label, key, values = self.fields[self.selected]
        if key == "diagnostics":
            self.app.push_screen(PerformanceScreen())
            return
        current = self._value(key)
        value = values[(values.index(current) + step) % len(values)] if current in values else values[0]
        app = self.workspace
        if key == "fps":
            app.fps = int(value)
        elif key == "board":
            app.reader.settings.check_seconds = int(value)
            app.reader.board_wake.set()
        elif key == "style":
            while app.sprites.style != value:
                app.sprites.cycle_style()
            app.refresh_office()
        else:
            setattr(app.settings, key, value)
            if key == "theme":
                app.apply_theme()
            else:
                app._apply_layout(app.size.width, app.size.height)
        self._render_items()

    def action_decrease(self) -> None:
        self._change(-1)

    def action_increase(self) -> None:
        self._change(1)

    def action_refresh(self) -> None:
        self.workspace.reader.board_wake.set()
        self.app.notify("Checking the board now", title="Options", timeout=2)


class PerformanceScreen(WorkspaceModal):
    """Live render figures: requested and capped frame rate, render cost, canvas size."""

    CSS = """
    PerformanceScreen { align: center middle; background: $background 78%; }
    #performance-dialog { width: 72; height: auto; max-width: 95%; border: round $success; background: $surface; padding: 0 2; }
    #performance-metrics { min-height: 6; }
    #performance-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("d", "close", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(id="performance-dialog"):
            yield Static(id="performance-metrics")
            yield Static("D or Esc back · updates every second", id="performance-hint")

    def on_mount(self) -> None:
        self.query_one("#performance-dialog", Vertical).border_title = "render diagnostics"
        self._render_metrics()
        self.set_interval(1.0, self._render_metrics)

    def _render_metrics(self) -> None:
        app = self.workspace
        office = next(iter(app.query(OfficeView)), None)
        if office is None:
            self.query_one("#performance-metrics", Static).update("The office is not shown.")
            return
        width, height = office.size.width, office.size.height
        capped = app._effective_fps(width, height)
        metrics = Text()
        for label, value in (
            ("Frame rate", f"set {app.fps} fps · cap {capped} fps · sustainable {office.render_fps(capped)} fps"),
            ("Office render", f"{office.last_render_seconds * 1000:.1f} ms last · "
                              f"{office._render_seconds_ema * 1000:.1f} ms average"),
            ("App frame", f"{app.last_frame_seconds * 1000:.1f} ms last"),
            ("Canvas", f"{width} × {height} · {width * height:,} cells"),
            ("Office", "paused while this panel is open"),
        ):
            metrics.append(f"{label:<16}", style="bold")
            metrics.append(value + "\n")
        self.query_one("#performance-metrics", Static).update(metrics)


class HelpScreen(WorkspaceModal):
    """Every key and click of the workspace."""

    CSS = """
    HelpScreen { align: center middle; background: $background 78%; }
    #help-dialog { width: 96; height: auto; max-width: 95%; max-height: 95%; border: round $accent; background: $surface; padding: 0 2; }
    #help-items { height: auto; }
    #help-keys { width: 18; min-width: 16; padding: 0 1; color: $accent; }
    #help-descriptions { width: 1fr; padding: 0 2; }
    #help-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("question_mark", "close", show=False),
                Binding("up", "scroll_help_up", show=False, priority=True),
                Binding("down", "scroll_help_down", show=False, priority=True)]
    rows = (("m", "Open or close the workspace menu."),
            ("?", "Open this help."),
            ("Esc", "Go back to the previous screen."),
            ("1 / 2 / 3", "Overview, Focus (office + Attention + Team) or the full Board."),
            ("Tab, Shift+Tab", "Move between the office and the panels."),
            ("↑ / ↓", "Select in Needs Attention, Team and Task Summary."),
            ("Enter", "Open the selected attention item, agent or task."),
            ("b", "The full board, from Task Summary."),
            ("/", "Filter tasks by id, title, agent or status."),
            ("← / →", "Scroll the focused panel sideways."),
            ("Alt+← / →", "Make the sidebar narrower or wider."),
            ("Drag grips", "Resize the sidebar or the panels next to a grip."),
            ("Click", "A card on the office board opens it; +N more opens that column."),
            ("t", "Show or hide the sidebar."),
            ("g", "Change how often the board is checked."),
            ("f", "Change the frame rate."),
            ("d", "Render diagnostics."),
            ("s", "Change the pet style."),
            ("u", "Switch the office UI: Classic or Workspace (remembered)."),
            ("q", "Quit Tomville."))

    def compose(self) -> ComposeResult:
        keys = Text("Key\n", style="bold")
        descriptions = Text("What it does\n", style="bold")
        for index, (key, description) in enumerate(self.rows):
            end = "\n" if index < len(self.rows) - 1 else ""
            keys.append(key + end, style="bold")
            descriptions.append(description + end)
        with VerticalScroll(id="help-dialog"):
            with Horizontal(id="help-items"):
                yield Static(keys, id="help-keys")
                yield Static(descriptions, id="help-descriptions")
            yield Static("Esc or ? goes back", id="help-hint")

    def on_mount(self) -> None:
        dialog = self.query_one("#help-dialog", VerticalScroll)
        dialog.border_title = "help"
        dialog.focus()

    def action_scroll_help_up(self) -> None:
        self.query_one("#help-dialog", VerticalScroll).scroll_up(animate=False)

    def action_scroll_help_down(self) -> None:
        self.query_one("#help-dialog", VerticalScroll).scroll_down(animate=False)


class FocusScreen(WorkspaceModal):
    """One agent or task up close. P goes to the agent's pane, O opens the task's link."""

    CSS = """
    FocusScreen { align: center middle; background: $background 78%; }
    #focus-dialog { width: 72; height: auto; max-width: 95%; border: round $accent; background: $surface; padding: 1 2; }
    #focus-details { height: auto; min-height: 4; }
    #focus-hint { height: 1; color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [Binding("escape", "close", show=False), Binding("p", "focus_pane", show=False),
                Binding("o", "open_link", show=False)]

    def __init__(self, item: AttentionItem) -> None:
        super().__init__()
        self.item = item

    def compose(self) -> ComposeResult:
        app = self.workspace
        agent = app.agents_by_name().get(self.item.agent or "")
        card = app.reader.cards.get(self.item.task_id or "")
        details = Text()
        details.append("What\n", style="bold")
        details.append(self.item.reason + "\n")
        if agent:
            details.append("\nAgent\n", style="bold")
            details.append(f"{agent.name} · {agent.status} · {agent.kind}\n")
            if agent.workspace_id or agent.cwd:
                details.append(f"Workspace: {agent.workspace_id or Path(agent.cwd).name}\n")
        if card:
            details.append("\nTask\n", style="bold")
            details.append(f"{card.id} · {card.title}\n")
            details.append(f"{card.column.value.title()} · {card.agent or 'unassigned'}")
        hints = [hint for hint, ok in (("P go to the agent's pane", self.item.pane_id or self.item.agent),
                                       ("O open link", self.item.url)) if ok]
        with Vertical(id="focus-dialog"):
            yield Static(details, id="focus-details")
            yield Static(" · ".join([*hints, "Esc close"]), id="focus-hint")

    def on_mount(self) -> None:
        title = f"TASK · {self.item.task_id}" if self.item.task_id else f"AGENT · {self.item.agent or '?'}"
        self.query_one("#focus-dialog", Vertical).border_title = fit_line(title, 60)

    def action_focus_pane(self) -> None:
        if self.workspace.focus_pane(self.item.pane_id or self.item.agent):
            self.dismiss()

    def action_open_link(self) -> None:
        if self.item.url:
            webbrowser.open(self.item.url)
            self.dismiss()
