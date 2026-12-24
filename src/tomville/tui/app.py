"""The Tomville app: office floor, Attention, Team, Board, Timeline, and key bar."""

from __future__ import annotations

import asyncio
import re
import subprocess
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime, timezone
from rich.text import Text

from tomville.core import docs, worktrees
from tomville.core.categories import CategoryScheme, CategorizedEvent, CategorizedTimeline, categorize
from tomville.core.events import EventReader
from tomville.core.models import Agent, AgentAppeared, AgentLeft, AgentStatusChanged, AttentionItem, CardChanged, CardRemoved, BoardOffline, BoardOnline, DocChanged, MessageSent, ReportedEvent, Card, Column, Event, Severity, TimelineEvent
from tomville.core.settings import ReaderSettings, load_settings
from tomville.core.timeline import AttentionRules, TimelineStore, normalize, resolution_record
from tomville.core.worktrees import WorktreeStatus

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical, VerticalScroll
from textual.events import Resize
from textual.widgets import Footer, Header, RichLog, Static

from tomville.core.sprites import Sprites
from tomville.core.shapes import LeadShape, TeamShape
from tomville.core.shapes.rooms import RoomsShape
from tomville.core.world import World
from tomville.tui.chooser import UiChooser, UiSwitch
from tomville.tui.office import OfficeView
from tomville.tui.worktree_dialog import WorktreePruneDialog

# Terminal cells are roughly twice as tall as they are wide.
MIN_OFFICE_WIDTH = 30
MIN_OFFICE_HEIGHT = 10
MIN_SIDEBAR_HEIGHT = 18  # Attention 4 + Team 5 + Board 3 + Timeline 6 (including borders)

FPS_CHOICES = (5, 10, 15, 30)
DEFAULT_FPS = 10
# Drawing every cell is the costly part; on big terminals cap the redraws so input stays quick.
LARGE_OFFICE_CELLS, MAX_LARGE_RENDER_FPS = 8_000, 30
HUGE_OFFICE_CELLS, MAX_HUGE_RENDER_FPS = 20_000, 20
MAX_DT = 0.5  # a stalled frame never makes pets jump across the office


class TeamPanel(Static):
    DEFAULT_CSS = """
    TeamPanel { height: 1fr; min-height: 5; max-height: 8; border: round $secondary; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "Team"
        self.update("No agents yet")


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
        self.team_missing = False
        self.items: list[AttentionItem] = []
        self.selected = 0
        self.render_items()

    def set_items(self, items: list[AttentionItem], *, team_missing: bool = False) -> None:
        self.team_missing = team_missing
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
        hint = "Team not running: run tmv up" if self.team_missing else ""
        if not self.items:
            self.update(hint or "Nothing needs attention")
            return
        text = Text(hint + "\n" if hint else "")
        for index, item in enumerate(self.items):
            marker = "› " if index == self.selected else "  "
            target = item.task_id or item.agent or ("worktree" if item.id.startswith("worktree:") else "event")
            line = f"{marker}{item.severity.value.upper()} · {target}: {item.reason}"
            text.append(line + ("\n" if index < len(self.items) - 1 else ""), style="bold reverse" if index == self.selected else "")
        self.update(text)


# Keep the widget's established name for callers while presenting it as the timeline.
TimelinePanel = EventsPanel


def roster(settings: object) -> set[str]:
    """The ville's agents: pets, stages and [agents], so colours by name stay put when one is away."""
    return set(getattr(settings, 'pets', None) or {}) | set(getattr(settings, 'stages', None) or ()) | set(
        getattr(settings, 'agents', None) or {})


def make_world(settings, lead: str | None = None) -> World:
    """The world for the configured team shape. A pipeline has no boss unless one is set."""
    from tomville.core.shapes import PipelineShape

    configured = lead if lead is not None else getattr(settings, "lead", None)
    still = bool(getattr(settings, "still", False))
    if getattr(settings, "team", "lead") == "pipeline":
        return World(shape=PipelineShape(getattr(settings, "stages", ())), lead=configured, still=still)
    return World(lead=configured or "claude", still=still)


