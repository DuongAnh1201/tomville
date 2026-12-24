"""Sidebar panels of the workspace UI (#202, from #125 by IamDavidLe).

Every panel scrolls both ways, can take focus (Tab), and the sidebar can be resized
with the drag grips between the panels and at its edge.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import ScrollableContainer, VerticalScroll
from textual.events import MouseDown, MouseMove, MouseScrollLeft, MouseScrollRight, MouseUp, Resize
from textual.widgets import RichLog, Static

from tomville.core.models import Agent, AttentionItem, Card, Column, Severity, Status, TimelineEvent

if TYPE_CHECKING:
    from tomville.tui.workspace.app import WorkspaceApp

DEFAULT_COLOR = "#F59E0B"
STATUS_STYLES = {"todo": "cyan", "doing": "blue", "review": "magenta", "done": "dim", "blocked": "bold red"}
URGENT = (Severity.URGENT, Severity.CRITICAL)


@dataclass(frozen=True)
class BoardOverflowTarget:
    """A "+N more" row in the Task Summary: it opens the full board on one column."""

    column: Column


def fit_line(value: str, width: int) -> str:
    """One row of sidebar text, cut with an ellipsis when it doesn't fit."""
    value = " ".join(str(value).split())
    if cell_len(value) <= width:
        return value
    if width < 2:
        return "…" if width else ""
    out: list[str] = []
    used = 0
    for char in value:
        if used + cell_len(char) > width - 1:
            break
        out.append(char)
        used += cell_len(char)
    return "".join(out) + "…"


def timeline_line(record: TimelineEvent, colors: Mapping[str, str], category: str | None = None) -> Text:
    """A timeline entry: the agent's name in its colour, then the work category when categories are on."""
    text = Text(f"{record.time.astimezone():%H:%M:%S} ")
    message, agent = record.message, record.agent
    position = message.find(agent) if agent else -1
    if agent and position >= 0:
        text.append(message[:position])
        text.append(agent, style=colors.get(agent, DEFAULT_COLOR))
        text.append(message[position + len(agent):])
    else:
        text.append(message)
    if category:
        text.append(f"  ·  {category}", style="dim")
    return text


class SidebarTextScroll(ScrollableContainer):
    """A panel whose whole text stays reachable, across and down."""

    BINDINGS = [Binding("left", "scroll_panel_left", show=False, priority=True),
                Binding("right", "scroll_panel_right", show=False, priority=True)]
    DEFAULT_CSS = """
    SidebarTextScroll { layout: vertical; overflow-x: auto; overflow-y: auto; scrollbar-size-horizontal: 1; }
    SidebarTextScroll > Static { height: auto; }
    """

    def compose(self) -> ComposeResult:
        yield Static("", id="panel-content")

    def set_content(self, content: Text | str) -> None:
        plain = content.plain if isinstance(content, Text) else str(content)
        self._content_width = max((cell_len(line) for line in plain.splitlines()), default=0)
        widget = self.query_one("#panel-content", Static)
        widget.styles.width = max(self._content_width, self.content_region.width)
        widget.update(content)

    def on_resize(self, event: Resize) -> None:
        if self.is_mounted:
            self.query_one("#panel-content", Static).styles.width = max(
                getattr(self, "_content_width", 0), self.content_region.width)

    def action_scroll_panel_left(self) -> None:
        self.scroll_page_left(animate=False)

    def action_scroll_panel_right(self) -> None:
        self.scroll_page_right(animate=False)

    def action_scroll_panel_up(self) -> None:
        self.scroll_page_up(animate=False)

    def action_scroll_panel_down(self) -> None:
        self.scroll_page_down(animate=False)

    def on_mouse_scroll_left(self, event: MouseScrollLeft) -> None:
        self.scroll_page_left(animate=False)
        event.stop()

    def on_mouse_scroll_right(self, event: MouseScrollRight) -> None:
        self.scroll_page_right(animate=False)
        event.stop()


def _screen_xy(widget: Static, event: MouseDown | MouseMove) -> tuple[int, int]:
    x = event.screen_x if event.screen_x is not None else event.x + widget.region.x
    y = event.screen_y if event.screen_y is not None else event.y + widget.region.y
    return int(x), int(y)


