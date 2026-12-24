"""The workspace UI (#202): the office with a menu, modes and resizable panels.

Ported from #125 by IamDavidLe. It is the classic TomvilleApp underneath (same reader,
timeline, Attention rules, demo data and status ordering) with its own screen on top:

- a header (ville, project, branch, mode, connection, time) with a Menu button
- Overview (1), Focus (2: office, Attention, Team) and Board (3: the full board) modes
- Needs Attention, Team Summary, Task Summary and Timeline panels that take focus (Tab),
  scroll both ways and can be resized with drag grips or Alt+←/→
- in portrait the sidebar floats over the office instead of taking its rows
- a command bar with clickable shortcuts
- the office animation stops while a menu or dialog is open

Press u in either UI to switch between Classic and Workspace (#210); `tmv --ui workspace`
and `tmv config set ui workspace` choose it from scripts.
"""
from __future__ import annotations

import subprocess
import time
from datetime import datetime
from pathlib import Path

from rich.cells import cell_len
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.events import Resize
from textual.screen import ModalScreen, Screen
from textual.widget import Widget
from textual.widgets import Button, Static

from tomville.core.categories import UNKNOWN
from tomville.core.models import Agent, AttentionItem, Card, Column, Event, Severity, Status, TimelineEvent
from tomville.core.settings import ReaderSettings
from tomville.core.shapes import LeadShape, TeamShape
from tomville.core.shapes.rooms import RoomsShape
from tomville.core.sprites import Sprites
from tomville.core.world import World
from tomville.tui.app import OfficeState, TomvilleApp, roster
from tomville.tui.office import OfficeView
from tomville.tui.workspace.office import WorkspaceOfficeView
from tomville.tui.workspace.panels import (
    STATUS_STYLES,
    AttentionPanel,
    BoardOverflowTarget,
    BoardPanel,
    EventsPanel,
    SidebarResizeHandle,
    SidebarWidthHandle,
    TeamPanel,
    fit_line,
    timeline_line,
)
from tomville.tui.workspace.screens import BOARD_CHOICES, FocusScreen, HelpScreen, MenuScreen, PerformanceScreen, TaskFilterScreen

MIN_OFFICE_WIDTH = 30
MIN_OFFICE_HEIGHT = 10
MIN_SIDEBAR_HEIGHT = 15  # four three-row panels and three grips
MIN_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH = 24, 36
THEMES = {"night": "textual-dark", "game-boy": "textual-light", "green-screen": "ansi-dark"}  # Textual 8 names (#206)
MODES = ("overview", "focus", "board")
# Keys that act on the workspace; a menu or dialog on top turns them off.
WORKSPACE_ACTIONS = frozenset({
    "menu", "overview_mode", "focus_mode", "board_mode", "next_panel", "previous_panel", "sidebar_narrower",
    "sidebar_wider", "toggle_sidebar", "board_interval", "attention_previous", "attention_next", "open_attention",
    "quit", "cycle_fps", "diagnostics", "cycle_style", "help", "choose_ui",
})
COMMANDS = (("command-menu", "m", "Menu", "menu"), ("command-sidebar", "t", "Sidebar", "toggle_sidebar"),
            ("command-board", "g", "Board check", "board_interval"),
            ("command-attention", "↵", "Open", "open_attention"), ("command-quit", "q", "Quit", "quit"),
            ("command-fps", "f", "FPS", "cycle_fps"), ("command-diagnostics", "d", "Stats", "diagnostics"),
            ("command-style", "s", "Style", "cycle_style"), ("command-ui", "u", "UI", "choose_ui"),
            ("command-help", "?", "Help", "help"))


class PointerButton(Button):
    """A header or command-bar button: clicked with the mouse, never a Tab stop, so keys
    such as Enter keep reaching the workspace."""

    can_focus = False


