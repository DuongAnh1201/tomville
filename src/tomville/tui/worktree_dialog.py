"""Shared confirmation modal for pruning a merged worktree in Classic and Workspace UIs."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from tomville.core.worktrees import WorktreeStatus


class WorktreePruneDialog(ModalScreen[bool | None]):
    """Ask before removing a clean extra worktree and its merged branch."""

    CSS = """
    WorktreePruneDialog { align: center middle; background: $background 60%; }
    #worktree-dialog { width: 72; max-width: 95%; height: auto; border: round $warning;
                       background: $surface; padding: 1 2; }
    #worktree-question { height: auto; margin-bottom: 1; }
    #worktree-buttons { width: auto; height: auto; align: center middle; margin-bottom: 1; }
    #worktree-buttons Button { margin: 0 1; }
    #worktree-hint { color: $text-muted; content-align: center middle; }
    """
    BINDINGS = [
        Binding("y", "yes", show=False, priority=True),
        Binding("n", "no", show=False, priority=True),
        Binding("escape", "cancel", show=False),
        Binding("left", "focus_previous", show=False),
        Binding("right", "focus_next", show=False),
    ]

    def __init__(self, entry: WorktreeStatus) -> None:
        super().__init__()
        self.entry = entry

    def compose(self) -> ComposeResult:
        label = f"PR #{self.entry.pr} merged" if self.entry.pr is not None else "merged"
        question = f"Remove worktree {self.entry.path} and branch {self.entry.branch} ({label})?"
        with Vertical(id="worktree-dialog"):
            yield Static(question, id="worktree-question")
            with Horizontal(id="worktree-buttons"):
                yield Button("No", id="worktree-no", variant="default")
                yield Button("Yes, remove", id="worktree-yes", variant="error")
            yield Static("y remove · n keep · Esc cancel", id="worktree-hint")

    def on_mount(self) -> None:
        self.query_one("#worktree-dialog", Vertical).border_title = "Remove merged worktree?"
        self.query_one("#worktree-no", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "worktree-yes")

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)

    def action_cancel(self) -> None:
        self.dismiss(None)
