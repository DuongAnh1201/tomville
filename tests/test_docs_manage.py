"""Search, Move/Rename, Delete/restore and Project-doc drafts in the Docs app (#132). Textual pilot, no network, no herdr."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from textual.pilot import Pilot
from textual.widgets import Input, OptionList, TextArea, Tree

from tomville.core import docs, drafts
from tomville.tui.docs_app import DocsApp, DocViewer
from tomville.tui.docs_edit import Ask, Editor
from tomville.tui.docs_history import History
from tomville.tui.docs_manage import MoveDoc, Search, search_place

ROOTS = ('.', 'notes')
PATH = 'notes/plan.md'
FILLER = ''.join(f'line {n}\n' for n in range(60))
NOTE = f'# Plan\n\n## Alpha\na1\n{FILLER}\n## Beta\nneedle here\nb2\n{FILLER}\n## Gamma\ng1\n'
README = '# Readme\n\n## Install\nold steps\n'


class Recording(DocsApp):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.said: list[str] = []

    def notify(self, message: str, **kwargs: Any) -> None:
        self.said.append(str(message))
        super().notify(message, **kwargs)


@pytest.fixture
def plan(tmp_path: Path) -> Path:
    (tmp_path / 'notes').mkdir()
    (tmp_path / PATH).write_text(NOTE)
    (tmp_path / 'notes/other.md').write_text('# Other\n\nno match\n')
    (tmp_path / 'README.md').write_text(README)
    return tmp_path


def node(app: DocsApp, path: str) -> Any:
    found: list[Any] = []

    def walk(item: Any) -> None:
        for child in item.children:
            if (child.data or {}).get('doc') == path or (child.data or {}).get('deleted') == path:
                found.append(child)
            walk(child)

    walk(app.query_one('#list', Tree).root)
    return found[0] if found else None


Body = Callable[[Recording, Pilot], Awaitable[Any]]


def play(project: Path, body: Body, open_path: str | None = PATH, place: str = 'notes') -> Any:
    async def go() -> Any:
        app = Recording(project, who='tom', poll=60)
        async with app.run_test(size=(110, 24)) as pilot:
            await pilot.pause()
            if place != 'notes':
                await app.choose(place)
            if open_path:
                app.query_one('#list', Tree).select_node(node(app, open_path))
                await pilot.pause()
            return await body(app, pilot)

    return asyncio.run(go())


# --- search ------------------------------------------------------------------------------------

def test_search_place_keeps_places_apart(plan: Path) -> None:
    (plan / 'README.md').write_text(README + '\nneedle in the readme\n')
    app = DocsApp(plan, poll=60)
    notes = search_place(app.places['notes'], ROOTS, 'NEEDLE')
    project = search_place(app.places['project'], ROOTS, 'needle')
    assert [(r['path'], r['section'], r['line']) for r in notes] == [(PATH, 'Plan > Beta', 67)]
    assert [r['path'] for r in project] == ['README.md']


def test_search_opens_the_right_section(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('slash')
        await pilot.pause()
        assert isinstance(app.screen, Search)
        await pilot.press(*'needle', 'enter')
        await pilot.pause()
        results = app.screen.query_one('#results', OptionList)
        label = str(results.get_option_at_index(0).prompt)
        assert results.option_count == 1 and results.has_focus
        await pilot.press('enter')
        await pilot.pause()
        await pilot.pause()
        viewer = app.query_one(DocViewer)
        return app.screen is app.screen_stack[0], app.open_path, app.jumped, label, viewer.scroll_y

    back, opened, jumped, label, scrolled = play(plan, body, open_path=None)
    assert back and opened == PATH and jumped == 'Plan > Beta'
    assert 'Plan › Beta' in label and '67: needle here' in label
    assert scrolled > 0  # the viewer moved down to Beta


def test_search_with_no_match_says_so(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('slash', *'nothing-like-this', 'enter')
        await pilot.pause()
        return str(app.screen.query_one('#count').render()), app.screen.query_one('#results', OptionList).option_count

    assert play(plan, body) == ('No matches.', 0)


# --- move / rename -----------------------------------------------------------------------------

def test_rename_keeps_history(plan: Path) -> None:
    base = docs.read_doc(plan, ROOTS, PATH)['version']
    docs.edit_doc(plan, ROOTS, PATH, base, '## Gamma\ng1 codex\n', section='Gamma', who='codex1')

    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('m')
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, MoveDoc)
        screen.query_one('#name', Input).value = 'roadmap'
        screen.query_one('#folder', Input).value = 'm21'
        await pilot.pause()
        target = str(screen.query_one('#target').render())
        await pilot.click('#move')
        await pilot.pause()
        await pilot.press('h')
        await pilot.pause()
        labels = [str(o.prompt) for o in app.screen.query_one('#entries', OptionList).options]
        assert isinstance(app.screen, History)
        return target, app.open_path, labels, app.said

    target, opened, labels, said = play(plan, body)
    assert 'notes/plan.md → notes/m21/roadmap.md' in target and opened == 'notes/m21/roadmap.md'
    assert not (plan / PATH).exists() and (plan / 'notes/m21/roadmap.md').exists()
    assert 'tom moved' in labels[0] and 'codex1 edited' in labels[1] and 'starting version' in labels[-1]
    assert any('history came along' in line for line in said)


def test_move_to_an_existing_name_is_refused(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('m')
        await pilot.pause()
        app.screen.query_one('#name', Input).value = 'other'
        await pilot.click('#move')
        await pilot.pause()
        return isinstance(app.screen, MoveDoc), app.said[-1]

    stayed, said = play(plan, body)
    assert not stayed and 'notes/other.md' in said  # the core's reason, shown as "Not moved"
    assert (plan / PATH).read_text() == NOTE and (plan / 'notes/other.md').read_text().startswith('# Other')


def test_moving_a_note_into_project_docs_is_refused_in_the_dialog(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('m')
        await pilot.pause()
        app.screen.query_one('#place').value = 'project'
        await pilot.pause()
        await pilot.click('#move')
        await pilot.pause()
        return isinstance(app.screen, MoveDoc), str(app.screen.query_one('#problem').render())

    stayed, problem = play(plan, body)
    assert stayed and 'branch' in problem and (plan / PATH).exists() and not (plan / 'plan.md').exists()


def test_move_and_delete_refused_for_project_docs(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('m')
        await pilot.pause()
        moved = app.screen is app.screen_stack[0], app.said[-1]
        await pilot.press('d')
        await pilot.pause()
        return moved, (app.screen is app.screen_stack[0], app.said[-1])

    (stay1, said1), (stay2, said2) = play(plan, body, 'README.md', 'project')
    assert stay1 and stay2 and 'branch' in said1 and 'branch' in said2
    assert (plan / 'README.md').read_text() == README


# --- delete and restore ------------------------------------------------------------------------

def test_delete_then_restore(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('d')
        await pilot.pause()
        ask = app.screen
        assert isinstance(ask, Ask) and 'restore it from Recently deleted' in str(ask.question)
        await pilot.press('y')
        await pilot.pause()
        gone = not (plan / PATH).exists() and app.open_path is None and node(app, PATH) is None
        deleted_said = app.said[-1]
        await app.choose('deleted')
        await pilot.pause()
        row = node(app, PATH)
        assert row is not None and 'deleted by tom' in str(row.label)
        app.query_one('#list', Tree).select_node(row)
        await pilot.pause()
        assert isinstance(app.screen, Ask)
        await pilot.press('y')
        await pilot.pause()
        return gone, deleted_said, app.place.key, app.open_path, app.said[-1]

    gone, deleted_said, place, opened, said = play(plan, body)
    assert gone and 'Recently deleted' in deleted_said
    assert (plan / PATH).read_text() == NOTE and place == 'notes' and opened == PATH
    assert said == f'Restored {PATH} with its history.'
    ops = [e['op'] for e in docs.log_entries(plan) if e['path'] == PATH and e['op'] != 'seen']
    assert ops[-2:] == ['delete', 'revert']


def test_recently_deleted_lists_only_what_is_gone(plan: Path) -> None:
    docs.delete_doc(plan, ROOTS, 'notes/other.md', who='codex1')

    async def body(app: Recording, pilot: Pilot) -> Any:
        await app.choose('deleted')
        await pilot.pause()
        return [(child.data or {}).get('deleted') for child in app.query_one('#list', Tree).root.children]

    assert play(plan, body, open_path=None) == ['notes/other.md']


# --- Project-doc drafts ------------------------------------------------------------------------

def test_saving_a_project_doc_makes_a_draft_and_leaves_the_file(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('e')
        await pilot.pause()
        editor = app.screen
        assert isinstance(editor, Editor) and editor.whole == README
        editor.query_one('#editor', TextArea).load_text(README.replace('old steps', 'new steps'))
        await pilot.press('ctrl+s')
        await pilot.pause()
        said = app.said[-1]
        await pilot.press('escape')
        await pilot.pause()
        title = str(app.query_one('#doc-title').render())
        label = str(node(app, 'README.md').label)
        return said, title, label, app.text

    said, title, label, shown = play(plan, body, 'README.md', 'project')
    assert (plan / 'README.md').read_text() == README  # the file itself is unchanged
    [row] = drafts.list_drafts(plan, ROOTS)
    entry = drafts.show_draft(plan, ROOTS, row['id'])
    assert entry['text'] == README.replace('old steps', 'new steps') and entry['who'] == 'tom'
    assert entry['base_tag'] == docs.version_tag(README)
    assert 'Saved as a draft for the lead to open a PR' in said
    assert 'Saved as a draft for the lead to open a PR' in title and label.startswith('✎ ')
    assert shown == entry['text']  # opening it shows the draft text


def test_editing_a_section_of_a_draft_keeps_the_rest(plan: Path) -> None:
    first = drafts.save_draft(plan, ROOTS, 'README.md', docs.read_doc(plan, ROOTS, 'README.md')['version'],
                              README + '\n## Usage\nrun it\n', 'codex1')

    async def body(app: Recording, pilot: Pilot) -> Any:
        assert app.text == first['text']
        app.edit_draft(docs.read_doc(plan, ROOTS, 'README.md'), 'Readme > Install')
        await pilot.pause()
        editor = app.screen
        assert isinstance(editor, Editor) and editor.base == first['base_tag']
        assert editor.query_one('#editor', TextArea).text == '## Install\nold steps\n\n'
        editor.query_one('#editor', TextArea).load_text('## Install\nnew steps\n\n')
        await pilot.press('ctrl+s')
        await pilot.pause()
        return app.said[-1]

    said = play(plan, body, 'README.md', 'project')
    [row] = drafts.list_drafts(plan, ROOTS)
    text = drafts.show_draft(plan, ROOTS, row['id'])['text']
    assert 'new steps' in text and '## Usage\nrun it' in text and 'draft' in said
    assert (plan / 'README.md').read_text() == README