class WorkspaceApp(TomvilleApp):
    CSS = """
    #office-header { height: 1; layout: horizontal; background: $surface; }
    #office-title { width: 1fr; content-align: center middle; text-style: bold; }
    #office-options { width: 10; min-width: 10; height: 1; padding: 0 1; border: none; }
    #command-bar { height: 1; layout: horizontal; background: $surface; }
    #command-context { width: 1fr; min-width: 12; height: 1; color: $text-muted; padding: 0 1; }
    #command-bar Button { width: auto; min-width: 0; height: 1; padding: 0 1; border: none; }
    OfficeView { border: solid $surface; }
    OfficeView:focus, AttentionPanel:focus, TeamPanel:focus, BoardPanel:focus, EventsPanel:focus { border: solid #E6EEF9; }
    #main { layout: horizontal; }
    #sidebar { width: 36; }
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
        # Before Textual's own Tab, so the command bar follows; off under a menu (check_action).
        Binding("tab", "next_panel", "Next panel", show=False, priority=True),
        Binding("shift+tab", "previous_panel", "Previous panel", show=False, priority=True),
        Binding("alt+left", "sidebar_narrower", "Narrower sidebar", show=False),
        Binding("alt+right", "sidebar_wider", "Wider sidebar", show=False),
        Binding("d", "diagnostics", "Stats"),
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
        state: OfficeState | None = None,
    ) -> None:
        super().__init__(project=project, ville=ville, settings=settings, live=live, lead=lead, fps=fps, sprites=sprites,
                         state=state)
        self.workspace_mode = "overview"
        self.sidebar_width: int | None = None  # set by dragging or Alt+←/→
        self.sidebar_panel_heights: dict[str, int] = {}  # set by dragging a grip
        self.task_filter: str | None = None
        self.board_column: Column | None = None  # the full board shows one column ("+N more")
        self.connection = "DEMO" if getattr(self.settings, "demo", False) else ("SYNCING" if live else "OFFLINE")
        self.last_frame_seconds = 0.0
        self._panel_index = 0
        self._branch = "?"
        self._resizable = False

    # --- building and the frame loop -------------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Horizontal(id="office-header"):
            yield Static(self.ville, id="office-title")
            yield PointerButton("Menu", id="office-options", tooltip="Open the workspace menu")
        with Container(id="main"):
            yield WorkspaceOfficeView(self.world, self.sprites, pet_colors=getattr(self.settings, "pet_colors", {}),
                                      roster=roster(self.settings),
                                      terminal_colors=getattr(self.settings, "theme", "night") == "green-screen")
            yield SidebarWidthHandle(id="sidebar-width-handle")
            with Vertical(id="sidebar"):
                yield AttentionPanel()
                yield SidebarResizeHandle("attention", "team", id="resize-attention-team")
                yield TeamPanel()
                yield SidebarResizeHandle("team", "board", id="resize-team-board")
                yield BoardPanel()
                yield SidebarResizeHandle("board", "timeline", id="resize-board-timeline")
                yield EventsPanel()
        with Horizontal(id="command-bar"):
            yield Static("", id="command-context")
            for button_id, key, label, _action in COMMANDS:
                yield PointerButton(f"{key} {label}", id=button_id)

    def on_mount(self) -> None:
        try:
            self._branch = subprocess.run(["git", "-C", str(self.project), "branch", "--show-current"],
                                          capture_output=True, text=True, timeout=3).stdout.strip() or "detached"
        except (OSError, subprocess.SubprocessError):
            self._branch = "?"
        super().on_mount()
        self.screen_change_signal.subscribe(self, self._screen_changed)
        self.set_interval(60, self._update_header)
        self._focus_panel(0)
        self._show_state()

    def office_shape(self, world: World) -> TeamShape:
        """A lead team works in the four rooms (#211); a pipeline keeps its stations and belt."""
        return RoomsShape() if isinstance(world.shape, LeadShape) else world.shape

    def demo_data(self) -> tuple[list[Agent], list[Card]]:
        """A busier demo than the classic one (from #125), so every column has more cards than
        its preview shows. `tmv status --demo` and the classic office keep the short demo."""
        agents = [Agent("claude", "claude", Status.WORKING, "demo:1"), Agent("codex1", "codex", Status.BLOCKED, "demo:2"),
                  Agent("codex2", "codex", Status.WORKING, "demo:3")]
        cards = [Card("T1", "Add login form", Column.DOING, "codex1"), Card("T2", "Review tests", Column.REVIEW, "claude"),
                 Card("T3", "Write docs", Column.TODO, "codex2"), Card("T4", "Add retry coverage", Column.TODO, "codex2"),
                 Card("T5", "Wire session refresh", Column.DOING, "codex2"),
                 Card("T6", "Check keyboard navigation", Column.TODO, "claude"),
                 Card("T7", "Draft release checklist", Column.DONE, "claude"),
                 Card("T8", "Prepare API migration notes", Column.TODO, "codex2")]
        return agents, cards

    def office(self) -> WorkspaceOfficeView:
        return self.query_one(WorkspaceOfficeView)

    def _modal_open(self) -> bool:
        return bool(self._screen_stack) and isinstance(self.screen, ModalScreen)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """A menu or dialog on top owns the keys: workspace keys wait until it closes."""
        return not (action in WORKSPACE_ACTIONS and self._modal_open())

    def _start_timer(self) -> None:
        if self._frame_timer is not None:
            self._frame_timer.stop()
            self._frame_timer = None
        if not self._modal_open():  # nothing to animate behind a menu: save the CPU
            super()._start_timer()

    def _screen_changed(self, screen: Screen[object]) -> None:
        self._start_timer()
        if not self._modal_open():
            self.refresh_office()  # show what changed while the menu was open

    def _frame(self) -> None:
        started = time.monotonic()
        super()._frame()
        self.last_frame_seconds = time.monotonic() - started

    def refresh_office(self) -> None:
        for view in self.query(OfficeView):
            view.refresh()

    def apply_theme(self) -> None:
        theme = getattr(self.settings, "theme", "night")
        self.theme = THEMES.get(theme, "textual-dark")
        office = self.office()
        office.terminal_colors = theme == "green-screen"
        office._colors = (frozenset(), {})  # work the colours out again
        self._show_state()
        self.refresh_office()

    def _flush_notes(self) -> None:
        notes = self.sprites.take_notes()
        if notes:
            self.query_one(EventsPanel).add_entries(list(notes))

    # --- events ----------------------------------------------------------------------------------

    def load_snapshot(self, agents: list[Agent], cards: list[Card]) -> None:
        if self.live:
            self._set_connection("LIVE")
        super().load_snapshot(agents, cards)

    def handle_event(self, event: Event) -> None:
        if self.live:
            self._set_connection("LIVE")
        super().handle_event(event)

    def _timeline_line(self, record: TimelineEvent, category: str | None = None) -> Text:
        return timeline_line(record, self.office().agent_colors(), category)

    def _write_timeline(self, lines: list[Text]) -> None:
        self.query_one(EventsPanel).add_entries(list(lines))

    def _show_history(self, records: list[TimelineEvent]) -> None:
        panel = self.query_one(EventsPanel)
        panel.set_entries([self._timeline_line(record) for record in records[-EventsPanel.KEEP:]])
        if not records:
            panel.set_entries([Text("Office open. Waiting for agents…")])

    def agents_by_name(self) -> dict[str, Agent]:
        return {agent.name: agent for agent in self.reader.agents.values()}

    def category_of(self, agent: str, card: Card | None) -> str | None:
        """The work category to show for an agent at work on `card`; None with categories off."""
        scheme = self.category_scheme
        if scheme is None:
            return None
        if card is not None:
            category = scheme.from_label(getattr(self.reader.board, "categories", {}).get(card.id))
            if category != UNKNOWN:
                return category
        spec = (getattr(self.settings, "agents", None) or {}).get(agent)
        default = getattr(spec, "work_category", None)
        return default if default in scheme.names() else None

    # --- header and command bar ------------------------------------------------------------------

    def _set_connection(self, state: str) -> None:
        if state != self.connection:
            self.connection = state
            self._update_header()

    def _update_header(self) -> None:
        tail = f" · {self.workspace_mode.title()} · {self.connection} · {datetime.now().astimezone():%H:%M}"
        head = f"{self.ville.upper()} · {self.project.name} · {self._branch}"
        room = max(1, self.size.width - 12 - cell_len(tail))
        self.query_one("#office-title", Static).update(fit_line(head, room) + tail)

    def _update_focus_context(self, panel: Widget | None) -> None:
        names = {AttentionPanel: "Attention", TeamPanel: "Team", BoardPanel: "Board", EventsPanel: "Timeline"}
        name = "Office" if isinstance(panel, OfficeView) else names.get(type(panel), "Workspace")
        wide = self.size.width >= 120
        context = f"{self.workspace_mode.title()} · {name}" + (" · 1/2/3 modes · Tab panels" if wide else "")
        self.query_one("#command-context", Static).update(context)
        for button_id, key, label, _action in COMMANDS:
            self.query_one(f"#{button_id}", PointerButton).label = f"{key} {label}" if wide else key

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "office-options":
            event.stop()
            self.action_menu()
            return
        action = next((action for button_id, _key, _label, action in COMMANDS if button_id == event.button.id), None)
        if action is not None:
            event.stop()
            if action == "quit":
                self.exit()
            else:
                getattr(self, f"action_{action}")()

    # --- layout ----------------------------------------------------------------------------------

    def _apply_layout(self, width: int, height: int) -> None:
        layout = getattr(self.settings, "layout", "auto")
        portrait = layout == "portrait" or (layout == "auto" and height * 2 > width)
        main = self.query_one("#main")
        sidebar = self.query_one("#sidebar")
        main.set_class(portrait, "portrait")
        available = max(0, height - 2)  # header and command bar
        self._resizable = available >= MIN_SIDEBAR_HEIGHT
        widest = width if portrait else max(MIN_SIDEBAR_WIDTH, width - MIN_OFFICE_WIDTH - 1)
        sidebar_width = max(MIN_SIDEBAR_WIDTH, min(widest, self.sidebar_width or self._default_sidebar_width(width)))
        # Landscape: the sidebar sits beside the office. Portrait: it floats over the office,
        # which keeps all its rows (from #125); t hides it.
        fits = (width >= MIN_OFFICE_WIDTH and available >= MIN_SIDEBAR_HEIGHT
                and (portrait or width - sidebar_width - 1 >= MIN_OFFICE_WIDTH))
        visible = fits if self._sidebar_visible is None else self._sidebar_visible
        overlay = visible and (portrait or not fits)
        main.set_class(overlay, "sidebar-overlay")
        sidebar.display = visible
        sidebar.styles.offset = (max(0, width - sidebar_width), 0) if overlay else (0, 0)
        sidebar.styles.width = sidebar_width
        sidebar.styles.height = available
        attention = self.query_one(AttentionPanel)
        others = 4 if self.workspace_mode == "focus" else 12 if self._resizable else 9
        attention.max_panel_height = min(14, max(3, available - others))
        attention.styles.max_height = attention.max_panel_height
        for panel in (self.query_one(TeamPanel), self.query_one(BoardPanel), self.query_one(EventsPanel)):
            panel.styles.max_height = max(3, available)
        self._apply_mode()

    @staticmethod
    def _default_sidebar_width(width: int) -> int:
        return max(MIN_SIDEBAR_WIDTH, min(MAX_SIDEBAR_WIDTH, width // 4))

    def _apply_mode(self) -> None:
        """Show the panels the mode needs: all (Overview), office + Attention + Team (Focus),
        or the full board alone (Board)."""
        office, sidebar = self.office(), self.query_one("#sidebar")
        attention, team = self.query_one(AttentionPanel), self.query_one(TeamPanel)
        board, timeline = self.query_one(BoardPanel), self.query_one(EventsPanel)
        grips = list(self.query(SidebarResizeHandle))
        resizable = self.sidebar_resizing_allowed()
        if self.workspace_mode == "board":
            office.display = attention.display = team.display = timeline.display = False
            board.display = sidebar.display = True
            sidebar.styles.width = max(MIN_SIDEBAR_WIDTH, self.size.width - 2)
            sidebar.styles.offset = (0, 0)
            board.styles.height = "1fr"
            for grip in grips:
                grip.display = False
        elif self.workspace_mode == "focus":
            office.display = attention.display = team.display = True
            board.display = timeline.display = False
            grips[0].display = resizable
            grips[1].display = grips[2].display = False
        else:
            office.display = attention.display = team.display = board.display = timeline.display = True
            board.styles.height = self.sidebar_panel_heights.get("board", "1fr")
            for grip in grips:
                grip.display = resizable
        self.query_one(SidebarWidthHandle).display = self.sidebar_resizing_allowed()
        self._update_header()
        self._focus_panel(self._panel_index)

    def sidebar_resizing_allowed(self) -> bool:
        """Only a sidebar beside the office has edges to drag; a floating or full one has not."""
        return (self._resizable and self.workspace_mode != "board" and bool(self.query_one("#sidebar").display)
                and not self.query_one("#main").has_class("sidebar-overlay"))

    def resize_sidebar_width(self, change: int) -> None:
        if not change or not self.sidebar_resizing_allowed():
            return
        current = self.sidebar_width or self._default_sidebar_width(self.size.width)
        widest = max(MIN_SIDEBAR_WIDTH, self.size.width - MIN_OFFICE_WIDTH - 1)
        self.sidebar_width = max(MIN_SIDEBAR_WIDTH, min(widest, current + change))
        self._apply_layout(self.size.width, self.size.height)

    def resize_sidebar_split(self, above_name: str, below_name: str, delta: int) -> None:
        """Move the grip between two panels: one grows by what the other gives, each keeps 3 rows."""
        if not delta or not self.sidebar_resizing_allowed():
            return
        panels: dict[str, Widget] = {"attention": self.query_one(AttentionPanel), "team": self.query_one(TeamPanel),
                                     "board": self.query_one(BoardPanel), "timeline": self.query_one(EventsPanel)}
        above, below = panels[above_name], panels[below_name]
        above_height, below_height = above.region.height, below.region.height
        delta = max(-(above_height - 3), min(delta, below_height - 3))
        if not delta:
            return
        tallest = max(1, self.query_one("#sidebar").size.height)
        for name, panel, height in ((above_name, above, above_height + delta), (below_name, below, below_height - delta)):
            panel.styles.max_height = tallest
            panel.styles.height = height
            self.sidebar_panel_heights[name] = height

    def action_sidebar_narrower(self) -> None:
        self.resize_sidebar_width(-2)

    def action_sidebar_wider(self) -> None:
        self.resize_sidebar_width(2)

    # --- focus between panels --------------------------------------------------------------------

    def _panels(self) -> list[Widget]:
        sidebar = self.query_one("#sidebar").display
        office: list[Widget] = [self.office()]
        panels: list[Widget] = [self.query_one(AttentionPanel), self.query_one(TeamPanel),
                                self.query_one(BoardPanel), self.query_one(EventsPanel)]
        return [w for w in office if w.display] + [w for w in panels if w.display and sidebar]

    def _focus_panel(self, index: int) -> None:
        panels = self._panels()
        if not panels:
            return
        self._panel_index = index % len(panels)
        panels[self._panel_index].focus()
        self._update_focus_context(panels[self._panel_index])

    def _sync_focus_to(self, panel: Widget) -> None:
        panels = self._panels()
        if panel in panels:
            self._panel_index = panels.index(panel)
        self._update_focus_context(panel)

    def _current_panel(self) -> Widget | None:
        panels = self._panels()
        return panels[self._panel_index % len(panels)] if panels else None

    def action_next_panel(self) -> None:
        self._focus_panel(self._panel_index + 1)

    def action_previous_panel(self) -> None:
        self._focus_panel(self._panel_index - 1)

    # --- modes, menus and actions ----------------------------------------------------------------

    def _set_mode(self, mode: str, column: Column | None = None) -> None:
        self.workspace_mode, self.board_column = mode, column
        if mode == "focus":
            self._sidebar_visible = True
        self._apply_layout(self.size.width, self.size.height)
        self._show_state()
        self.call_after_refresh(self._show_state)  # again once the panels have their new sizes

    def action_overview_mode(self) -> None:
        self._set_mode("overview")

    def action_focus_mode(self) -> None:
        self._set_mode("focus")

    def action_board_mode(self) -> None:
        self._set_mode("board")

    def open_board_column(self, column: Column) -> None:
        """The full board on one column: a "+N more" row was clicked."""
        self._set_mode("board", column)

    def action_menu(self) -> None:
        if not self._modal_open():  # a double click never stacks two menus
            self.push_screen(MenuScreen())

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_diagnostics(self) -> None:
        self.push_screen(PerformanceScreen())

    def action_cycle_fps(self) -> None:
        super().action_cycle_fps()
        self._start_timer()

    def action_filter_tasks(self) -> None:
        if not self._modal_open():
            self.push_screen(TaskFilterScreen(self.task_filter), self._apply_filter)

    def _apply_filter(self, value: str | None) -> None:
        if value is not None:
            self.task_filter = " ".join(value.casefold().split()) or None
            self._show_state()

    def action_board_interval(self) -> None:
        current = self.reader.settings.check_seconds
        self.reader.settings.check_seconds = next((n for n in BOARD_CHOICES if n > current), BOARD_CHOICES[0])
        self.reader.board_wake.set()
        self.notify(f"Board check: {self.reader.settings.check_seconds:g} s")

    def action_attention_previous(self) -> None:
        self._move_selection(-1)

    def action_attention_next(self) -> None:
        self._move_selection(1)

    def _move_selection(self, step: int) -> None:
        panel = self._current_panel()
        if isinstance(panel, (TeamPanel, AttentionPanel)):
            panel.move(step)

    def action_open_attention(self) -> None:
        """Enter: the selected agent (Team) up close, or the selected attention item's pane or link."""
        team = self.query_one(TeamPanel)
        if self._current_panel() is team:
            agent = team.selected_agent()
            if agent is not None:
                self.push_screen(FocusScreen(self._agent_item(agent)))
            return
        item = self.query_one(AttentionPanel).selected_item()
        if item is None:
            return
        if item.id.startswith("worktree:"):
            self.open_worktree_prune(item)
            return
        if item.url or not (item.pane_id or item.agent):
            self.push_screen(FocusScreen(item))
        else:
            self.focus_pane(item.pane_id or item.agent)

    def _agent_item(self, agent: Agent) -> AttentionItem:
        card = next((c for c in self.reader.cards.values() if c.agent == agent.name and c.column is not Column.DONE), None)
        return AttentionItem(
            id=f"agent:{agent.name}", agent=agent.name, task_id=card.id if card else None,
            reason=f"{agent.name} · {agent.status}" + (f" · {card.id}" if card else ""),
            created_at=datetime.now().astimezone(), pane_id=agent.pane_id, url=card.url or None if card else None,
            severity=Severity.URGENT if agent.status is Status.BLOCKED else Severity.INFO)

    def focus_task(self, card: Card) -> None:
        """A task up close: from the office board, Task Summary or the full board."""
        agent = self.agents_by_name().get(card.agent or "")
        status = str(agent.status) if agent else ("unassigned" if not card.agent else "away")
        self.push_screen(FocusScreen(AttentionItem(
            id=f"task:{card.id}", agent=card.agent, task_id=card.id, reason=f"{card.id} · {card.title} · {status}",
            created_at=datetime.now().astimezone(), pane_id=agent.pane_id if agent else None, url=card.url or None,
            severity=Severity.URGENT if agent and agent.status is Status.BLOCKED else Severity.INFO)))

    def focus_pane(self, target: str | None) -> bool:
        """Go to an agent's herdr pane, as Enter does in the classic office."""
        if not target:
            self.notify("No pane for this item", title="Needs Attention")
            return False
        try:
            from tomville.core.commands import run_command
            run_command(["herdr", "agent", "focus", target], self.project)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.notify(str(error), title="Could not open pane")
            return False
        return True

    # --- panels ----------------------------------------------------------------------------------

    def _show_attention(self) -> None:
        items = self.attention_items()
        self.world.set_attention(items)
        self.query_one(AttentionPanel).set_items(items, team_missing=self.team_missing())

    def _show_state(self) -> None:
        if not self.is_mounted or not self.query(TeamPanel):
            return
        colors = self.office().agent_colors()
        cards = sorted(self.reader.cards.values(), key=lambda card: (len(card.id), card.id))
        self.query_one(TeamPanel).set_agents(self.agents_by_name(), colors, self.category_of, cards)
        self.world.set_work_categories(self.work_categories(cards))
        self._show_board(cards)

    def work_categories(self, cards: list[Card]) -> dict[str, str]:
        """Each agent's work category, from the card it works on (as the Team panel shows it);
        empty with categories off, and the rooms follow the board columns."""
        if self.category_scheme is None:
            return {}
        categories: dict[str, str] = {}
        for name in self.agents_by_name():
            mine = [card for card in cards if card.agent == name]
            card = next((c for c in mine if c.column in (Column.DOING, Column.REVIEW)), mine[0] if mine else None)
            if (category := self.category_of(name, card)) is not None:
                categories[name] = category
        return categories

    def _card_status(self, card: Card, agents: dict[str, Agent]) -> str:
        agent = agents.get(card.agent or "")
        return "blocked" if agent and agent.status is Status.BLOCKED and card.column is not Column.DONE else card.column.value

    def _show_board(self, cards: list[Card]) -> None:
        """Task Summary (counts and the first card of each column) or the full board."""
        board = self.query_one(BoardPanel)
        agents = self.agents_by_name()
        matching = cards
        if self.task_filter:
            matching = [card for card in cards if self.task_filter in " ".join(
                (card.id, card.title, card.agent or "", card.column.value, self._card_status(card, agents))).casefold()]
        rows: list[Card | BoardOverflowTarget | None] = []
        text = Text(no_wrap=True)
        filter_label = f" · {self.task_filter}" if self.task_filter else ""

        def add_card(card: Card) -> None:
            chosen = board.selected_task_id == card.id
            prefix = f"{'›' if chosen else ' '} {card.id}  "
            text.append(prefix, style="bold #F5C451" if chosen else "dim")
            text.append(fit_line(card.title, max(1, board.content_region.width - cell_len(prefix))) + "\n",
                        style="bold" if chosen else "")
            status = self._card_status(card, agents)
            text.append(f"  {card.agent or 'unassigned'} · ")
            text.append(status.upper(), style=STATUS_STYLES.get(status, "dim"))
            category = self.category_of(card.agent or "", card)
            text.append(f" · {category}\n" if category else "\n", style="dim")
            rows.extend([card, card])

        if self.workspace_mode == "board":
            column_label = f" · {self.board_column.value.title()}" if self.board_column else ""
            board.border_title = f"FULL BOARD{column_label}{filter_label}"
            shown = [card for card in matching if self.board_column in (None, card.column)]
            board.set_summary_tasks(shown)
            for column in (self.board_column,) if self.board_column else tuple(Column):
                group = [card for card in shown if card.column is column]
                text.append(f"{column.value.upper()} · {len(group)}\n", style=STATUS_STYLES[column.value])
                rows.append(None)
                for card in group:
                    add_card(card)
            text.append("1 Overview · ↑↓ Select · ↵ Inspect · / Filter", style="dim")
        else:
            board.border_title = f"TASK SUMMARY{filter_label}"
            counts = {column: sum(card.column is column for card in cards) for column in Column}
            blocked = sum(self._card_status(card, agents) == "blocked" for card in cards)
            text.append(f"Total {len(cards)} · Active {counts[Column.DOING] + counts[Column.REVIEW]} · Blocked {blocked}\n")
            rows.append(None)
            for pair in ((Column.TODO, Column.DOING), (Column.REVIEW, Column.DONE)):
                for index, column in enumerate(pair):
                    text.append(" · " if index else "")
                    text.append(column.value.upper(), style=STATUS_STYLES[column.value])
                    text.append(f" {counts[column]}")
                text.append("\n")
                rows.append(None)
            if self.task_filter:
                shown = matching[:3]
                board.set_summary_tasks(shown)
                text.append(f"MATCHES {len(matching)} · {self.task_filter}\n", style="bold")
                rows.append(None)
                for card in shown:
                    add_card(card)
                if len(matching) > len(shown):
                    text.append(f"+{len(matching) - len(shown)} more · b Board\n", style="dim")
                    rows.append(None)
                if not matching:
                    text.append("No matching tasks\n", style="dim")
                    rows.append(None)
            else:
                firsts = [group[0] for column in Column if (group := [c for c in cards if c.column is column])]
                board.set_summary_tasks(firsts)
                for card in firsts:
                    group = [c for c in cards if c.column is card.column]
                    text.append(f"{card.column.value.upper()} · {len(group)}\n", style=STATUS_STYLES[card.column.value])
                    rows.append(None)
                    add_card(card)
                    if len(group) > 1:
                        text.append(f"+{len(group) - 1} more\n", style="dim")
                        rows.append(BoardOverflowTarget(card.column))
                if not cards:
                    text.append("No tasks on the board\n", style="dim")
                    rows.append(None)
            text.append("↑↓ Select · ↵ Inspect · b Board · / Filter", style="dim")
        if self.reader.offline_since:
            text = Text(f"Board offline since {self.reader.offline_since:%H:%M:%S} UTC\n", no_wrap=True) + text
            rows.insert(0, None)
        board.click_rows = rows
        board.update(text)

    def on_resize(self, event: Resize) -> None:
        super().on_resize(event)
        self.call_after_refresh(self._show_state)  # previews fit the new panel sizes


__all__ = ["WorkspaceApp"]