@dataclass
class OfficeState:
    """What carries over when the office switches UI (#210): the live data and the pets."""

    reader: EventReader
    world: World
    timeline: TimelineStore
    category_scheme: CategoryScheme | None
    categorized_timeline: CategorizedTimeline | None
    attention_rules: AttentionRules
    sprites: Sprites
    fps: int
    worktree_entries: dict[str, WorktreeStatus] = field(default_factory=dict)
    dismissed_worktrees: set[str] = field(default_factory=set)
    worktree_seen_at: dict[str, datetime] = field(default_factory=dict)


class TomvilleApp(App):
    CSS = """
    #main { layout: horizontal; }
    #sidebar { width: 36; }
    #main.portrait { layout: vertical; }
    #main.portrait OfficeView { height: 1fr; }
    #main.sidebar-overlay #sidebar { overlay: screen; position: absolute; }
    """

    BINDINGS = [
        Binding("t", "toggle_sidebar", "Sidebar"),
        Binding("u", "choose_ui", "UI"),  # early, so a narrow footer still shows it (#210)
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
        settings: ReaderSettings | None = None,
        live: bool = True,
        lead: str | None = None,
        fps: int | None = None,
        sprites: Sprites | None = None,
        state: OfficeState | None = None,
    ) -> None:
        super().__init__()
        self.project = (project or Path.cwd()).resolve()
        self.ville = ville
        self.settings = settings or load_settings(self.project)
        self.ville = getattr(self.settings, 'name', '') or ville
        self.live = live
        self.carried = state is not None  # opened by a UI switch: keep the other UI's state
        if state is not None:
            self.reader, self.world, self.timeline = state.reader, state.world, state.timeline
            self.category_scheme, self.categorized_timeline = state.category_scheme, state.categorized_timeline
            self.attention_rules, self.sprites, self.fps = state.attention_rules, state.sprites, state.fps
            self._worktree_entries = state.worktree_entries
            self._dismissed_worktrees = state.dismissed_worktrees
            self._worktree_seen_at = state.worktree_seen_at
            self.reader.board_wake = asyncio.Event()  # the old one belongs to the last app's event loop
        else:
            self.reader = EventReader(self.project, self.settings)
            self.timeline = TimelineStore(self.project, **(getattr(self.settings, 'timeline', None) or {}))
            self.category_scheme = CategoryScheme.load(self.settings) if getattr(self.settings, 'work_categories', False) else None
            self.categorized_timeline = CategorizedTimeline(self.timeline) if getattr(self.settings, 'work_categories', False) else None
            self.attention_rules = AttentionRules()
            self.world = make_world(self.settings, lead)
            self.sprites = sprites or Sprites.from_settings(self.settings)
            self.fps = fps if fps is not None else getattr(self.settings, "fps", DEFAULT_FPS)
            self._worktree_entries: dict[str, WorktreeStatus] = {}
            self._dismissed_worktrees: set[str] = set()
            self._worktree_seen_at: dict[str, datetime] = {}
        self.world.set_shape(self.office_shape(self.world))  # after a switch: this UI's office
        self.reader.snapshot = self.load_snapshot
        self._sidebar_visible: bool | None = None  # None follows available space
        self._frame_timer = None
        self._last_frame = time.monotonic()
        self._worktree_task: asyncio.Task[None] | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Container(id="main"):
            yield OfficeView(self.world, self.sprites, pet_colors=getattr(self.settings, 'pet_colors', {}),
                             roster=roster(self.settings),
                             terminal_colors=getattr(self.settings, 'theme', 'night') == 'green-screen')
            with Vertical(id="sidebar"):
                yield AttentionPanel()
                yield TeamPanel()
                yield BoardPanel()
                yield TimelinePanel()
        yield Footer()

    def on_mount(self) -> None:
        self.title = f"{self.ville} · {self.project.name}"
        self._apply_layout(self.size.width, self.size.height)
        self.timeline.maintain()
        self.set_interval(3600, self.timeline.maintain)
        records = self.timeline.read()
        if not self.carried:  # a switch brings its Attention items along
            self.attention_rules.restore(records)
        self._show_history(records)
        self._show_attention()
        self._start_timer()
        self.apply_theme()
        if getattr(self.settings, 'ui_notice', ''):
            self.notify(self.settings.ui_notice, title="Office UI", timeout=6)
        if self.carried:
            self.load_snapshot(list(self.reader.agents.values()), list(self.reader.cards.values()))
        elif getattr(self.settings, 'demo', False):
            agents, cards = self.demo_data()
            self.reader.update_agents(agents)
            self.reader.cards = {card.id: card for card in cards}
            self.load_snapshot(agents, cards)
        if self.live:
            self.run_worker(self.reader.run(self.handle_event), name="live-data")
        if not self.carried:
            self._schedule_worktree_refresh()

    def office_shape(self, world: World) -> TeamShape:
        """The classic office draws a lead team as today's office, never as four rooms."""
        return LeadShape() if isinstance(world.shape, RoomsShape) else world.shape

    def office_state(self) -> OfficeState:
        """This office's data, for the UI that takes over."""
        return OfficeState(self.reader, self.world, self.timeline, self.category_scheme, self.categorized_timeline,
                           self.attention_rules, self.sprites, self.fps,
                           self._worktree_entries, self._dismissed_worktrees, self._worktree_seen_at)

    def action_choose_ui(self) -> None:
        """u: pick Classic or Workspace; Enter switches at once."""
        if isinstance(self.screen, UiChooser):
            return
        self.push_screen(UiChooser(getattr(self.settings, 'ui', 'classic')), self._ui_chosen)

    def _ui_chosen(self, ui: str | None) -> None:
        if ui is not None and ui != getattr(self.settings, 'ui', 'classic'):
            self.exit(UiSwitch(ui))

    def demo_data(self) -> tuple[list[Agent], list[Card]]:
        from tomville.core.status import demo_data
        return demo_data()

    def apply_theme(self) -> None:
        if getattr(self.settings, 'theme', 'night') == 'game-boy':
            self.theme = 'textual-light'
        elif getattr(self.settings, 'theme', 'night') == 'green-screen':
            self.theme = 'ansi-dark'  # Textual 8 has no 'textual-ansi' (#206)

    def _start_timer(self) -> None:
        if self._frame_timer is not None:
            self._frame_timer.stop()
        self._last_frame = time.monotonic()
        self._frame_timer = self.set_interval(1 / self.fps, self._frame)

    def _frame(self) -> None:
        now = time.monotonic()
        self.world.tick(min(now - self._last_frame, MAX_DT))
        self._last_frame = now
        self._flush_notes()
        for view in self.query(OfficeView):  # none left while the app shuts down
            if view.needs_refresh(self._effective_fps(view.size.width, view.size.height)):
                view.refresh()

    def _effective_fps(self, width: int, height: int) -> int:
        """The redraw rate for an office this size; `fps` itself (the setting) is unchanged."""
        cells = max(0, width) * max(0, height)
        if cells >= HUGE_OFFICE_CELLS:
            return min(self.fps, MAX_HUGE_RENDER_FPS)
        if cells >= LARGE_OFFICE_CELLS:
            return min(self.fps, MAX_LARGE_RENDER_FPS)
        return self.fps

    def _flush_notes(self) -> None:
        for note in self.sprites.take_notes():
            for log in self.query(TimelinePanel):
                log.write(note)

    def action_cycle_style(self) -> None:
        self.notify(f"{self.sprites.cycle_style()} sprites", title="Style", timeout=2)

    def on_unmount(self) -> None:
        if self._frame_timer is not None:
            self._frame_timer.stop()
        if self._worktree_task is not None and not self._worktree_task.done():
            self._worktree_task.cancel()

    def action_cycle_fps(self) -> None:
        i = FPS_CHOICES.index(self.fps) if self.fps in FPS_CHOICES else -1
        self.fps = FPS_CHOICES[(i + 1) % len(FPS_CHOICES)]
        self._start_timer()
        self.notify(f"{self.fps} fps", title="Frame rate", timeout=2)

    def on_resize(self, event: Resize) -> None:
        self._apply_layout(event.size.width, event.size.height)
        # After a pane split closes, Textual may draw the old office size until something else
        # changes (forever in --still mode). Rebuild once the layout has settled. From #125.
        self.call_after_refresh(self._restore_office_layout)

    def _restore_office_layout(self) -> None:
        for office in self.query(OfficeView):
            office.world.resize(office.size.width, office.size.height)
            office.refresh()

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
        self.notify("Enter opens attention · ↑/↓ selects · q quit · t sidebar · G board interval · u office UI · ? help.",
                    title="Keys")

    def action_attention_previous(self) -> None:
        self.query_one(AttentionPanel).move(-1)

    def action_attention_next(self) -> None:
        self.query_one(AttentionPanel).move(1)

    def action_open_attention(self) -> None:
        item = self.query_one(AttentionPanel).selected_item()
        if item is None:
            return
        if item.id.startswith("worktree:"):
            self.open_worktree_prune(item)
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

    def open_worktree_prune(self, item: AttentionItem) -> None:
        """Open the yes/no dialog for a merged worktree Attention item."""
        entry = self._worktree_entries.get(item.id)
        if entry is None:
            self._show_attention()
            return
        if isinstance(self.screen, WorktreePruneDialog):
            return
        self.push_screen(
            WorktreePruneDialog(entry),
            lambda confirmed: self._handle_worktree_prune(item.id, entry, confirmed),
        )

    def _handle_worktree_prune(self, key: str, entry: WorktreeStatus, confirmed: bool | None) -> None:
        if confirmed is None:
            return
        if not confirmed:
            self._dismissed_worktrees.add(str(entry.path))
            self._worktree_entries.pop(key, None)
            self._show_attention()
            return
        ok, message = worktrees.remove_worktree(self.project, entry)
        self._worktree_entries.pop(key, None)
        if ok:
            self._write_timeline([Text(f"{datetime.now().astimezone():%H:%M:%S} {message}")])
            self.notify(message, title="Worktree removed")
        else:
            self.notify(message, title="Worktree kept")
        self._show_attention()

    def _schedule_worktree_refresh(self) -> None:
        if (getattr(self.settings, "demo", False)
                or getattr(self.settings, "worktrees_prune", "ask") == "never"
                or not (self.project / ".git").exists()):
            return
        if self._worktree_task is not None and not self._worktree_task.done():
            return
        self._worktree_task = asyncio.create_task(self.refresh_worktrees())

    async def refresh_worktrees(self) -> None:
        """Find merged extra worktrees off the UI thread and update Attention (or auto-prune)."""
        prune = getattr(self.settings, "worktrees_prune", "ask")
        if prune == "never" or getattr(self.settings, "demo", False) or not (self.project / ".git").exists():
            self._worktree_entries.clear()
            if self.is_mounted:
                self._show_attention()
            return
        try:
            entries = await asyncio.to_thread(worktrees.find_worktrees, self.project, self.settings)
        except (OSError, subprocess.SubprocessError):
            return
        if prune == "auto":
            for entry in entries:
                if not entry.removable:
                    continue
                ok, message = await asyncio.to_thread(worktrees.remove_worktree, self.project, entry)
                if ok and self.is_mounted:
                    self._write_timeline([Text(f"{datetime.now().astimezone():%H:%M:%S} {message}")])
                    self.notify(message, title="Worktree pruned")
            self._worktree_entries.clear()
        else:
            updated: dict[str, WorktreeStatus] = {}
            for entry in entries:
                if entry.removable and str(entry.path) not in self._dismissed_worktrees:
                    key = f"worktree:{entry.path}"
                    self._worktree_seen_at.setdefault(key, datetime.now(timezone.utc))
                    updated[key] = entry
            self._worktree_entries = updated
        if self.is_mounted:
            self._show_attention()

    def action_board_interval(self):
        choices = (15, 30, 60, 120)
        current = self.reader.settings.check_seconds
        self.reader.settings.check_seconds = next((n for n in choices if n > current), choices[0])
        self.reader.board_wake.set()
        self.query_one(BoardPanel).border_title = f"Board · {self.reader.settings.check_seconds:g} s"
        self.notify(f"Board check: {self.reader.settings.check_seconds} s")

    def load_snapshot(self, agents: list[Agent], cards: list[Card]) -> None:
        """The reader's first state: pets and cards appear in place, with no handovers."""
        self.world.load(agents, cards)
        self._show_state()
        self._show_attention()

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
        self._write_timeline(self._record(event))
        self.world.apply(event)
        self._show_attention()
        self._show_state()
        if isinstance(event, CardChanged) and event.card.column is Column.DONE and event.old_column is not Column.DONE:
            self._schedule_worktree_refresh()

    def _record(self, event: Event) -> list[Text]:
        """Log one event (and what it resolves) to the timeline and Attention; its timeline lines."""
        record = normalize(event, self.reader.agents, getattr(self.reader.settings, "source", "github"))
        categorized = None
        if self.categorized_timeline is not None:
            categorized = categorize(record, event, self.category_scheme,
                                     getattr(self.reader.board, 'categories', {}),
                                     {name: spec.work_category for name, spec in self.reader.settings.agents.items()
                                      if spec.work_category is not None})
            self.categorized_timeline.append(categorized)
        else:
            self.timeline.append(record)
        resolved = self.attention_rules.apply(record)
        category = categorized.category if categorized is not None else None
        lines = [self._timeline_line(record, category)]
        if resolved and record.type.value != "resolved":
            for item in resolved:
                resolution = resolution_record(item, record)
                if categorized is not None:
                    self.categorized_timeline.append(CategorizedEvent(resolution, categorized.category, categorized.inferred))
                else:
                    self.timeline.append(resolution)
                self.attention_rules.apply(resolution)
                lines.append(self._timeline_line(resolution, category))
        return lines

    def _timeline_line(self, record: TimelineEvent, category: str | None = None) -> Text:
        return Text(f"{record.time.astimezone():%H:%M:%S} {record.message}")

    def _write_timeline(self, lines: list[Text]) -> None:
        timeline = self.query_one(TimelinePanel)
        for line in lines:
            timeline.write(line)

    def _show_history(self, records: list[TimelineEvent]) -> None:
        """The timeline as the office opens."""
        self._write_timeline([self._timeline_line(record) for record in records])
        if not records:
            self.query_one(TimelinePanel).write("Office open. Waiting for agents…")

    def _worktree_attention_items(self) -> list[AttentionItem]:
        if getattr(self.settings, "worktrees_prune", "ask") != "ask":
            return []
        return [
            AttentionItem(
                id=key,
                agent=None,
                task_id=None,
                reason=f"Merged: remove worktree {entry.path.name}?",
                created_at=self._worktree_seen_at.get(key, datetime.now(timezone.utc)),
                pane_id=None,
                url=None,
                severity=Severity.NORMAL,
            )
            for key, entry in sorted(self._worktree_entries.items())
        ]

    def attention_items(self) -> list[AttentionItem]:
        combined = [*self.attention_rules.ordered(), *self._worktree_attention_items()]
        return sorted(combined, key=lambda item: (-self.attention_rules.PRIORITY[item.severity], item.created_at, item.id))

    def _show_attention(self) -> None:
        items = self.attention_items()
        self.world.set_attention(items)
        self.query_one(AttentionPanel).set_items(items, team_missing=self.team_missing())

    def team_missing(self) -> bool:
        """Whether this office has a configured team but none of its agents is present."""
        configured = set(getattr(self.settings, 'agents', None) or {})
        running = {name for name, pet in self.world.pets.items() if not pet.leaving}
        return bool(configured) and not configured.intersection(running) and not getattr(self.settings, 'demo', False)

    def _show_state(self) -> None:
        office = self.query_one(OfficeView)
        team = Text("\n").join(Text.assemble((a.name, office.name_style(a.name) or ""), f"  {a.kind}  {a.status}")
                               for a in self.reader.agents.values())
        self.query_one(TeamPanel).update(team or "No agents yet")
        board = self.query_one(BoardPanel)
        board.border_title = f"Board · {self.reader.settings.check_seconds:g} s"
        text = "\n".join(f"{c.id} {c.column} {c.title}" + (f" ({c.agent})" if c.agent else "") for c in sorted(self.reader.cards.values(), key=lambda c: list(Column).index(c.column))) or "No cards yet"
        if self.reader.offline_since:
            text = f"offline since {self.reader.offline_since:%H:%M:%S} UTC\n" + text
        board.update(Text(text))
