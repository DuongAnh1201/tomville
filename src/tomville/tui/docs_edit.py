"""Docs app screens for writing (M21): New, Edit with safe save, the clash screen and a yes/no question.

Every write goes through `core/docs.py` (`new_doc`, `edit_doc`), so the lock, the 3-way merge,
conflict marks and the change log are the same as for `tmv doc new` / `tmv doc edit`.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import TYPE_CHECKING

from rich.syntax import Syntax
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Label, Markdown, Select, Static

from tomville.core import docs
from tomville.tui.docs_shortcuts import KEYS, KeysInput as Input, KeysTextArea as TextArea

if TYPE_CHECKING:
    from tomville.tui.docs_app import Place


def slug(title: str) -> str:
    """`Check the Repro!` → `check-the-repro`."""
    return re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-') or 'doc'


def writers_since(state: Path, rel: str, base: str, skip_last: bool = False) -> list[str]:
    """Who changed `rel` after version `base`, oldest first (reads the change log)."""
    entries = docs.log_by_path(state).get(rel, [])
    if skip_last and entries:
        entries = entries[:-1]
    names: list[str] = []
    for entry in reversed(entries):
        if entry['after'] == base:
            break
        if entry['op'] != 'seen' and entry['who'] not in names:
            names.insert(0, entry['who'])
    return names


class Ask(ModalScreen[bool]):
    """A yes/no question."""

    DEFAULT_CSS = """
    Ask { align: center middle; }
    Ask > Vertical { width: 60; height: auto; border: thick $warning; background: $surface; padding: 1 2; }
    Ask Horizontal { height: auto; margin-top: 1; }
    Ask Button { margin-right: 2; }
    """
    BINDINGS = [KEYS, Binding('y', 'answer(True)', 'Yes'), Binding('n,escape', 'answer(False)', 'No')]

    def __init__(self, question: str, yes: str = 'Yes', no: str = 'No') -> None:
        super().__init__()
        self.question, self.yes, self.no = question, yes, no

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.question)
            with Horizontal():
                yield Button(self.yes, id='yes', variant='error')
                yield Button(self.no, id='no', variant='primary')
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.query_one('#no', Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == 'yes')

    def action_answer(self, value: bool) -> None:
        self.dismiss(value)


class NewDoc(ModalScreen):
    """Title, place and folder for a new doc. Dismisses with (place key, path, title) or None."""

    DEFAULT_CSS = """
    NewDoc { align: center middle; }
    NewDoc > VerticalScroll { width: 72; height: auto; max-height: 100%; border: thick $primary;
                              background: $surface; padding: 0 2; }
    NewDoc Label { margin-top: 1; }
    NewDoc #target { color: $text-muted; margin-top: 1; }
    NewDoc #problem { color: $error; height: auto; }
    NewDoc Horizontal { height: auto; }
    NewDoc Button { margin-right: 2; }
    """
    BINDINGS = [KEYS, Binding('escape', 'cancel', 'Cancel')]

    def __init__(self, places: dict[str, Place], place_key: str, folders: dict[str, list[str]], folder: str = '') -> None:
        super().__init__()
        self.places, self.place_key = places, place_key
        self.folders, self.folder = folders, folder

    def compose(self) -> ComposeResult:
        with VerticalScroll() as box:  # compact widgets: it fits the tablet's ~24 rows
            box.border_title = 'New doc'
            yield Label('Title')
            yield Input(placeholder='Check notes', id='title', compact=True)
            yield Label('Place')
            yield Select([(p.label, p.key) for p in self.places.values() if p.key in ('notes', 'project')],
                         value=self.place_key if self.place_key in ('notes', 'project') else 'notes',
                         allow_blank=False, id='place', compact=True)
            yield Label('Folder: pick one, or type a new name (empty = the top)')
            yield Select([], prompt='existing folders', id='folders', compact=True)
            yield Input(self.folder, placeholder='e.g. m21/checks', id='folder', compact=True)
            yield Static(id='target')
            yield Static(id='problem')
            with Horizontal():
                yield Button('Create', id='create', variant='primary', compact=True)
                yield Button('Cancel', id='cancel', compact=True)
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.fill_folders()
        self.show_target()
        self.query_one('#title', Input).focus()

    def fill_folders(self) -> None:
        options = [(name, name) for name in self.folders.get(self.query_one('#place', Select).value, [])]
        self.query_one('#folders', Select).set_options(options)

    def base(self) -> Path:
        key = self.query_one('#place', Select).value
        return Path(docs.NOTES) if key == 'notes' else Path('.')

    def target(self) -> tuple[str, str]:
        title = self.query_one('#title', Input).value.strip()
        folder = self.query_one('#folder', Input).value.strip().strip('/')
        if Path(folder).is_absolute() or '..' in Path(folder).parts:
            raise docs.DocError('the folder must be a plain name inside the place, like "m21/checks"')
        path = self.base() / folder / f'{slug(title)}.md'
        return title, path.as_posix().removeprefix('./')

    def show_target(self) -> None:
        try:
            _, path = self.target()
            self.query_one('#target', Static).update(Text(f'→ {path}'))
        except docs.DocError as exc:
            self.query_one('#target', Static).update(Text(str(exc)))

    def on_input_changed(self, event: Input.Changed) -> None:
        self.show_target()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == 'place':
            self.fill_folders()
        elif event.select.id == 'folders' and isinstance(event.value, str):
            self.query_one('#folder', Input).value = event.value
        self.show_target()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.create()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.create() if event.button.id == 'create' else self.dismiss(None)

    def create(self) -> None:
        try:
            title, path = self.target()
            if not title:
                raise docs.DocError('give the doc a title')
        except docs.DocError as exc:
            self.query_one('#problem', Static).update(str(exc))
            return
        self.dismiss((self.query_one('#place', Select).value, path, title))

    def action_cancel(self) -> None:
        self.dismiss(None)


class Clash(ModalScreen):
    """Someone else changed the same lines. Dismisses with 'merge', 'reload' (when offered) or 'cancel'."""

    DEFAULT_CSS = """
    Clash { align: center middle; }
    Clash > Vertical { width: 90%; height: 80%; border: thick $error; background: $surface; padding: 1 2; }
    Clash VerticalScroll { height: 1fr; border: round $panel; margin: 1 0; }
    Clash Horizontal { height: auto; }
    Clash Button { margin-right: 2; }
    """
    BINDINGS = [KEYS, Binding('escape', "choose('cancel')", 'Cancel')]

    def __init__(self, rel: str, who: list[str], diff: str, reload: bool = True) -> None:
        super().__init__()
        self.rel, self.who, self.diff, self.reload = rel, who, diff, reload

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(f'[b]Clash in {self.rel}[/b]: {" and ".join(self.who) or "someone"} changed the same lines '
                        'since you started. Their change:')
            with VerticalScroll():
                yield Static(Syntax(self.diff or '(no diff)', 'diff', word_wrap=True), id='theirs')
            with Horizontal():
                yield Button('Merge with markers', id='merge', variant='warning')
                if self.reload:
                    yield Button('Reload theirs (keep mine to copy)', id='reload', variant='primary')
                yield Button('Cancel', id='cancel')
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.query_one('#cancel', Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id)

    def action_choose(self, choice: str) -> None:
        self.dismiss(choice)


class Editor(Screen):
    """Edit a whole doc or one section; Ctrl-S saves through `docs.edit_doc` from the version it opened.

    With `whole` (a Project doc) Ctrl-S saves a draft for the lead's PR instead (`drafts.save_draft`):
    the section is put back into `whole` and the file itself is never written.
    """

    DEFAULT_CSS = """
    Editor #edit-title { height: 1; padding: 0 1; background: $primary; color: $text; text-style: bold; }
    Editor #panes { height: 1fr; }
    Editor #editor { width: 1fr; }
    Editor #mine { width: 1fr; display: none; border: round $warning; }
    Editor #mine.shown { display: block; }
    Editor #preview { width: 1fr; display: none; padding: 0 1; }
    Editor.preview #preview { display: block; }
    Editor.preview #editor { display: none; }
    """
    BINDINGS = [
        KEYS,
        Binding('ctrl+s', 'save', 'Save', priority=True),
        Binding('ctrl+t', 'preview', 'Preview', priority=True),
        Binding('escape', 'close', 'Close', priority=True),  # TextArea would only drop focus
    ]

    def __init__(self, place: Place, rel: str, section: str | None, base: str, text: str,
                 whole: str | None = None) -> None:
        super().__init__()
        self.place, self.rel, self.section, self.base = place, rel, section, base
        self.saved = text
        self.whole = whole  # a Project doc: the full text the edit is cut from (the draft, or the file)

    def compose(self) -> ComposeResult:
        yield Static(id='edit-title')
        with Horizontal(id='panes'):
            yield TextArea(self.saved, language='markdown', id='editor', soft_wrap=True, tab_behavior='indent')
            with VerticalScroll(id='preview'):
                yield Markdown(open_links=False)
            mine = TextArea('', id='mine', read_only=True, soft_wrap=True)
            mine.border_title = 'Your text: copy what you need'
            yield mine
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.show_title()
        self.query_one('#editor', TextArea).focus()

    @property
    def text(self) -> str:
        return self.query_one('#editor', TextArea).text

    @property
    def dirty(self) -> bool:
        return self.text != self.saved

    def show_title(self) -> None:
        where = self.rel + (f" › {self.section.replace(docs.SEPARATOR, '›')}" if self.section else '')
        kind = ' as a draft for a PR' if self.whole is not None else ''
        self.query_one('#edit-title', Static).update(
            Text(f'Editing {where}{kind} · from version {self.base}' + (' · unsaved' if self.dirty else '')))

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area.id == 'editor':
            self.show_title()

    async def action_preview(self) -> None:
        if not self.has_class('preview'):
            await self.query_one('#preview Markdown', Markdown).update(self.text)
        self.toggle_class('preview')
        if not self.has_class('preview'):
            self.query_one('#editor', TextArea).focus()

    def action_close(self) -> None:
        if not self.dirty:
            self.dismiss()
            return
        self.app.push_screen(Ask('Close the editor and lose your unsaved text?', 'Lose it', 'Keep editing'),
                             lambda yes: yes and self.dismiss())

    async def action_save(self, merge: bool = False) -> None:
        if self.whole is not None:
            await self.save_draft()
            return
        app, place = self.app, self.place
        try:
            result = docs.edit_doc(place.root, app.roots, self.rel, self.base, self.text, section=self.section,
                                   mode='replace', merge=merge, state_root=place.state, who=app.who, keep=app.keep)
        except docs.DocConflict as exc:
            who = writers_since(place.state, self.rel, self.base)
            self.app.push_screen(Clash(self.rel, who, exc.diff), self.after_clash)
            return
        except docs.DocError as exc:
            self.notify(str(exc), title='Not saved', severity='error', timeout=8)
            return
        others = writers_since(place.state, self.rel, self.base, skip_last=result['written'])
        self.base = result['version']
        if result['conflicted']:
            self.saved = self.text
            self.notify(f"Saved with {result['conflicts']} conflict(s) marked in the doc. Fix the "
                        '<<<<<<< / >>>>>>> parts before the next edit.', title='Conflicts', severity='warning', timeout=10)
            await app.action_refresh()
            self.dismiss()
            return
        if result['merged']:
            self.reload(self.current_text())  # their lines are in the file now; edit on top of them
            self.notify(f"Saved: merged with {' and '.join(others) or 'another'}'s change.", title='Merged')
        elif not result['written']:
            self.notify('Nothing to save: the doc already has this text.')
        else:
            self.notify('Saved.')
        self.saved = self.text
        self.show_title()
        await app.action_refresh()

    async def save_draft(self) -> None:
        """Save the whole doc as the one open draft of this Project doc; the file is left as it is."""
        from tomville.core import drafts

        app = self.app
        try:
            full = docs.apply_edit(self.whole, self.section, 'replace', self.text)
            drafts.save_draft(app.project, app.roots, self.rel, self.base, full, app.who, lead=app.lead)
        except docs.DocError as exc:
            self.notify(str(exc), title='Draft not saved', severity='error', timeout=8)
            return
        self.whole, self.saved = full, self.text
        self.show_title()
        self.notify(f'Saved as a draft for the lead to open a PR; {self.rel} itself is unchanged.', title='Draft saved')
        await app.action_refresh()

    def current_text(self) -> str:
        """The doc (or this section) as it is in the file now; sets the base to the file's version."""
        result = docs.read_doc(self.place.root, self.app.roots, self.rel, None, self.place.state, self.app.keep)
        self.base = result['version']
        if self.section:
            try:
                return docs.section_text(result['text'], self.section)
            except docs.DocError:
                self.section = None  # the section is gone or renamed: edit the whole doc
                self.notify('Your section changed its heading; editing the whole doc now.')
        return result['text']

    def reload(self, text: str) -> None:
        editor = self.query_one('#editor', TextArea)
        cursor = editor.cursor_location
        editor.load_text(text)
        editor.cursor_location = (min(cursor[0], editor.document.line_count - 1), cursor[1])
        self.saved = text
        self.show_title()

    async def after_clash(self, choice: str | None) -> None:
        if choice == 'merge':
            await self.action_save(merge=True)
        elif choice == 'reload':
            mine = self.text
            try:
                self.reload(self.current_text())
            except docs.DocError as exc:
                self.notify(str(exc), severity='error')
                return
            box = self.query_one('#mine', TextArea)
            box.load_text(mine)
            box.add_class('shown')
            self.notify('Loaded their version. Your text is on the right to copy from.')
