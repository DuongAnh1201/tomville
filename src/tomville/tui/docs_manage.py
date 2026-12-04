"""Docs app screens for finding and tidying docs (M21): Search and Move/Rename.

Search uses `docs.search_docs`, moves use `docs.move_doc` (history and conflict marks follow the doc),
so the app does what `tmv doc search` / `tmv doc move` do.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, Footer, Input, Label, OptionList, Select, Static
from textual.widgets.option_list import Option

from tomville.core import docs
from tomville.tui.docs_shortcuts import KEYS, KeysInput

if TYPE_CHECKING:
    from tomville.tui.docs_app import Place

MAX_RESULTS = 200


def search_place(place: Place, roots: tuple[str, ...], text: str) -> list[dict]:
    """Matches in every folder of the place (Project docs leave notes/ to Team notes), one per line."""
    results, seen = [], set()
    for folder in place.folders:
        for row in docs.search_docs(place.root, roots, text, folder):
            if place.key == 'project' and Path(row['path']).parts[:1] == (docs.NOTES,):
                continue
            key = (row['path'], row['line'])
            if key not in seen:
                seen.add(key)
                results.append(row)
    return results


def result_label(row: dict, text: str) -> Text:
    label = Text(row['path'], style='bold')
    if row['section']:
        label.append(' › ' + ' › '.join(part.strip() for part in row['section'].split(docs.SEPARATOR)))
    line = row['text'].strip()
    label.append(f"\n  {row['line']}: ", style='dim')
    start = line.casefold().find(text.casefold())
    if start < 0:
        label.append(line)
    else:
        label.append(line[:start])
        label.append(line[start:start + len(text)], style='reverse')
        label.append(line[start + len(text):])
    return label


class Search(ModalScreen):
    """Type to search the current place; Enter on a result dismisses with it (the app opens it)."""

    DEFAULT_CSS = """
    Search { align: center middle; }
    Search > VerticalScroll { width: 90%; height: 90%; border: thick $primary; background: $surface; padding: 0 1; }
    Search #results { height: 1fr; }
    Search #count { color: $text-muted; }
    """
    BINDINGS = [KEYS, Binding('escape', 'cancel', 'Close search')]

    def __init__(self, place: Place, roots: tuple[str, ...], text: str = '') -> None:
        super().__init__()
        self.place, self.roots, self.first = place, roots, text
        self.results: list[dict] = []
        self.timer: Timer | None = None

    def compose(self) -> ComposeResult:
        with VerticalScroll() as box:
            box.border_title = f'Search {self.place.label}'
            yield KeysInput(self.first, placeholder='a word or phrase (Enter: go to the results)', id='query', compact=True)
            yield Static(id='count')
            yield OptionList(id='results')
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.query_one('#query', Input).focus()
        if self.first:
            self.run_search()

    def on_input_changed(self, event: Input.Changed) -> None:
        if self.timer:
            self.timer.stop()
        self.timer = self.set_timer(0.25, self.run_search)  # wait for a pause in typing

    def run_search(self) -> None:
        text = self.query_one('#query', Input).value
        results = self.query_one('#results', OptionList)
        results.clear_options()
        if not text.strip():
            self.results = []
            self.query_one('#count', Static).update('')
            return
        try:
            self.results = search_place(self.place, self.roots, text)
        except docs.DocError as exc:
            self.results = []
            self.query_one('#count', Static).update(Text(str(exc), style='red'))
            return
        shown = self.results[:MAX_RESULTS]
        results.add_options([Option(result_label(row, text), id=str(i)) for i, row in enumerate(shown)])
        more = f' (first {MAX_RESULTS} shown)' if len(self.results) > MAX_RESULTS else ''
        self.query_one('#count', Static).update(
            f'{len(self.results)} match(es){more}' if self.results else 'No matches.')

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self.timer:
            self.timer.stop()
        self.run_search()
        if self.results:
            results = self.query_one('#results', OptionList)
            results.highlighted = 0
            results.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()  # not the app's Places list
        self.dismiss(self.results[int(event.option.id)])

    def action_cancel(self) -> None:
        self.dismiss(None)


class MoveDoc(ModalScreen):
    """A new file name, place and folder for the open doc. Dismisses with (place key, new path) or None."""

    DEFAULT_CSS = """
    MoveDoc { align: center middle; }
    MoveDoc > VerticalScroll { width: 72; height: auto; max-height: 100%; border: thick $primary;
                               background: $surface; padding: 0 2; }
    MoveDoc Label { margin-top: 1; }
    MoveDoc #target { color: $text-muted; margin-top: 1; }
    MoveDoc #problem { color: $error; height: auto; }
    MoveDoc Horizontal { height: auto; }
    """
    BINDINGS = [KEYS, Binding('escape', 'cancel', 'Cancel')]

    def __init__(self, places: dict[str, Place], place_key: str, folders: dict[str, list[str]], rel: str) -> None:
        super().__init__()
        self.places, self.place_key, self.folders, self.rel = places, place_key, folders, rel
        parts = Path(rel).parts[1:] if place_key == 'notes' else Path(rel).parts
        self.folder, self.file_name = '/'.join(parts[:-1]), Path(rel).stem

    def compose(self) -> ComposeResult:
        with VerticalScroll() as box:
            box.border_title = f'Move or rename {self.rel}'
            yield Label('File name (without .md)')
            yield KeysInput(self.file_name, id='name', compact=True)
            yield Label('Place')
            yield Select([(p.label, p.key) for p in self.places.values() if p.key in ('notes', 'project')],
                         value=self.place_key, allow_blank=False, id='place', compact=True)
            yield Label('Folder: pick one, or type a new name (empty = the top)')
            yield Select([(name, name) for name in self.folders.get(self.place_key, [])], prompt='existing folders',
                         id='folders', compact=True)
            yield KeysInput(self.folder, placeholder='e.g. m21/checks', id='folder', compact=True)
            yield Static(id='target')
            yield Static(id='problem')
            with Horizontal():
                yield Button('Move', id='move', variant='primary', compact=True)
                yield Button('Cancel', id='cancel', compact=True)
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.show_target()
        self.query_one('#name', Input).focus()

    def target(self) -> tuple[str, str]:
        key = self.query_one('#place', Select).value
        name = self.query_one('#name', Input).value.strip().removesuffix('.md')
        folder = self.query_one('#folder', Input).value.strip().strip('/')
        if not name or '/' in name or name in ('.', '..'):
            raise docs.DocError('the file name is one plain name, like "check-notes"; use the folder field for folders')
        if Path(folder).is_absolute() or '..' in Path(folder).parts:
            raise docs.DocError('the folder must be a plain name inside the place, like "m21/checks"')
        base = Path(docs.NOTES) if key == 'notes' else Path('.')
        return key, (base / folder / f'{name}.md').as_posix().removeprefix('./')

    def show_target(self) -> None:
        try:
            _, path = self.target()
            self.query_one('#target', Static).update(Text(f'{self.rel} → {path}'))
        except docs.DocError as exc:
            self.query_one('#target', Static).update(Text(str(exc)))

    def on_input_changed(self, event: Input.Changed) -> None:
        self.show_target()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == 'place':
            self.query_one('#folders', Select).set_options(
                [(name, name) for name in self.folders.get(str(event.value), [])])
        elif event.select.id == 'folders' and isinstance(event.value, str):
            self.query_one('#folder', Input).value = event.value
        self.show_target()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.move()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.move() if event.button.id == 'move' else self.dismiss(None)

    def move(self) -> None:
        try:
            key, path = self.target()
        except docs.DocError as exc:
            self.query_one('#problem', Static).update(str(exc))
            return
        if path == self.rel:
            self.query_one('#problem', Static).update('That is where it is already.')
            return
        if key != self.place_key:
            self.query_one('#problem', Static).update(
                'Moving between Team notes and Project docs happens on a branch with a PR, not in the app.')
            return
        self.dismiss((key, path))

    def action_cancel(self) -> None:
        self.dismiss(None)
