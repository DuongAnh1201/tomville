"""Docs app screens for the past (M21): History with restore, and resolving conflicts.

The log, stored versions, restore and resolve all come from `core/docs.py`, so restores and
resolutions are logged and noticed like `tmv doc revert` / `tmv doc resolve`.
"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
from pathlib import Path
from typing import TYPE_CHECKING

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Label, OptionList, Static
from textual.widgets.option_list import Option

from tomville.core import docs
from tomville.tui.docs_edit import Ask, Clash
from tomville.tui.docs_shortcuts import KEYS, KeysTextArea as TextArea

if TYPE_CHECKING:
    from tomville.tui.docs_app import Place

VERBS = {'new': 'created', 'edit': 'edited', 'revert': 'restored', 'resolve': 'resolved conflicts',
         'move': 'moved', 'delete': 'deleted'}
MAX_LINES = 400  # of one change view; a huge rewrite is cut with a note


# --- history: entries and what each one changed ----------------------------------------------

def history(state: Path, rel: str) -> list[dict]:
    """The doc's log entries, newest first, following moves back to older paths.

    `seen` lines are left out; the oldest known text becomes a `start` entry, so it can be restored too.
    """
    grouped = docs.log_by_path(state)
    entries, path, visited = [], rel, set()
    while path and path not in visited:
        visited.add(path)
        own = grouped.get(path, [])
        entries = own + entries
        moved = next((e for e in own if e['op'] == 'move' and e.get('from_path')), None)
        path = moved['from_path'] if moved else None
    changes = [e for e in entries if e['op'] != 'seen']
    if entries:
        first = entries[0]
        start = first['after'] if first['op'] == 'seen' else first['before']
        if start:
            changes.insert(0, dict(op='start', who='', time=first['time'], path=first['path'], section=None,
                                   before='', after=start))
    return list(reversed(changes))


def entry_label(entry: dict) -> Text:
    from tomville.tui.docs_app import when

    label = Text(f"{when(entry['time']):>6}  ", style='dim')
    if entry['op'] == 'start':
        return label.append('starting version (the oldest one known)', style='italic')
    label.append(entry['who'], style='bold')
    label.append(f" {VERBS.get(entry['op'], entry['op'])}")
    if entry.get('section'):
        label.append(' › ' + ' › '.join(part.strip() for part in str(entry['section']).split(docs.SEPARATOR)))
    if entry['op'] == 'move' and entry.get('from_path'):
        label.append(f" from {entry['from_path']}", style='dim')
    if entry.get('conflicted'):
        label.append(' ⚠', style='bold yellow')
    return label


def section_at(text: str, line: int) -> str:
    """The heading path (`Plan › Beta`) of the deepest section holding 0-based `line`."""
    holding = [h for h in docs.parse_headings(text) if h.line <= line < max(h.end, h.line + 1)]
    return ' › '.join(holding[-1].path) if holding else ''


def change_view(before: str, after: str) -> Text:
    """What a change did, section by section, as Before / After (or Added / Removed) blocks."""
    if before == after:
        return Text('No change to the text.', style='dim')
    old, new = before.splitlines(), after.splitlines()
    out, shown = Text(), 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        if shown > MAX_LINES:
            out.append('… more changes not shown\n', style='dim italic')
            break
        where = section_at(after, j1) if j2 > j1 else section_at(before, i1)
        out.append(f"▸ {where or 'top of the doc'}\n", style='bold')
        for title, lines, style in (('Removed' if j1 == j2 else 'Before', old[i1:i2], 'red'),
                                    ('Added' if i1 == i2 else 'After', new[j1:j2], 'green')):
            if lines:
                out.append(f'  {title}\n', style='dim')
                for line in lines:
                    out.append(f'  {line}\n', style=style)
                shown += len(lines)
        out.append('\n')
    return out


def stored(state: Path, tag: str) -> str | None:
    if not tag:
        return ''
    try:
        return docs.load_object(state, tag)
    except docs.DocError:
        return None  # pruned past `[docs] keep_versions`


class History(Screen):
    """The doc's change log, newest first; the highlighted entry shows what it changed. `r` restores it."""

    DEFAULT_CSS = """
    History #hist-title { height: 1; padding: 0 1; background: $primary; color: $text; text-style: bold; }
    History #entries { width: 45%; max-width: 64; height: 1fr; }
    History #change { width: 1fr; height: 1fr; padding: 0 1; }
    """
    BINDINGS = [
        KEYS,
        Binding('r', 'restore', 'Restore this version'),
        Binding('escape', 'close', 'Close'),
    ]

    def __init__(self, place: Place, rel: str, version: str) -> None:
        super().__init__()
        self.place, self.rel, self.version = place, rel, version
        self.entries: list[dict] = []

    def compose(self) -> ComposeResult:
        yield Static(id='hist-title')
        with Horizontal():
            yield OptionList(id='entries')
            with VerticalScroll(id='change'):
                yield Static(id='change-text')
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.load()
        self.query_one('#entries', OptionList).focus()

    def load(self) -> None:
        app, place = self.app, self.place
        try:
            docs.log_doc(place.root, app.roots, self.rel, place.state, 1, app.keep)  # logs outside edits first
        except docs.DocError as exc:
            self.notify(str(exc), severity='error')
        self.entries = history(place.state, self.rel)
        entries = self.query_one('#entries', OptionList)
        entries.clear_options()
        entries.add_options([Option(entry_label(e), id=str(i)) for i, e in enumerate(self.entries)])
        title = f'History of {self.rel} · {len(self.entries)} change(s) · you opened version {self.version}'
        self.query_one('#hist-title', Static).update(Text(title))
        if self.entries:
            entries.highlighted = 0
            self.show(self.entries[0])
        else:
            self.query_one('#change-text', Static).update(Text('No history yet.', style='dim'))

    @property
    def selected(self) -> dict | None:
        index = self.query_one('#entries', OptionList).highlighted
        return self.entries[index] if index is not None and index < len(self.entries) else None

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if self.selected:
            self.show(self.selected)

    def show(self, entry: dict) -> None:
        before, after = stored(self.place.state, entry['before']), stored(self.place.state, entry['after'])
        head = Text()
        head.append_text(entry_label(entry))
        head.append(f"\n{entry['before'] or '(none)'} → {entry['after'] or '(deleted)'}\n\n", style='dim')
        if before is None or after is None:
            head.append('This version is no longer stored (only the last [docs] keep_versions are kept).', style='italic')
        elif entry['op'] == 'start':
            head.append('How the doc looked at the start of its history:\n\n', style='dim')
            head.append(after)
        else:
            head.append_text(change_view(before, after))
        self.query_one('#change-text', Static).update(head)

    def action_close(self) -> None:
        self.dismiss()

    def action_restore(self) -> None:
        from tomville.tui.docs_app import READ_ONLY

        entry = self.selected
        if not entry:
            return
        if self.place.key == 'project':
            self.notify(READ_ONLY, severity='warning', timeout=8)
            return
        target = entry['after'] or entry['before']  # a delete: the last version before it
        if stored(self.place.state, target) is None:
            self.notify('That version is no longer stored.', severity='error')
            return
        try:
            current = docs.version_tag((self.place.root / self.rel).read_bytes())
        except OSError:
            current = ''  # deleted: restoring brings it back
        if target == current:
            self.notify('The doc is already at this version.')
            return
        what = ('its starting version' if entry['op'] == 'start' else
                f"how it was after {entry['who']} {VERBS.get(entry['op'], entry['op'])} it")
        question = f'Restore {self.rel} to {what} ({target})? It becomes a new version; nothing is lost.'

        async def answered(yes: bool | None) -> None:
            if yes:
                await self.restore(target)

        self.app.push_screen(Ask(question, 'Restore', 'Cancel'), answered)

    async def restore(self, target: str, merge: bool = False) -> None:
        app, place = self.app, self.place
        try:
            # From the version Tom opened, so later changes by others merge or clash. Restoring that very
            # version itself is an explicit "take it back": then the base is the file as it is now.
            base = self.version if target != self.version else docs.version_tag((place.root / self.rel).read_bytes())
            result = docs.revert_doc(place.root, app.roots, self.rel, target, base_tag=base, merge=merge,
                                     state_root=place.state, who=app.who, keep=app.keep)
        except docs.DocConflict as exc:
            from tomville.tui.docs_edit import writers_since
            who = writers_since(place.state, self.rel, self.version)

            async def clashed(choice: str | None) -> None:
                if choice == 'merge':
                    await self.restore(target, merge=True)

            app.push_screen(Clash(self.rel, who, exc.diff, reload=False), clashed)
            return
        except docs.DocError as exc:
            self.notify(str(exc), title='Not restored', severity='error', timeout=8)
            return
        self.version = result['version']
        if result['conflicted']:
            self.notify(f"Restored with {result['conflicts']} conflict(s) marked; resolve them with e.",
                        severity='warning', timeout=10)
        elif result['written']:
            self.notify(f"Restored {self.rel} to {target} (new version {result['version']}).")
        else:
            self.notify('The doc already has that text.')
        self.load()
        await app.action_refresh()