class SidebarResizeHandle(Static):
    """A grip between two sidebar panels: drag it up or down to share their height."""

    DEFAULT_CSS = """
    SidebarResizeHandle { height: 1; min-height: 1; max-height: 1; width: 1fr; content-align: center middle;
                          color: #4A6685; background: $surface; }
    SidebarResizeHandle:hover { color: #E6EEF9; }
    """

    def __init__(self, above: str, below: str, **kwargs: str | None) -> None:
        super().__init__("·" * 36, **kwargs)
        self.above, self.below = above, below
        self._last_y: int | None = None
        self.tooltip = "Drag to resize the panels above and below"

    @property
    def workspace(self) -> WorkspaceApp:
        return self.app  # type: ignore[return-value]

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self.workspace.sidebar_resizing_allowed():
            return
        self._last_y = _screen_xy(self, event)[1]
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: MouseMove) -> None:
        if self._last_y is None or event.button != 1:
            return
        if not self.workspace.sidebar_resizing_allowed():
            self._last_y = None
            self.release_mouse()
            return
        y = _screen_xy(self, event)[1]
        if y != self._last_y:
            self.workspace.resize_sidebar_split(self.above, self.below, y - self._last_y)
            self._last_y = y
        event.stop()

    def on_mouse_up(self, event: MouseUp) -> None:
        if self._last_y is not None:
            self._last_y = None
            self.release_mouse()
            event.stop()


class SidebarWidthHandle(Static):
    """The edge between office and sidebar: drag it to change the sidebar's width."""

    DEFAULT_CSS = """
    SidebarWidthHandle { width: 1; min-width: 1; height: 1fr; content-align: center middle; color: #4A6685;
                         background: $surface; }
    SidebarWidthHandle:hover { color: #E6EEF9; }
    """

    def __init__(self, **kwargs: str | None) -> None:
        super().__init__("┃", **kwargs)
        self._last: tuple[int, int] | None = None
        self.tooltip = "Drag left or right to resize the sidebar"

    @property
    def workspace(self) -> WorkspaceApp:
        return self.app  # type: ignore[return-value]

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self.workspace.sidebar_resizing_allowed():
            return
        self._last = _screen_xy(self, event)
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: MouseMove) -> None:
        if self._last is None or event.button != 1:
            return
        if not self.workspace.sidebar_resizing_allowed():
            self._last = None
            self.release_mouse()
            return
        x, y = _screen_xy(self, event)
        if x != self._last[0]:
            self.workspace.resize_sidebar_width(self._last[0] - x)
        self._last = (x, y)
        event.stop()

    def on_mouse_up(self, event: MouseUp) -> None:
        if self._last is not None:
            self._last = None
            self.release_mouse()
            event.stop()


