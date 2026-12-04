"""History, restore and conflict resolving in the Docs app (#131). Textual pilot, no network, no herdr."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from textual.pilot import Pilot
from textual.widgets import Button, OptionList, Tree

from tomville.core import docs
from tomville.tui.docs_app import DocsApp
from tomville.tui.docs_edit import Ask, Clash
from tomville.tui.docs_history import (EditPiece, History, Resolve, apply_choices, change_view, find_conflicts,
                                       history)

ROOTS = ('.', 'notes')
PATH = 'notes/plan.md'
NOTE = '# Plan\n\n## Alpha\na1\na2\n\n## Beta\nb1\nb2\n\n## Gamma\ng1\n'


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
    (tmp_path / 'README.md').write_text('# Readme\n\nold\n')
    return tmp_path


def edit(root: Path, text: str, who: str, section: str | None = None, merge: bool = False) -> dict:
    base = docs.version_tag((root / PATH).read_text())
    return docs.edit_doc(root, ROOTS, PATH, base, text, section=section, who=who, merge=merge)


def conflicted(root: Path) -> str:
    """Two conflicts: codex1 and tom both changed a1 and b1. Returns the base version."""
    base = docs.read_doc(root, ROOTS, PATH)['version']
    edit(root, NOTE.replace('a1', 'a1 codex').replace('b1', 'b1 codex'), 'codex1')
    docs.edit_doc(root, ROOTS, PATH, base, NOTE.replace('a1', 'a1 tom').replace('b1', 'b1 tom'), who='claude2', merge=True)
    assert docs.is_conflicted(root, PATH)
    return base


def node(app: DocsApp, path: str) -> Any:
    found: list[Any] = []

    def walk(item: Any) -> None:
        for child in item.children:
            if (child.data or {}).get('doc') == path:
                found.append(child)
            walk(child)

    walk(app.query_one('#list', Tree).root)
    return found[0]


Body = Callable[[Recording, Pilot], Awaitable[Any]]


def play(project: Path, body: Body, open_path: str = PATH, place: str = 'notes') -> Any:
    async def go() -> Any:
        app = Recording(project, who='tom', poll=60)
        async with app.run_test(size=(120, 34)) as pilot:
            await pilot.pause()
            if place != 'notes':
                await app.choose(place)
            app.query_one('#list', Tree).select_node(node(app, open_path))
            await pilot.pause()
            return await body(app, pilot)

    return asyncio.run(go())


# --- core and helpers ---------------------------------------------------------------------

def test_resolve_with_text_rules(plan: Path) -> None:
    conflicted(plan)
    current = (plan / PATH).read_text()
    tag = docs.version_tag(current)
    with pytest.raises(docs.DocError, match='still has conflict markers'):
        docs.resolve_with_text(plan, ROOTS, PATH, tag, current)
    with pytest.raises(docs.DocError, match='changed since you opened it'):
        docs.resolve_with_text(plan, ROOTS, PATH, 'aaaaaaaaaaaa', NOTE)
    result = docs.resolve_with_text(plan, ROOTS, PATH, tag, NOTE.replace('a1', 'a1 both'), who='tom')
    assert not result['conflicted'] and not docs.is_conflicted(plan, PATH)
    last = docs.log_entries(plan)[-1]
    assert (last['op'], last['who'], last['before'], last['after']) == ('resolve', 'tom', tag, result['version'])
    with pytest.raises(docs.DocError, match='not marked conflicted'):
        docs.resolve_with_text(plan, ROOTS, PATH, result['version'], NOTE)


def test_history_is_newest_first_without_seen_and_follows_moves(plan: Path) -> None:
    docs.read_doc(plan, ROOTS, PATH)  # a `seen` line
    edit(plan, '## Beta\nb1 x\nb2\n\n', 'codex1', section='Beta')
    docs.move_doc(plan, ROOTS, PATH, 'notes/old/plan.md', who='claude2')
    entries = history(plan, 'notes/old/plan.md')
    assert [(e['op'], e['who']) for e in entries] == [('move', 'claude2'), ('edit', 'codex1'), ('start', '')]
    assert entries[-1]['after'] == docs.version_tag(NOTE)  # the `seen` version, restorable


def test_change_view_is_readable() -> None:
    view = change_view(NOTE, NOTE.replace('b1', 'b1 new')).plain
    assert '▸ Plan › Beta' in view and 'Before\n  b1\n' in view and 'After\n  b1 new\n' in view and '@@' not in view
    added = change_view(NOTE, NOTE + '\n## Delta\nd1\n').plain
    assert 'Added' in added and 'Before' not in added
    assert change_view(NOTE, NOTE).plain == 'No change to the text.'


def test_find_and_apply_conflicts() -> None:
    text = 'x\n<<<<<<< ours\nmine\n=======\ntheirs\n>>>>>>> theirs\ny\n'
    [conflict] = find_conflicts(text)
    assert (conflict.ours, conflict.theirs) == ('mine\n', 'theirs\n')
    assert apply_choices(text, [conflict], ['both\n']) == 'x\nboth\ny\n'
    assert apply_choices(text, [conflict], [None]) == text
    assert find_conflicts('<<<<<<< ours\nno end\n') == []


# --- the app: history and restore -----------------------------------------------------------

def test_history_lists_entries_newest_first(plan: Path) -> None:
    edit(plan, '## Alpha\na1 codex\na2\n\n', 'codex1', section='Alpha')
    edit(plan, '## Beta\nb1 claude2\nb2\n\n', 'claude2', section='Beta')

    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('h')
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, History)
        labels = [str(o.prompt) for o in screen.query_one('#entries', OptionList).options]
        return labels, str(screen.query_one('#change-text').render())

    labels, change = play(plan, body)
    assert 'claude2 edited › Beta' in labels[0] and 'codex1 edited › Alpha' in labels[1]
    assert 'starting version' in labels[-1] and len(labels) == 3
    assert 'After' in change and 'b1 claude2' in change


def test_restore_writes_a_new_logged_version(plan: Path) -> None:
    first = docs.version_tag(NOTE)
    edit(plan, '## Beta\nb1 later\nb2\n\n', 'codex1', section='Beta')

    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('h')
        await pilot.pause()
        entries = app.screen.query_one('#entries', OptionList)
        entries.highlighted = len(entries.options) - 1  # the oldest: how the doc was first seen
        await pilot.press('r')
        await pilot.pause()
        assert isinstance(app.screen, Ask)
        await pilot.press('y')
        await pilot.pause()
        return app.said[-1], app.text

    said, shown = play(plan, body)
    assert (plan / PATH).read_text() == NOTE and shown == NOTE
    last = docs.log_entries(plan)[-1]
    assert (last['op'], last['who'], last['to']) == ('revert', 'tom', first)
    assert said.startswith(f'Restored {PATH} to {first}')


def test_restore_clash_uses_the_clash_screen(plan: Path) -> None:
    edit(plan, '## Beta\nb1 one\nb2\n\n', 'codex1', section='Beta')

    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('h')
        await pilot.pause()
        edit(plan, '## Beta\nb1 two\nb2\n\n', 'codex1', section='Beta')  # after the app opened the doc
        entries = app.screen.query_one('#entries', OptionList)
        entries.highlighted = len(entries.options) - 1
        await pilot.press('r', 'y')
        await pilot.pause()
        clash = app.screen
        assert isinstance(clash, Clash) and not clash.query('#reload') and clash.who == ['codex1']
        await pilot.click('#merge')
        await pilot.pause()
        return app.said[-1]

    said = play(plan, body)
    assert 'conflict(s) marked' in said and docs.is_conflicted(plan, PATH)


def test_project_docs_history_but_no_restore(plan: Path) -> None:
    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('h')
        await pilot.pause()
        await pilot.press('r')
        await pilot.pause()
        return isinstance(app.screen, History), app.said[-1]

    on_history, said = play(plan, body, 'README.md', 'project')
    assert on_history and 'through a PR' in said


# --- the app: conflicts --------------------------------------------------------------------

def test_conflicted_doc_is_resolved_by_picking_sides(plan: Path) -> None:
    conflicted(plan)

    async def body(app: Recording, pilot: Pilot) -> Any:
        assert 'press e to resolve' in str(app.query_one('#doc-title').render())
        await pilot.press('e')
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, Resolve) and len(screen.conflicts) == 2 and screen.ours_by == 'claude2'
        await pilot.press('ctrl+s')
        await pilot.pause()
        assert '2 conflict(s) still need a choice.' == app.said[-1]
        screen.query_one('#ours-0', Button).press()
        screen.query_one('#theirs-1', Button).press()
        await pilot.pause()
        await pilot.press('ctrl+s')
        await pilot.pause()
        return app.screen is app.screen_stack[0], app.said[-1], app.text

    back, said, shown = play(plan, body)
    text = (plan / PATH).read_text()
    assert back and said.startswith(f'Resolved {PATH}')
    assert 'a1 tom' in text and 'b1 codex' in text and '<<<<<<<' not in text and shown == text
    assert not docs.is_conflicted(plan, PATH)
    last = docs.log_entries(plan)[-1]
    assert (last['op'], last['who']) == ('resolve', 'tom')


def test_resolve_with_a_marker_left_is_refused(plan: Path) -> None:
    conflicted(plan)

    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('e')
        await pilot.pause()
        screen = app.screen
        screen.query_one('#both-0', Button).press()
        screen.query_one('#edit-1', Button).press()
        await pilot.pause()
        assert isinstance(app.screen, EditPiece)
        app.screen.query_one('#piece').load_text('<<<<<<< ours\nb1 tom\n')
        await pilot.press('ctrl+s')
        await pilot.pause()
        await pilot.press('ctrl+s')
        await pilot.pause()
        return app.screen is screen, app.said[-1]

    stayed, said = play(plan, body)
    assert stayed and 'still has conflict markers' in said and docs.is_conflicted(plan, PATH)


def test_broken_markers_are_refused_by_resolve(plan: Path) -> None:
    conflicted(plan)
    (plan / PATH).write_text('# Plan\n\n<<<<<<< ours\nhalf a conflict\n')

    async def body(app: Recording, pilot: Pilot) -> Any:
        await pilot.press('e')
        await pilot.pause()
        assert isinstance(app.screen, Resolve) and app.screen.conflicts == []
        await pilot.press('ctrl+s')
        await pilot.pause()
        return app.said[-1]

    assert 'still has conflict markers' in play(plan, body)
    assert docs.is_conflicted(plan, PATH)