# --- conflicts: ours / theirs side by side ----------------------------------------------------

@dataclass(frozen=True)
class Conflict:
    start: int  # line index of `<<<<<<< `
    end: int  # line index after `>>>>>>> `
    ours: str
    theirs: str


def find_conflicts(text: str) -> list[Conflict]:
    """Complete `<<<<<<< / ======= / >>>>>>>` blocks; a broken one is left for `resolve` to refuse."""
    lines = text.splitlines(keepends=True)
    found, i = [], 0
    while i < len(lines):
        if lines[i].startswith('<<<<<<< '):
            mid = next((j for j in range(i + 1, len(lines)) if lines[j].rstrip('\r\n') == '======='), None)
            end = None if mid is None else next((j for j in range(mid + 1, len(lines)) if lines[j].startswith('>>>>>>> ')), None)
            if end is None:
                break
            found.append(Conflict(i, end + 1, ''.join(lines[i + 1:mid]), ''.join(lines[mid + 1:end])))
            i = end + 1
        else:
            i += 1
    return found


def apply_choices(text: str, conflicts: list[Conflict], choices: list[str | None]) -> str:
    """`text` with each conflict replaced by its chosen text (None keeps the markers)."""
    lines = text.splitlines(keepends=True)
    out, pos = [], 0
    for conflict, choice in zip(conflicts, choices):
        out += lines[pos:conflict.start]
        out.append(''.join(lines[conflict.start:conflict.end]) if choice is None else choice)
        pos = conflict.end
    return ''.join(out + lines[pos:])


