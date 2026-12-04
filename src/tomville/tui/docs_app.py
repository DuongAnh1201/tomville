"""The Docs app (M21): `tmv doc` with no subcommand. Places, a doc list and a formatted viewer.

New and Edit are in `docs_edit.py`; History and Search come in later issues. Every read and
write goes through `core/docs.py`, so the same safety rules, merges and change log apply as for the CLI.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Markdown, MarkdownViewer, OptionList, Static, Tree
from textual.widgets.option_list import Option

from tomville.core import docs
from tomville.tui.docs_edit import Ask, Editor, NewDoc
from tomville.tui.docs_history import History, Resolve
from tomville.tui.docs_shortcuts import KEYS, Shortcuts

POLL_SECONDS = 2.0  # gentle on the tablet: one log stat and a walk of notes/ per poll
EMPTY = '*Pick a doc from the list on the left.*'
READ_ONLY = 'Project docs are read-only here for now: saving them in the app as drafts for a PR comes with #132 (`tmv doc draft` works now).'


@dataclass(frozen=True)
class Place:
    key: str  # 'notes' or 'project'
    label: str
    root: Path  # doc paths are relative to this
    state: Path  # the change log and stored versions live here
    folders: tuple  # folders under `root` listed in this place

    def where(self) -> str:
        return ', '.join(str((self.root / folder).resolve()) for folder in self.folders) or str(self.root)


def places(project: Path, roots: tuple[str, ...]) -> dict[str, Place]:
    """Team notes (`notes/` in the main checkout) and Project docs (the other roots, in this checkout)."""
    notes_root, state = docs.locate(project, docs.NOTES)
    project_root, _ = docs.locate(project, '.')
    others = tuple(name for name in roots if Path(name).parts[:1] != (docs.NOTES,))
    return {
        'notes': Place('notes', 'Team notes', notes_root, state, (docs.NOTES,)),
        'project': Place('project', 'Project docs', project_root, state, others),
    }


def when(iso: str) -> str:
    """`14:05` today, `Dec 03` otherwise."""
    try:
        moment = datetime.fromisoformat(iso).astimezone()
    except (TypeError, ValueError):
        return ''
    return moment.strftime('%H:%M' if moment.date() == datetime.now().astimezone().date() else '%b %d')


def doc_label(row: dict) -> Text:
    label = Text()
    if row['conflicted']:
        label.append('⚠ ', style='bold yellow')
    label.append(row['title'])
    label.append(f"  {row['editor'] or '-'} · {when(row['changed'])}", style='dim')
    return label


class DocViewer(MarkdownViewer):
    """A MarkdownViewer that never follows links to files by itself (they could bypass the doc rules)."""

    async def _on_markdown_link_clicked(self, message: Markdown.LinkClicked) -> None:
        message.stop()
        if message.href.startswith(('http://', 'https://')):
            self.app.open_url(message.href)
        else:
            self.app.notify(f'Links to other docs open later: {message.href}')


class DocsApp(App):
    TITLE = 'Tomville Docs'
    CSS = """
    #where { height: 1; padding: 0 1; background: $primary; color: $text; text-style: bold; }
    #side { width: 40%; max-width: 56; min-width: 28; border-right: tall $panel; }
    #places { height: auto; max-height: 4; border: none; }
    #list { height: 1fr; }
    #doc-title { height: 1; padding: 0 1; background: $panel; }
    #viewer MarkdownTableOfContents { max-width: 32; }
    """
    BINDINGS = [
        KEYS,
        Binding('slash', "soon('Search')", 'Search'),
        Binding('n', 'new', 'New'),
        Binding('e', 'edit', 'Edit'),
        Binding('h', 'history', 'History'),
        Binding('r', 'refresh', 'Refresh'),
        Binding('q', 'quit', 'Quit'),
    ]

    def __init__(self, project: Path | str, roots: tuple[str, ...] = ('.', 'notes'), keep: int = docs.DEFAULT_KEEP,
                 poll: float = POLL_SECONDS, who: str = 'tom') -> None:
        super().__init__()
        self.project = Path(project).resolve()
        self.roots, self.keep, self.poll, self.who = tuple(roots), keep, poll, who
        self.places = places(self.project, self.roots)
        self.place = self.places['notes']
        self.rows: list[dict] = []
        self.collapsed: set[str] = set()  # folders closed by Tom, kept closed across refreshes
        self.open_path: str | None = None  # the open doc, relative to the place's root
        self.version: str | None = None
        self.text = ''
        self.stamp: tuple | None = None

    def compose(self) -> ComposeResult:
        yield Static(id='where')
        with Horizontal():
            with Vertical(id='side'):
                yield OptionList(*(Option(p.label, id=p.key) for p in self.places.values()), id='places')
                tree = Tree('docs', id='list')
                tree.show_root = False
                tree.auto_expand = False
                yield tree
            with Vertical():
                yield Static(id='doc-title')
                yield DocViewer(EMPTY, id='viewer', open_links=False, show_table_of_contents=False)
        yield Footer(show_command_palette=False)

    async def on_mount(self) -> None:
        await self.choose('notes')
        self.query_one('#list', Tree).focus()
        self.set_interval(self.poll, self.check)

    # --- places and the list ---------------------------------------------------------------

    async def choose(self, key: str) -> None:
        self.place = self.places[key]
        self.query_one('#places', OptionList).highlighted = list(self.places).index(key)
        self.query_one('#where', Static).update(Text(f'{self.place.label} · {self.place.where()}'))
        await self.close_doc()
        self.query_one('#doc-title', Static).update('')
        self.load_list()
        self.stamp = self.signature()

    async def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id != self.place.key:
            await self.choose(event.option.id)
        self.query_one('#list', Tree).focus()

    def list_rows(self) -> list[dict]:
        place = self.place
        if not place.folders:
            raise docs.DocError('no project docs: [docs] roots has only notes/')
        rows, seen = [], set()
        for folder in place.folders:
            for row in docs.list_docs(place.root, self.roots, folder, place.state, self.keep):
                if place.key == 'project' and Path(row['path']).parts[:1] == (docs.NOTES,):
                    continue  # notes/ is the other place
                if row['path'] not in seen:
                    seen.add(row['path'])
                    rows.append(row)
        return rows

    def load_list(self) -> None:
        tree = self.query_one('#list', Tree)
        try:
            self.rows = self.list_rows()
            problem = '' if self.rows else 'No docs here yet.'
        except docs.DocError as exc:
            self.rows, problem = [], str(exc)
        tree.clear()
        if problem:
            tree.root.add_leaf(Text(problem, style='dim italic'))
            return
        prefix = (docs.NOTES,) if self.place.key == 'notes' else ()
        folders = {(): tree.root}
        current = None
        for row in self.rows:
            parts = Path(row['path']).parts
            parts = parts[len(prefix):] if parts[:len(prefix)] == prefix else parts
            for depth in range(1, len(parts)):
                key = parts[:depth]
                if key not in folders:
                    name = '/'.join(key)
                    folders[key] = folders[key[:-1]].add(Text(f'📁 {key[-1]}'), data={'folder': name},
                                                         expand=name not in self.collapsed)
            node = folders[parts[:-1]].add_leaf(doc_label(row), data={'doc': row['path']})
            if row['path'] == self.open_path:
                current = node
        if current is not None:
            tree.move_cursor(current)

    def on_tree_node_collapsed(self, event: Tree.NodeCollapsed) -> None:
        if event.node.data and 'folder' in event.node.data:
            self.collapsed.add(event.node.data['folder'])

    def on_tree_node_expanded(self, event: Tree.NodeExpanded) -> None:
        if event.node.data and 'folder' in event.node.data:
            self.collapsed.discard(event.node.data['folder'])

    async def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.control.id == 'list' and event.node.data and 'doc' in event.node.data:
            await self.open_doc(event.node.data['doc'])

    # --- the viewer ------------------------------------------------------------------------

    async def open_doc(self, path: str) -> None:
        place = self.place
        try:
            result = docs.read_doc(place.root, self.roots, path, None, place.state, self.keep)
        except docs.DocError as exc:
            await self.close_doc()
            self.query_one('#doc-title', Static).update(Text(str(exc), style='red'))
            return
        row = next((r for r in self.rows if r['path'] == result['path']), None)
        title = Text()
        if result['conflicted']:
            title.append('⚠ conflicted: press e to resolve  ', style='bold yellow')
        title.append(row['title'] if row else result['path'], style='bold')
        title.append(f"  {result['path']} · {result['version']}", style='dim')
        if place.key == 'project':
            title.append('  read-only for now', style='italic')
        self.query_one('#doc-title', Static).update(title)
        changed = result['path'] != self.open_path or result['version'] != self.version
        self.open_path, self.version, self.text = result['path'], result['version'], result['text']
        if changed:
            viewer = self.query_one(DocViewer)
            viewer.show_table_of_contents = bool(docs.parse_headings(self.text))
            await viewer.document.update(self.text)

    async def close_doc(self) -> None:
        self.open_path = self.version = None
        self.text = ''
        viewer = self.query_one(DocViewer)
        viewer.show_table_of_contents = False
        await viewer.document.update(EMPTY)

    # --- live refresh ----------------------------------------------------------------------

    def signature(self) -> tuple:
        """Cheap: the log size, every .md in notes/ (Team notes) and the open doc's stat."""
        place = self.place
        stamp: list[object] = [docs.log_size(place.state)]
        files: list[Path] = []
        if place.key == 'notes':
            for current, dirs, names in os.walk(place.root / docs.NOTES):
                dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
                files += [Path(current) / name for name in sorted(names) if name.lower().endswith('.md')]
        if self.open_path:
            files.append(place.root / self.open_path)
        for path in files:
            try:
                info = path.stat()
                stamp.append((str(path), info.st_mtime_ns, info.st_size))
            except OSError:
                stamp.append((str(path), None))
        return tuple(stamp)

    async def check(self) -> None:
        stamp = self.signature()
        if stamp != self.stamp:
            await self.action_refresh()

    async def action_refresh(self) -> None:
        self.load_list()
        if self.open_path:
            await self.open_doc(self.open_path)
        self.stamp = self.signature()  # after our own reads, which may log a `seen` line

    # --- new and edit (screens in docs_edit.py) ------------------------------------------------

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ('new', 'edit', 'history', 'soon', 'refresh'):
            return len(self.screen_stack) == 1  # only on the main screen, never while typing elsewhere
        if action == 'quit':
            return not isinstance(self.screen, ModalScreen)
        return True

    async def action_quit(self) -> None:
        if not any(isinstance(screen, Editor) and screen.dirty for screen in self.screen_stack):
            self.exit()
            return
        self.push_screen(Ask('Quit and lose your unsaved text?', 'Quit', 'Keep editing'),
                         lambda yes: yes and self.exit())

    def folders(self) -> dict[str, list[str]]:
        """Existing folders per place, for the New screen (relative to the place's top)."""
        found = {}
        for key, place in self.places.items():
            names: set[str] = set()
            for folder in place.folders:
                top = place.root / (docs.NOTES if key == 'notes' else folder)
                for current, dirs, _ in os.walk(top):
                    dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in ('node_modules', '__pycache__')
                                     and not (key == 'project' and Path(current) == place.root and d == docs.NOTES))
                    names.update((Path(current) / d).relative_to(place.root / (docs.NOTES if key == 'notes' else '.')).as_posix()
                                 for d in dirs)
            found[key] = sorted(names)
        return found

    def cursor_folder(self) -> str:
        node = self.query_one('#list', Tree).cursor_node
        data = (node.data or {}) if node else {}
        if 'folder' in data:
            return data['folder']
        if 'doc' in data:
            parts = Path(data['doc']).parts
            parts = parts[1:] if self.place.key == 'notes' else parts
            return '/'.join(parts[:-1])
        return ''

    def action_new(self) -> None:
        self.push_screen(NewDoc(self.places, self.place.key, self.folders(), self.cursor_folder()), self.create)

    async def create(self, answer: tuple[str, str, str] | None) -> None:
        if not answer:
            return
        key, path, title = answer
        if key == 'project':
            self.notify(READ_ONLY + ' Make it a Team note for now.', severity='warning', timeout=8)
            return
        place = self.places[key]
        try:
            docs.new_doc(place.root, self.roots, path, title, place.state, self.who, self.keep)
        except docs.DocError as exc:
            self.notify(str(exc), title='Not created', severity='error', timeout=8)
            return
        if key != self.place.key:
            await self.choose(key)
        await self.open_doc(path)
        self.load_list()
        self.stamp = self.signature()
        self.notify(f'Created {path}.')

    def outline_section(self) -> str | None:
        """The heading path of the outline entry under the cursor, when the outline has focus."""
        viewer = self.query_one(DocViewer)
        outline = viewer.table_of_contents.query_one(Tree)
        node = outline.cursor_node
        if not (viewer.show_table_of_contents and outline.has_focus and node and node.data):
            return None
        try:
            start = viewer.document.query_one(f"#{node.data['block_id']}").source_range[0]
        except Exception:  # the outline is being rebuilt: edit the whole doc
            return None
        heading = next((h for h in docs.parse_headings(self.text) if h.line == start), None)
        return f' {docs.SEPARATOR} '.join(heading.path) if heading else None

    async def action_edit(self) -> None:
        if not self.open_path:
            self.notify('Open a doc first.')
            return
        if self.place.key == 'project':
            self.notify(READ_ONLY, severity='warning', timeout=8)
            return
        place, section = self.place, self.outline_section()
        try:
            result = docs.read_doc(place.root, self.roots, self.open_path, None, place.state, self.keep)
        except docs.DocError as exc:
            self.notify(str(exc), severity='error')
            return
        if result['conflicted']:
            marked = [e for e in docs.log_by_path(place.state).get(result['path'], []) if e.get('conflicted')]
            self.push_screen(Resolve(place, result['path'], result['version'], result['text'],
                                     marked[-1]['who'] if marked else ''), self.edited)
            return
        text = result['text']
        if section:
            try:
                text = docs.section_text(text, section)
            except docs.DocError as exc:
                self.notify(f'{exc}. Editing the whole doc.', timeout=8)
                section = None
        self.push_screen(Editor(place, result['path'], section, result['version'], text), self.edited)

    def action_history(self) -> None:
        if not self.open_path or not self.version:
            self.notify('Open a doc first.')
            return
        self.push_screen(History(self.place, self.open_path, self.version), self.edited)

    async def edited(self, _: object) -> None:
        await self.action_refresh()
        self.query_one('#list', Tree).focus()

    def action_shortcuts(self) -> None:
        if isinstance(self.screen, Shortcuts):
            self.pop_screen()
        else:
            self.push_screen(Shortcuts())

    def action_soon(self, what: str) -> None:
        self.notify(f'{what} is coming soon.', timeout=3)