class TeamPanel(SidebarTextScroll):
    """Team Summary: blocked and working agents first, each with its task (and category)."""

    can_focus = True
    BINDINGS = [Binding("left", "scroll_panel_left", show=False, priority=True),
                Binding("right", "scroll_panel_right", show=False, priority=True),
                Binding("ctrl+up", "scroll_panel_up", show=False),
                Binding("ctrl+down", "scroll_panel_down", show=False)]
    DEFAULT_CSS = """
    TeamPanel { height: 1fr; min-height: 3; border: round $secondary; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "TEAM SUMMARY"
        self.selected = 0
        self.visible_agents: list[Agent] = []
        self._rows: list[int] = []
        self._data: tuple[Mapping[str, Agent], Mapping[str, str], Callable[[str, Card | None], str | None],
                          tuple[Card, ...]] | None = None
        self.set_content("No agents yet")

    def set_agents(self, agents: Mapping[str, Agent], colors: Mapping[str, str],
                   category_of: Callable[[str, Card | None], str | None], cards: Iterable[Card]) -> None:
        """`category_of(agent, its card)` is the work category to show, or None (categories off)."""
        selected = self.selected_agent()
        cards = tuple(cards)
        self._data = (agents, colors, category_of, cards)
        ordered = sorted(agents.values(), key=lambda agent: (
            0 if agent.status is Status.BLOCKED else 1 if agent.status is Status.WORKING else 2, agent.name))
        rows = self.content_region.height  # two rows an agent, one for the totals
        shown = len(ordered) if not rows or len(ordered) * 2 + 1 <= rows else max(1, (rows - 2) // 2)
        self.visible_agents = ordered[:shown]
        self.selected = next((i for i, a in enumerate(self.visible_agents) if selected and a.name == selected.name), 0)
        if not agents:
            self._rows = []
            self.set_content("No agents yet")
            return
        working = sum(a.status is Status.WORKING for a in agents.values())
        blocked = sum(a.status is Status.BLOCKED for a in agents.values())
        assigned: dict[str, list[Card]] = {}
        for card in cards:
            if card.agent and card.column is not Column.DONE:
                assigned.setdefault(card.agent, []).append(card)
        text = Text()
        if working or blocked:
            text.append(f"{working} working · {blocked} blocked\n", style="dim")
        self._rows = []
        for index, agent in enumerate(self.visible_agents):
            if index:
                text.append("\n")
            self._rows.append(index * 2 + (1 if working or blocked else 0))
            text.append("› " if index == self.selected else "● ", style=colors.get(agent.name, DEFAULT_COLOR))
            text.append(agent.name + " ", style=colors.get(agent.name, DEFAULT_COLOR))
            status_style = "bold red" if agent.status is Status.BLOCKED else "bold blue" if agent.status is Status.WORKING else "dim"
            text.append(f"{str(agent.status).upper():<8}\n", style=status_style)
            mine = assigned.get(agent.name, [])
            card = next((c for c in mine if c.column in (Column.DOING, Column.REVIEW)), mine[0] if mine else None)
            category = category_of(agent.name, card)
            detail = " · ".join(part for part in (category, card.id if card else "no task") if part)
            text.append(f"  {detail}", style="dim")
        if extra := len(agents) - len(self.visible_agents):
            text.append(f"\n+{extra} more", style="dim")
        self.set_content(text)

    def move(self, step: int) -> None:
        if self.visible_agents and self._data:
            self.selected = (self.selected + step) % len(self.visible_agents)
            name = self.visible_agents[self.selected].name
            self.set_agents(*self._data)
            self.selected = next((i for i, a in enumerate(self.visible_agents) if a.name == name), 0)
            self.set_agents(*self._data)

    def selected_agent(self) -> Agent | None:
        visible = getattr(self, "visible_agents", [])
        return visible[self.selected] if visible and self.selected < len(visible) else None

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self._data:
            return
        row = max(0, int(event.y - (self.content_region.y - self.region.y) + self.scroll_y))
        index = next((i for i, start in enumerate(self._rows) if start <= row <= start + 1), None)
        if index is None or index >= len(self.visible_agents):
            return
        name = self.visible_agents[index].name
        self.selected = index
        self.set_agents(*self._data)
        self.selected = next((i for i, a in enumerate(self.visible_agents) if a.name == name), 0)
        self.focus()
        app: WorkspaceApp = self.app  # type: ignore[assignment]
        app._sync_focus_to(self)
        app.action_open_attention()
        event.stop()


class BoardPanel(VerticalScroll):
    """Task Summary (a preview per column) or, in Board mode, the full board."""

    can_focus = True
    BINDINGS = [Binding("left", "scroll_panel_left", show=False, priority=True),
                Binding("right", "scroll_panel_right", show=False, priority=True),
                Binding("up", "move_selection_previous", show=False, priority=True),
                Binding("down", "move_selection_next", show=False, priority=True),
                Binding("enter", "inspect_selected", show=False, priority=True),
                Binding("b", "open_full_board", show=False, priority=True),
                Binding("slash", "filter_tasks", show=False, priority=True),
                Binding("escape", "clear_selection", show=False, priority=True)]
    DEFAULT_CSS = """
    BoardPanel { height: 1fr; min-height: 3; overflow-x: auto; overflow-y: auto; scrollbar-size-horizontal: 1;
                 border: round $secondary; padding: 0 1; }
    """

    @property
    def workspace(self) -> WorkspaceApp:
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        yield Static("No cards yet")

    def on_mount(self) -> None:
        self.border_title = "TASK SUMMARY"
        self.click_rows: list[Card | BoardOverflowTarget | None] = []
        self.summary_tasks: list[Card] = []
        self.selected_task_id: str | None = None
        self._cleared = False
        self._last: str | None = None

    def update(self, content: Text | str) -> None:
        plain = content.plain if isinstance(content, Text) else str(content)
        if plain == self._last:
            return
        self._last = plain
        self._content_width = max((cell_len(line) for line in plain.splitlines()), default=0)
        widget = self.query_one(Static)
        widget.styles.width = max(self._content_width, self.content_region.width)
        widget.update(content)

    def on_resize(self, event: Resize) -> None:
        if self.is_mounted:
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

    def set_summary_tasks(self, tasks: list[Card]) -> None:
        """The cards ↑/↓ moves through; the first one is selected unless Esc cleared it."""
        self.summary_tasks = list(tasks)
        ids = {task.id for task in tasks}
        if self.selected_task_id is not None and self.selected_task_id not in ids:
            self.selected_task_id, self._cleared = None, False
        if self.selected_task_id is None and tasks and not self._cleared:
            self.selected_task_id = tasks[0].id

    def move_selection(self, step: int) -> None:
        if not self.summary_tasks:
            return
        ids = [task.id for task in self.summary_tasks]
        index = ids.index(self.selected_task_id) if self.selected_task_id in ids else (-1 if step > 0 else 0)
        self.selected_task_id, self._cleared = ids[(index + step) % len(ids)], False
        self.workspace._show_state()

    def action_move_selection_previous(self) -> None:
        self.move_selection(-1)

    def action_move_selection_next(self) -> None:
        self.move_selection(1)

    def action_inspect_selected(self) -> None:
        card = next((task for task in self.summary_tasks if task.id == self.selected_task_id), None)
        if card is not None:
            self.workspace.focus_task(card)

    def action_open_full_board(self) -> None:
        self.workspace.action_board_mode()

    def action_filter_tasks(self) -> None:
        self.workspace.action_filter_tasks()

    def action_clear_selection(self) -> None:
        self.selected_task_id, self._cleared = None, True
        self.workspace._show_state()

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1:
            return
        self.focus()
        self.workspace._sync_focus_to(self)
        index = max(0, int(event.y - (self.content_region.y - self.region.y) + self.scroll_y))
        target = self.click_rows[index] if index < len(self.click_rows) else None
        if isinstance(target, Card):
            self.workspace.focus_task(target)
        elif isinstance(target, BoardOverflowTarget):
            self.workspace.open_board_column(target.column)
        else:
            return
        event.stop()


class EventsPanel(RichLog):
    """The six newest timeline entries, newest first."""

    can_focus = True
    BINDINGS = [Binding("left", "scroll_panel_left", show=False, priority=True),
                Binding("right", "scroll_panel_right", show=False, priority=True)]
    DEFAULT_CSS = """
    EventsPanel { height: 1fr; min-height: 3; overflow-x: auto; border: round $secondary; }
    """
    KEEP = 6

    def __init__(self, **kwargs: str | int | bool | None) -> None:
        kwargs.setdefault("max_lines", self.KEEP)
        kwargs.setdefault("min_width", 1)
        kwargs.setdefault("wrap", False)
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.entries: list[Text] = []

    def on_mount(self) -> None:
        self.border_title = "Timeline"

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
        self.entries = list(entries[-self.KEEP:])
        self.clear()
        for entry in reversed(self.entries):
            self.write(entry, scroll_end=False)

    def add_entries(self, entries: list[Text | str]) -> None:
        if entries:
            self.set_entries([*self.entries, *(Text(e) if isinstance(e, str) else e for e in entries)])


class AttentionPanel(SidebarTextScroll):
    """Needs Attention: what needs a human, most urgent first; Enter opens it."""

    can_focus = True
    BINDINGS = [Binding("up", "move_previous", show=False, priority=True),
                Binding("down", "move_next", show=False, priority=True),
                Binding("left", "scroll_panel_left", show=False, priority=True),
                Binding("right", "scroll_panel_right", show=False, priority=True),
                Binding("ctrl+up", "scroll_panel_up", show=False),
                Binding("ctrl+down", "scroll_panel_down", show=False)]
    DEFAULT_CSS = """
    AttentionPanel { height: auto; min-height: 3; max-height: 14; border: round $warning; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "Needs Attention"
        self.team_missing = False
        self.items: list[AttentionItem] = []
        self.selected = 0
        self.max_panel_height = 14
        self._width = self.size.width
        self._scroll_target: int | None = None
        self.rows: list[tuple[int, int]] = []
        self.render_items()

    def set_items(self, items: list[AttentionItem], *, team_missing: bool = False) -> None:
        title = f"Needs Attention · {len(items)}"
        wanted = min(self.max_panel_height, max(3, len(items) * 3 + 2 + int(team_missing)))
        resized = getattr(self.app, "sidebar_panel_heights", {}).get("attention")
        height = min(self.max_panel_height, resized) if resized else wanted
        if (team_missing == self.team_missing and items == self.items and title == self.border_title and self.size.width == self._width
                and self.region.height == height):
            return
        self.team_missing = team_missing
        self.items = items
        self.selected = min(self.selected, max(0, len(items) - 1))
        self.border_title = title
        self.styles.height = height
        self.render_items()
        self._width = self.size.width

    def move(self, step: int) -> None:
        if self.items:
            self.selected = (self.selected + step) % len(self.items)
            self.render_items()
            self._keep_selected_in_view()

    def action_move_previous(self) -> None:
        self.move(-1)

    def action_move_next(self) -> None:
        self.move(1)

    def on_resize(self, event: Resize) -> None:
        super().on_resize(event)
        self.call_after_refresh(self._keep_selected_in_view)

    def _keep_selected_in_view(self) -> None:
        if not self.items or self.selected >= len(self.rows):
            return
        viewport, top = max(1, self.content_region.height), int(self.scroll_y)
        start, end = self.rows[self.selected]
        target = top
        if end - start + 1 > viewport or start < top:
            target = start
        elif end >= top + viewport:
            target = end - viewport + 1
        self._scroll_target = target
        self.scroll_to(y=target, animate=False)
        if int(self.scroll_y) == target:
            self._scroll_target = None

    def watch_scroll_y(self, old: float, new: float) -> None:
        """Scrolling by hand moves the selection to the item in view."""
        if not getattr(self, "items", None) or not self.rows:
            return
        if self._scroll_target is not None and int(new) == self._scroll_target:
            self._scroll_target = None
            return
        row = int(new)
        selected = next((i for i, (start, end) in enumerate(self.rows) if start <= row <= end),
                        min(range(len(self.rows)), key=lambda i: abs(self.rows[i][0] - row)))
        if selected != self.selected:
            self.selected = selected
            self.render_items()

    def selected_item(self) -> AttentionItem | None:
        return self.items[self.selected] if self.items else None

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self.items:
            return
        row = max(0, int(event.y - (self.content_region.y - self.region.y) + self.scroll_y))
        index = next((i for i, (start, end) in enumerate(self.rows) if start <= row <= end), None)
        if index is None:
            return
        self.selected = index
        self.render_items()
        self.focus()
        app: WorkspaceApp = self.app  # type: ignore[assignment]
        app._sync_focus_to(self)
        app.action_open_attention()
        event.stop()

    def render_items(self) -> None:
        self.rows = []
        hint = "Team not running: run tmv up" if self.team_missing else ""
        if not self.items:
            self.set_content(hint or "No actions required")
            return
        text = Text(hint + "\n" if hint else "")
        for index, item in enumerate(self.items):
            reason = " ".join(item.reason.split())
            chosen = index == self.selected
            style = "bold reverse" if chosen else "bold red" if item.severity in URGENT else ""
            lines = [("› " if chosen else "  ") + reason]
            if item.task_id:
                lines.append(f"  {item.task_id}")
            action_hint = "Open agent" if item.agent else "Remove worktree" if item.id.startswith("worktree:") else "Review task"
            lines.append(f"  Enter: {action_hint}")
            start = int(bool(hint)) + sum(end - begin + 1 for begin, end in self.rows)
            self.rows.append((start, start + len(lines) - 1))
            for number, line in enumerate(lines):
                text.append(line, style=style if number == 0 else "dim")
                if number < len(lines) - 1 or index < len(self.items) - 1:
                    text.append("\n")
        self.set_content(text)


TimelinePanel = EventsPanel