class EditPiece(ModalScreen):
    """Write the text for one conflict by hand. Dismisses with the text or None."""

    DEFAULT_CSS = """
    EditPiece { align: center middle; }
    EditPiece > Vertical { width: 90%; height: 80%; border: thick $primary; background: $surface; padding: 0 1; }
    EditPiece TextArea { height: 1fr; }
    EditPiece Horizontal { height: auto; }
    """
    BINDINGS = [KEYS, Binding('ctrl+s', 'use', 'Use this', priority=True), Binding('escape', 'cancel', 'Cancel', priority=True)]

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label('Write what this part should say (Ctrl-S to use it, Esc to cancel):')
            yield TextArea(self.text, language='markdown', id='piece', soft_wrap=True)
            with Horizontal():
                yield Button('Use this', id='use', variant='primary', compact=True)
                yield Button('Cancel', id='cancel', compact=True)
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.query_one('#piece', TextArea).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.action_use() if event.button.id == 'use' else self.action_cancel()

    def action_use(self) -> None:
        self.dismiss(self.query_one('#piece', TextArea).text)

    def action_cancel(self) -> None:
        self.dismiss(None)


class Resolve(Screen):
    """Each conflict with ours and theirs side by side; pick one, both, or write it. Ctrl-S resolves."""

    DEFAULT_CSS = """
    Resolve #res-title { height: 1; padding: 0 1; background: $warning; color: $text; text-style: bold; }
    Resolve #conflicts { height: 1fr; }
    Resolve .conflict { height: auto; margin: 0 1 1 1; border: round $panel; padding: 0 1; }
    Resolve .conflict.done { border: round $success; }
    Resolve .sides { height: auto; }
    Resolve .side { width: 1fr; height: auto; max-height: 14; border: round $panel; padding: 0 1; }
    Resolve .choices { height: auto; }
    Resolve .choices Button { margin-right: 1; }
    """
    BINDINGS = [KEYS, Binding('ctrl+s', 'resolve', 'Resolve', priority=True), Binding('escape', 'close', 'Close', priority=True)]

    def __init__(self, place: Place, rel: str, version: str, text: str, ours_by: str = '') -> None:
        super().__init__()
        self.place, self.rel, self.version, self.text = place, rel, version, text
        self.conflicts = find_conflicts(text)
        self.choices: list[str | None] = [None] * len(self.conflicts)
        self.ours_by = ours_by

    def compose(self) -> ComposeResult:
        yield Static(id='res-title')
        with VerticalScroll(id='conflicts'):
            if not self.conflicts:
                yield Label('No complete conflict blocks are left in the file. If the markers are gone, '
                            'press Ctrl-S to clear the conflicted mark.')
            for i, conflict in enumerate(self.conflicts):
                with Vertical(classes='conflict', id=f'c{i}') as box:
                    box.border_title = f'Conflict {i + 1} of {len(self.conflicts)} · line {conflict.start + 1}'
                    with Horizontal(classes='sides'):
                        ours = Static(Text(conflict.ours or '(nothing)'), classes='side')
                        ours.border_title = 'Ours' + (f' · {self.ours_by}' if self.ours_by else '') + ' (the edit that clashed)'
                        theirs = Static(Text(conflict.theirs or '(nothing)'), classes='side')
                        theirs.border_title = 'Theirs (what the file had)'
                        yield ours
                        yield theirs
                    yield Static(id=f'chosen{i}')
                    with Horizontal(classes='choices'):
                        for action, label in (('ours', 'Keep ours'), ('theirs', 'Keep theirs'),
                                              ('both', 'Keep both'), ('edit', 'Write it…')):
                            yield Button(label, id=f'{action}-{i}', compact=True)
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.show_title()

    def show_title(self) -> None:
        left = sum(choice is None for choice in self.choices)
        state = f'{left} of {len(self.conflicts)} still to choose' if left else 'all chosen: Ctrl-S resolves'
        self.query_one('#res-title', Static).update(Text(f'Resolving {self.rel} · {state} · Esc closes'))

    def choose(self, i: int, text: str, how: str) -> None:
        self.choices[i] = text
        self.query_one(f'#c{i}').add_class('done')
        self.query_one(f'#chosen{i}', Static).update(Text(f'✓ {how}', style='green'))
        self.show_title()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        action, _, index = (event.button.id or '').partition('-')
        if not index.isdigit():
            return
        i = int(index)
        conflict = self.conflicts[i]
        if action == 'ours':
            self.choose(i, conflict.ours, 'ours')
        elif action == 'theirs':
            self.choose(i, conflict.theirs, 'theirs')
        elif action == 'both':
            self.choose(i, conflict.ours + conflict.theirs, 'both (ours, then theirs)')
        elif action == 'edit':
            start = self.choices[i] if self.choices[i] is not None else conflict.ours + conflict.theirs
            self.app.push_screen(EditPiece(start), lambda text: text is not None and self.choose(i, text, 'written by hand'))

    async def action_resolve(self) -> None:
        app, place = self.app, self.place
        left = sum(choice is None for choice in self.choices)
        if left:
            self.notify(f'{left} conflict(s) still need a choice.', severity='warning')
            return
        try:
            if self.conflicts:
                result = docs.resolve_with_text(place.root, app.roots, self.rel, self.version,
                                                apply_choices(self.text, self.conflicts, self.choices),
                                                state_root=place.state, who=app.who, keep=app.keep)
            else:  # markers fixed elsewhere: `tmv doc resolve` refuses if any are left
                result = docs.resolve_doc_conflicts(place.root, app.roots, self.rel, place.state, app.who, app.keep)
        except docs.DocError as exc:
            self.notify(str(exc), title='Not resolved', severity='error', timeout=10)
            return
        self.notify(f"Resolved {result['path']} (version {result['version']}).")
        await app.action_refresh()
        self.dismiss()

    def action_close(self) -> None:
        if not any(choice is not None for choice in self.choices):
            self.dismiss()
            return
        self.app.push_screen(Ask('Close and lose your choices?', 'Lose them', 'Keep resolving'),
                             lambda yes: yes and self.dismiss())
