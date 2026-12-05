"""The Docs shortcut legend works through real bindings, including while typing and in dialogs."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import Footer, Input, Static, TextArea
from textual.widgets._footer import FooterKey

from tomville.tui.docs_app import DocsApp
from tomville.tui.docs_edit import Ask, Clash, Editor, NewDoc
from tomville.tui.docs_manage import Search
from tomville.tui.docs_history import EditPiece, History, Resolve
from tomville.tui.docs_shortcuts import Shortcuts, legend, screen_types, shortcut_lines

NOTE = '# Plan\n\n## Repro\nOld text.\n'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes/check.md').write_text(NOTE)
    return tmp_path


def test_every_described_binding_is_listed(project: Path) -> None:
    app = DocsApp(project)
    text = legend(app).plain
    for name, screen in screen_types(app):
        rows = shortcut_lines(screen, name)
        for binding in Binding.make_bindings(screen.BINDINGS):
            if binding.description:
                assert any(description.startswith(binding.description) for _, description in rows)
                assert binding.description in text
    assert 'asks if unsaved' in text and 'outline section when focused' in text and '⚠ opens Resolve' in text
    assert 'Merge with markers / Reload theirs / Cancel' in text
    assert 'Ours / Theirs / Both / Write it…' in text
    assert ('Enter', 'Create') in shortcut_lines(NewDoc, 'NewDoc')


def test_search_move_delete_are_in_the_legend(project: Path) -> None:
    # #132's keys and screens appear without another hand-maintained list.
    text = legend(DocsApp(project)).plain
    rows = dict(shortcut_lines(DocsApp, 'Browse'))
    assert rows['/'] == 'Search' and rows['m'].startswith('Move/Rename') and rows['d'].startswith('Delete')
    assert 'Move or rename' in text and 'Close search' in text and 'Search as you type' in text


@pytest.mark.parametrize('where', ['browse', 'editor', 'history', 'new', 'clash', 'resolve', 'piece', 'ask', 'search', 'move'])
@pytest.mark.parametrize('close_key', ['escape', 'question_mark'])
def test_help_opens_from_every_screen_and_restores_state(project: Path, where: str, close_key: str) -> None:
    async def scenario() -> None:
        app = DocsApp(project, poll=60)
        async with app.run_test(size=(110, 24)) as pilot:
            await app.open_doc('notes/check.md')
            if where == 'editor':
                await pilot.press('e')
                app.screen.query_one('#editor', TextArea).load_text(NOTE + 'Unsaved text.\n')
            elif where == 'history':
                await pilot.press('h')
                assert isinstance(app.screen, History)
            elif where == 'new':
                await pilot.press('n')
                app.screen.query_one('#title', Input).value = 'Still unsaved'
            elif where == 'clash':
                app.push_screen(Clash('notes/check.md', ['codex1'], '-old\n+new\n'))
            elif where == 'resolve':
                app.push_screen(Resolve(app.place, 'notes/check.md', app.version or '', NOTE))
            elif where == 'piece':
                app.push_screen(EditPiece('Unfinished resolution'))
            elif where == 'ask':
                app.push_screen(Ask('Discard changes?'))
            elif where == 'search':
                await pilot.press('slash', *'Repro')
                assert isinstance(app.screen, Search)
            elif where == 'move':
                await pilot.press('m')
                app.screen.query_one('#name', Input).value = 'renamed'
            await pilot.pause()
            origin, focused = app.screen, app.focused
            footer = origin.query_one(Footer)
            assert footer.region.bottom <= 24
            assert any(key.key == 'question_mark' and key.description == 'Keys' for key in footer.query(FooterKey))
            editor_text = origin.query_one(TextArea).text if origin.query(TextArea) else None
            await pilot.press('question_mark')
            assert isinstance(app.screen, Shortcuts)
            assert 'Browse' in str(app.screen.query_one('#keys-text', Static).render())
            await pilot.press(close_key)
            assert app.screen is origin and app.focused is focused
            if editor_text is not None:
                assert origin.query_one(TextArea).text == editor_text
            if where == 'new':
                assert origin.query_one('#title', Input).value == 'Still unsaved'
            if where == 'search':
                assert origin.query_one('#query', Input).value == 'Repro'
            if where == 'move':
                assert origin.query_one('#name', Input).value == 'renamed'
            if where == 'editor':
                assert isinstance(origin, Editor) and origin.dirty
            assert (project / 'notes/check.md').read_text() == NOTE

    asyncio.run(scenario())


def test_tablet_layout_scroll_and_screenshot(project: Path, tmp_path: Path) -> None:
    async def scenario() -> None:
        app = DocsApp(project, poll=60)
        async with app.run_test(size=(110, 24)) as pilot:
            await pilot.press('question_mark')
            help_screen = app.screen
            assert isinstance(help_screen, Shortcuts)
            scroll = help_screen.query_one('#keys-scroll', VerticalScroll)
            assert scroll.region.width <= 110 and scroll.region.bottom < 24
            assert help_screen.query_one('#keys-title', Static).region.y >= 0
            help_footer = help_screen.query_one(Footer)
            assert help_footer.region.bottom <= 24
            assert any(key.key == 'question_mark' and key.description == 'Keys' for key in help_footer.query(FooterKey))
            await pilot.press('end')
            await pilot.pause()
            assert scroll.scroll_y > 0
            # This is the same SVG capture used for the issue's headless visual Check.
            target = app.save_screenshot('docs-shortcuts.svg', path=str(tmp_path))
            assert Path(target).read_text().startswith('<svg')

    asyncio.run(scenario())
