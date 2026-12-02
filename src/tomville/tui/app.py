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
from textual.containers import Container, Vertical, VerticalScroll
from textual.widgets import Footer, Header, RichLog, Static

from tomville.core.sprites import Sprites
from tomville.core.world import World
from tomville.tui.office import OfficeView

# Terminal cells are roughly twice as tall as they are wide.
MIN_OFFICE_WIDTH = 30
MIN_OFFICE_HEIGHT = 10
MIN_SIDEBAR_HEIGHT = 18  # Attention 4 + Team 5 + Board 3 + Timeline 6 (including borders)

FPS_CHOICES = (5, 10, 15, 30)
DEFAULT_FPS = 10
MAX_DT = 0.5  # a stalled frame never makes pets jump across the office


class TeamPanel(Static):
    DEFAULT_CSS = """
    TeamPanel { height: 1fr; min-height: 5; max-height: 8; border: round $secondary; padding: 0 1; }
    """

    def on_mount(self) -> None:
        self.border_title = "Team"
        self.update("No agents yet")

    def set_agents(self, agents, colors, categories, pets=None) -> None:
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
        yield Header()
        with Container(id="main"):
            yield OfficeView(self.world, self.sprites)
            with Vertical(id="sidebar"):
                yield AttentionPanel()
                yield TeamPanel()
                yield BoardPanel()
                yield TimelinePanel()
        yield Footer()

    def on_mount(self) -> None:
        self.title = f"{self.ville} · {self.project.name}"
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
        if getattr(self.settings, 'theme', 'night') == 'game-boy':
            self.theme = 'textual-light'
        elif getattr(self.settings, 'theme', 'night') == 'green-screen':
            self.theme = 'textual-ansi'
        if getattr(self.settings, 'demo', False):
            from tomville.core.status import demo_data
            agents, cards = demo_data()
            self.reader.update_agents(agents)
            self.reader.cards = {card.id: card for card in cards}
            self.load_snapshot(agents, cards)
        if self.live:
            self.run_worker(self.reader.run(self.handle_event), name="live-data")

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
            view.refresh()

    def _flush_notes(self) -> None:
        for note in self.sprites.take_notes():
            for log in self.query(TimelinePanel):
                log.write(note)

    def action_cycle_style(self) -> None:
        self.notify(f"{self.sprites.cycle_style()} sprites", title="Style", timeout=2)

    def on_unmount(self) -> None:
        if self._frame_timer is not None:
            self._frame_timer.stop()

    def action_cycle_fps(self) -> None:
        i = FPS_CHOICES.index(self.fps) if self.fps in FPS_CHOICES else -1
        self.fps = FPS_CHOICES[(i + 1) % len(FPS_CHOICES)]
        self._start_timer()
        self.notify(f"{self.fps} fps", title="Frame rate", timeout=2)

    def on_resize(self, event) -> None:
        self._apply_layout(event.size.width, event.size.height)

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
        self.notify("Enter opens attention · ↑/↓ selects · q quit · t sidebar · G board interval · ? help.", title="Keys")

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

    def _show_attention(self) -> None:
        items = self.attention_rules.ordered()
        self.world.set_attention(items)
        self.query_one(AttentionPanel).set_items(items)

    def _show_state(self) -> None:
        colors = self.world.agent_colors
        categories = self.world.agent_categories
        self.query_one(TeamPanel).set_agents(self.reader.agents, colors, categories, self.world.pets)
        board = self.query_one(BoardPanel)
        board.border_title = f"Board · {self.reader.settings.check_seconds:g} s"
        text = Text()
        cards = sorted(self.reader.cards.values(), key=lambda c: list(Column).index(c.column))
        for index, card in enumerate(cards):
            if index:
                text.append("\n")
            text.append(f"{card.id} {card.column.value} {card.title}")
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
