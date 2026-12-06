"""The Office UI chooser (#210): press u, pick Classic or Workspace with the arrows.

Shared by both UIs. Enter closes it with the chosen UI, Esc with None. The app then
exits with a `UiSwitch`, and `tui.switch.run_office` opens the other UI on the same
agents, board, timeline and Needs Attention items, and saves the choice.
"""
from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from tomville.core.settings import UI_CHOICES

UI_NAMES = {"classic": "Classic", "workspace": "Workspace"}


@dataclass(frozen=True)
class UiSwitch:
    """What an office app returns when it should give way to the other UI."""

    ui: str


class UiChooser(ModalScreen[str | None]):
    """`Office UI:  ◀ Classic  ·  Workspace ▶`, the current UI marked."""

    CSS = """
    UiChooser { align: center middle; background: $background 60%; }
    #ui-dialog { width: auto; min-width: 44; max-width: 95%; height: auto; border: round $accent;
                 background: $surface; padding: 0 2; }
    #ui-choices { width: auto; content-align: center middle; }
    #ui-hint { width: auto; color: $text-muted; }
    """
    BINDINGS = [
        Binding("left", "move(-1)", show=False, priority=True),
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("right", "move(1)", show=False, priority=True),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("enter", "choose", show=False, priority=True),
        Binding("escape", "close", show=False),
        Binding("u", "close", show=False),
    ]

    def __init__(self, current: str) -> None:
        super().__init__()
        self.current = current if current in UI_CHOICES else UI_CHOICES[0]
        self.selected = UI_CHOICES.index(self.current)

    def compose(self) -> ComposeResult:
        with Vertical(id="ui-dialog"):
            yield Static(id="ui-choices")
            yield Static("←/→ choose · Enter switch · Esc close", id="ui-hint")

    def on_mount(self) -> None:
        self.query_one("#ui-dialog").border_title = "Office UI"
        self._render_choices()

    def choices_text(self) -> Text:
        text = Text("Office UI:  ◀ ")
        for index, ui in enumerate(UI_CHOICES):
            if index:
                text.append("  ·  ")
            label = UI_NAMES[ui] + (" ✓" if ui == self.current else "")
            text.append(f" {label} ", style="bold reverse" if index == self.selected else "")
        text.append(" ▶")
        return text

    def _render_choices(self) -> None:
        self.query_one("#ui-choices", Static).update(self.choices_text())

    @property
    def choice(self) -> str:
        return UI_CHOICES[self.selected]

    def action_move(self, step: int) -> None:
        self.selected = (self.selected + step) % len(UI_CHOICES)
        self._render_choices()

    def action_choose(self) -> None:
        self.dismiss(self.choice)

    def action_close(self) -> None:
        self.dismiss(None)
