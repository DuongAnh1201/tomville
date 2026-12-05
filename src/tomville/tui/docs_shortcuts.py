"""The Docs app's shortcut legend, generated from its screens' bindings."""
from __future__ import annotations

import re
import sys

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Input, Static, TextArea

KEYS = Binding('question_mark', 'app.shortcuts', 'Keys', key_display='?', priority=True)

# Only keys handled by widgets/events (rather than screen bindings) live here.
EXTRAS: dict[str, tuple[tuple[str, str], ...]] = {
    'Browse': (('↑ / ↓', 'Move through docs'), ('Enter', 'Open doc (in Recently deleted: restore it)')),
    'NewDoc': (('Enter', 'Create'),),
    'Clash': (('Buttons', 'Merge with markers / Reload theirs / Cancel'),),
    'Resolve': (('Buttons', 'Ours / Theirs / Both / Write it…'),),
    'Shortcuts': (('↑ / ↓', 'Scroll through shortcuts'),),
    'Search': (('Type', 'Search as you type'), ('Enter', 'Go to the results; on a result, open it at its section')),
    'MoveDoc': (('Enter', 'Move'),),
}
DETAILS = {
    ('Browse', 'edit'): 'whole doc; outline section when focused; ⚠ opens Resolve',
    ('Editor', 'close'): 'asks if unsaved',
    ('Editor', 'preview'): 'on/off',
    ('Resolve', 'close'): 'asks if choices are unsaved',
    ('Browse', 'move'): 'Team notes; history follows',
    ('Browse', 'delete'): 'asks first; restore from Recently deleted',
}
LABELS = {'Browse': 'Browse', 'Editor': 'Editor', 'Clash': 'Clash screen', 'History': 'History',
          'Resolve': 'Resolve', 'NewDoc': 'New doc', 'EditPiece': 'Write a resolution', 'Ask': 'Confirm',
          'Search': 'Search', 'MoveDoc': 'Move or rename', 'Shortcuts': 'Shortcuts'}


class KeysInput(Input):
    BINDINGS = [Binding('enter', 'submit', 'Submit')]

    def check_consume_key(self, key: str, character: str | None = None) -> bool:
        return key != 'question_mark' and super().check_consume_key(key, character)


class KeysTextArea(TextArea):
    def check_consume_key(self, key: str, character: str | None = None) -> bool:
        return key != 'question_mark' and super().check_consume_key(key, character)


def screen_types(app: App) -> list[tuple[str, type[App] | type[Screen]]]:
    """Include screens in loaded docs_* modules, including screens added by later app work."""
    found: dict[str, type[App] | type[Screen]] = {'Browse': type(app)}
    for name, module in tuple(sys.modules.items()):
        if not name.startswith('tomville.tui.docs_') or module is None:
            continue
        for value in vars(module).values():
            if isinstance(value, type) and value.__module__ == name and issubclass(value, Screen):
                found[value.__name__] = value
    order = list(LABELS)
    return sorted(found.items(), key=lambda pair: (order.index(pair[0]) if pair[0] in order else len(order), pair[0]))


def shortcut_lines(screen: type[App] | type[Screen], name: str) -> list[tuple[str, str]]:
    """Every described binding, including hidden ones, plus the few non-binding controls."""
    lines = list(EXTRAS.get(name, ()))
    for binding in Binding.make_bindings(screen.BINDINGS):
        if not binding.description:
            continue
        key = binding.key_display or {'escape': 'Esc', 'question_mark': '?', 'slash': '/'}.get(binding.key, binding.key)
        if key.startswith('ctrl+'):
            key = 'Ctrl-' + key[5:].upper()
        detail = DETAILS.get((name, binding.action))
        description = binding.description + (f' — {detail}' if detail else '')
        lines.append((key, description))
    return lines


def legend(app: App) -> Text:
    text = Text()
    for name, screen in screen_types(app):
        label = LABELS.get(name, re.sub(r'(?<!^)(?=[A-Z])', ' ', name))
        text.append(label + '\n', style='bold')
        for key, description in shortcut_lines(screen, name):
            text.append(f'  {key:<12}', style='bold cyan')
            text.append(description + '\n')
        text.append('\n')
    return text


class Shortcuts(ModalScreen):
    DEFAULT_CSS = """
    Shortcuts { align: center middle; }
    Shortcuts > Vertical { width: 96; max-width: 100%; height: 90%; border: thick $primary;
                           background: $surface; padding: 0 1; }
    Shortcuts #keys-title { height: 1; text-style: bold; }
    Shortcuts #keys-scroll { height: 1fr; }
    Shortcuts #keys-text { height: auto; }
    """
    BINDINGS = [Binding('escape', 'close', 'Close', priority=True), KEYS]

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static('Shortcuts · grouped by where the key works', id='keys-title')
            with VerticalScroll(id='keys-scroll', can_focus=True):
                yield Static(legend(self.app), id='keys-text', markup=False)
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.query_one('#keys-scroll', VerticalScroll).focus()

    def action_close(self) -> None:
        self.dismiss()
