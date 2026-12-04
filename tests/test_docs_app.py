from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from textual.pilot import Pilot
from textual.screen import Screen
from textual.widgets import OptionList, Tree
from textual.widgets.tree import TreeNode
from textual.widgets.markdown import MarkdownTableOfContents

from tomville.cli import main
from tomville.core import docs
from tomville.tui import docs_app
from tomville.tui.docs_app import DocsApp, DocViewer

Body = Callable[[DocsApp, Pilot], Awaitable[Any]]

LONG = '# Plan\n\nIntro.\n\n' + ''.join(f'## Part {n}\n\n' + 'Some words.\n\n' * 12 for n in range(1, 6))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / 'notes/team').mkdir(parents=True)
    (tmp_path / 'notes/plan.md').write_text(LONG)
    (tmp_path / 'notes/team/who.md').write_text('# Who\n\nclaude2 draws.\n')
    (tmp_path / 'notes/todo.txt').write_text('not a doc')
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs/guide.md').write_text('# Guide\n')
    (tmp_path / 'README.md').write_text('# Readme\n')
    (tmp_path / 'tool.py').write_text('print(1)\n')
    return tmp_path


def labels(app: DocsApp) -> list[tuple[str | None, str]]:
    """(folder or doc path, label text) of every node in the list."""
    out = []

    def walk(node: TreeNode) -> None:
        for child in node.children:
            data = child.data or {}
            out.append((data.get('doc') or data.get('folder'), str(child.label)))
            walk(child)

    walk(app.query_one('#list', Tree).root)
    return out


def node(app: DocsApp, path: str) -> TreeNode:
    found: list[TreeNode] = []

    def walk(item: TreeNode) -> None:
        for child in item.children:
            if (child.data or {}).get('doc') == path:
                found.append(child)
            walk(child)

    walk(app.query_one('#list', Tree).root)
    return found[0]


def run(project: Path, body: Body, size: tuple[int, int] = (120, 30), poll: float = docs_app.POLL_SECONDS) -> Any:
    async def go() -> Any:
        app = DocsApp(project, poll=poll)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            return await body(app, pilot)

    return asyncio.run(go())


def where(app: DocsApp) -> str:
    return str(app.query_one('#where').render())


def test_places_switch_and_list_only_md(project: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        assert where(app) == f'Team notes · {project / "notes"}'
        notes = labels(app)
        assert [path for path, _ in notes] == ['notes/plan.md', 'team', 'notes/team/who.md']
        assert notes[0][1].startswith('Plan  ')
        app.query_one('#places', OptionList).focus()
        await pilot.press('down', 'enter')
        await pilot.pause()
        assert where(app) == f'Project docs · {project}'
        paths = [path for path, _ in labels(app)]
        assert paths == ['README.md', 'docs', 'docs/guide.md']  # no notes/, no code
        assert app.query_one('#list', Tree).has_focus  # choosing a place moves on to its list
        app.query_one('#places', OptionList).focus()
        await pilot.press('up', 'enter')
        await pilot.pause()
        return where(app)

    assert run(project, body).startswith('Team notes')


def test_folders_open_and_close_and_stay(project: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        tree = app.query_one('#list', Tree)
        folder = next(n for n in tree.root.children if (n.data or {}).get('folder') == 'team')
        folder.collapse()
        await pilot.pause()
        await app.action_refresh()
        folder = next(n for n in tree.root.children if (n.data or {}).get('folder') == 'team')
        return folder.is_expanded

    assert run(project, body) is False


def test_doc_opens_formatted_with_outline_that_jumps(project: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        tree = app.query_one('#list', Tree)
        tree.select_node(node(app, 'notes/plan.md'))
        await pilot.pause()
        viewer = app.query_one(DocViewer)
        assert app.open_path == 'notes/plan.md'
        assert len(viewer.query("MarkdownH1")) == 1 and len(viewer.query("MarkdownH2")) == 5
        assert 'notes/plan.md' in str(app.query_one('#doc-title').render())
        assert viewer.scroll_y == 0
        outline = viewer.query_one(MarkdownTableOfContents).query_one(Tree)
        last = [n for n in outline.root.children[0].children if 'Part 5' in str(n.label)][0]
        outline.select_node(last)
        await pilot.pause()
        return viewer.scroll_y

    assert run(project, body, size=(120, 20)) > 0


def test_outside_change_refreshes_list_and_open_doc(project: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        app.query_one('#list', Tree).select_node(node(app, 'notes/team/who.md'))
        await pilot.pause()
        (project / 'notes/team/who.md').write_text('# Who now\n\nclaude2 and codex1.\n')
        (project / 'notes/new.md').write_text('# Fresh\n')
        await pilot.pause(.3)
        return app.text, [label for _, label in labels(app)]

    text, names = run(project, body, poll=.05)
    assert 'codex1' in text
    assert any(name.startswith('Who now') for name in names) and any(name.startswith('Fresh') for name in names)
    assert any(e['who'] == docs.OUTSIDE for e in docs.log_entries(project))


def test_conflicted_doc_shows_warning(project: Path) -> None:
    base = docs.read_doc(project, ('.', 'notes'), 'notes/team/who.md')['version']
    (project / 'notes/team/who.md').write_text('# Who\n\nsomeone else.\n')
    docs.edit_doc(project, ('.', 'notes'), 'notes/team/who.md', base, '# Who\n\nme.\n', merge=True)

    async def body(app: DocsApp, pilot: Pilot) -> Any:
        app.query_one('#list', Tree).select_node(node(app, 'notes/team/who.md'))
        await pilot.pause()
        return dict(labels(app))['notes/team/who.md'], str(app.query_one('#doc-title').render())

    label, title = run(project, body)
    assert label.startswith('⚠ Who') and title.startswith('⚠ conflicted')


def test_no_project_docs_root(project: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        await app.choose('project')
        return labels(app)

    (project / '.tomville').mkdir()
    app_rows = asyncio.run(_with_roots(project, ('notes',), body))
    assert 'only notes/' in app_rows[0][1]


async def _with_roots(project: Path, roots: tuple[str, ...], body: Body) -> Any:
    app = DocsApp(project, roots=roots)
    async with app.run_test(size=(120, 30)) as pilot:
        await pilot.pause()
        return await body(app, pilot)


def test_doc_without_tty_prints_usage_as_before(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    with pytest.raises(SystemExit) as exit:
        main(['doc', '-C', str(tmp_path)])
    assert exit.value.code == 2
    err = capsys.readouterr().err
    assert '{list,search,move,delete,read,new,edit,resolve,log,diff,revert,drafts,draft}' in err and 'required: doc_command' in err


def test_doc_in_a_terminal_opens_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    monkeypatch.setattr('sys.stdout.isatty', lambda: True)
    monkeypatch.setattr('tomville.core.tasks.agent_from_pane', lambda: 'claude2')
    opened = []
    monkeypatch.setattr(DocsApp, 'run', lambda self: opened.append((self.project, self.roots, self.who)))
    assert main(['doc', '-C', str(tmp_path)]) == 0
    assert opened == [(tmp_path.resolve(), ('.', 'notes'), 'claude2')]


# --- New and Edit (#130) ------------------------------------------------------------------

from textual.widgets import Input, TextArea

from tomville.tui.docs_edit import Ask, Clash, Editor, NewDoc, slug, writers_since

ROOTS = ('.', 'notes')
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
    (tmp_path / 'notes/plan.md').write_text(NOTE)
    (tmp_path / 'README.md').write_text('# Readme\n')
    return tmp_path


def play(project: Path, body: Body, size: tuple[int, int] = (120, 34)) -> Any:
    async def go() -> Any:
        app = Recording(project, who='tom', poll=60)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            return await body(app, pilot)

    return asyncio.run(go())


async def open_plan(app: DocsApp, pilot: Pilot, section: str | None = None) -> Screen:
    app.query_one('#list', Tree).select_node(node(app, 'notes/plan.md'))
    await pilot.pause()
    if section:
        outline = app.query_one(DocViewer).table_of_contents.query_one(Tree)
        outline.focus()
        found: list[TreeNode] = []

        def walk(item: TreeNode) -> None:
            for child in item.children:
                if section in str(child.label):
                    found.append(child)
                walk(child)

        walk(outline.root)
        outline.move_cursor(found[0])
    await pilot.press('e')
    await pilot.pause()
    return app.screen


def test_slug() -> None:
    assert slug('Check the Repro!') == 'check-the-repro' and slug('***') == 'doc'


def test_new_doc_in_a_new_folder(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        await pilot.press('n')
        await pilot.pause()
        assert isinstance(app.screen, NewDoc)
        await pilot.press(*'Check notes')
        app.screen.query_one('#folder', Input).value = 'm21/checks'
        await pilot.pause()
        assert 'notes/m21/checks/check-notes.md' in str(app.screen.query_one('#target').render())
        app.screen.query_one('#title', Input).focus()
        await pilot.press('enter')
        await pilot.pause()
        return app.open_path, [p for p, _ in labels(app)], app.said

    path, paths, said = play(plan, body)
    assert path == 'notes/m21/checks/check-notes.md'
    assert (plan / path).read_text() == '# Check notes\n\n'
    assert 'm21' in paths and 'm21/checks' in paths and path in paths
    assert [e for e in docs.log_entries(plan) if e['op'] == 'new'][0]['who'] == 'tom'
    assert said[-1] == f'Created {path}.'


def test_new_project_doc_is_refused_it_needs_a_branch(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        await pilot.press('n')
        await pilot.pause()
        app.screen.query_one('#place').value = 'project'
        app.screen.query_one('#title', Input).value = 'Draft'
        await pilot.pause()
        app.screen.create()
        await pilot.pause()
        return app.said

    said = play(plan, body)[-1]
    assert 'branch' in said and 'draft' in said
    assert not (plan / 'draft.md').exists()


def test_edit_a_section_and_save(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        editor = await open_plan(app, pilot, 'Beta')
        assert isinstance(editor, Editor) and editor.section == 'Plan > Beta'
        area = editor.query_one('#editor', TextArea)
        assert area.text == '## Beta\nb1\nb2\n\n'
        area.move_cursor((1, 2))
        await pilot.press(*' edited')
        assert editor.dirty
        await pilot.press('ctrl+t')  # preview
        await pilot.pause()
        assert editor.has_class('preview') and editor.query('#preview MarkdownH2')
        await pilot.press('ctrl+t', 'ctrl+s')
        await pilot.pause()
        assert not editor.dirty and app.said[-1] == 'Saved.'
        await pilot.press('escape')
        await pilot.pause()
        return app.screen is app.screen_stack[0], app.text

    back, text = play(plan, body)
    assert back and 'b1 edited' in text
    assert (plan / 'notes/plan.md').read_text() == NOTE.replace('b1', 'b1 edited')
    last = docs.log_entries(plan)[-1]
    assert (last['who'], last['section'], last['op']) == ('tom', 'Plan > Beta', 'edit')


def test_edit_whole_doc_when_outline_not_focused(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        return await open_plan(app, pilot)

    editor = play(plan, body)
    assert editor.section is None and editor.saved == NOTE


def test_disjoint_cli_edit_is_merged(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        editor = await open_plan(app, pilot, 'Beta')
        base = editor.base
        docs.edit_doc(plan, ROOTS, 'notes/plan.md', base, '## Alpha\na1 by codex\na2\n\n', section='Alpha', who='codex1')
        editor.query_one('#editor', TextArea).load_text('## Beta\nb1 by tom\nb2\n\n')
        await pilot.press('ctrl+s')
        await pilot.pause()
        return app.said[-1], editor.base, editor.dirty

    said, base, dirty = play(plan, body)
    assert said == "Saved: merged with codex1's change."
    text = (plan / 'notes/plan.md').read_text()
    assert 'a1 by codex' in text and 'b1 by tom' in text and base == docs.version_tag(text) and not dirty


async def clash(app: DocsApp, pilot: Pilot, plan: Path) -> Editor:
    editor = await open_plan(app, pilot, 'Beta')
    docs.edit_doc(plan, ROOTS, 'notes/plan.md', editor.base, '## Beta\nb1 by codex\nb2\n\n', section='Beta', who='codex1')
    editor.query_one('#editor', TextArea).load_text('## Beta\nb1 by tom\nb2\n\n')
    await pilot.press('ctrl+s')
    await pilot.pause()
    assert isinstance(app.screen, Clash) and app.screen.who == ['codex1']
    assert '+b1 by codex' in app.screen.diff
    return editor


def test_overlap_opens_clash_and_cancel_keeps_both_sides(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        editor = await clash(app, pilot, plan)
        await pilot.press('escape')
        await pilot.pause()
        return app.screen is editor, editor.text

    back, mine = play(plan, body)
    assert back and 'b1 by tom' in mine
    assert 'b1 by codex' in (plan / 'notes/plan.md').read_text()


def test_clash_reload_theirs_keeps_mine_to_copy(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        editor = await clash(app, pilot, plan)
        await pilot.click('#reload')
        await pilot.pause()
        mine = editor.query_one('#mine', TextArea)
        result = editor.text, mine.text, mine.has_class('shown'), editor.dirty
        editor.query_one('#editor', TextArea).load_text('## Beta\nb1 by both\nb2\n\n')
        await pilot.press('ctrl+s')
        await pilot.pause()
        return result

    theirs, mine, shown, dirty = play(plan, body)
    assert 'b1 by codex' in theirs and 'b1 by tom' in mine and shown and not dirty
    assert 'b1 by both' in (plan / 'notes/plan.md').read_text()


def test_clash_merge_with_markers(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        await clash(app, pilot, plan)
        await pilot.click('#merge')
        await pilot.pause()
        return app.screen is app.screen_stack[0], dict(labels(app))['notes/plan.md']

    back, label = play(plan, body)
    text = (plan / 'notes/plan.md').read_text()
    assert back and '<<<<<<< ours' in text and label.startswith('⚠')
    assert docs.is_conflicted(plan, 'notes/plan.md')


def test_unsaved_text_asks_before_quit_and_close(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        editor = await open_plan(app, pilot)
        await pilot.press('x')
        await pilot.press('ctrl+q')
        await pilot.pause()
        assert isinstance(app.screen, Ask)
        await pilot.press('n')
        await pilot.pause()
        assert app.screen is editor
        await pilot.press('escape')
        await pilot.pause()
        assert isinstance(app.screen, Ask)
        await pilot.press('n')
        await pilot.pause()
        await pilot.press('ctrl+q')
        await pilot.pause()
        await pilot.press('y')
        await pilot.pause()
        return app.is_running

    assert play(plan, body) is False
    assert (plan / 'notes/plan.md').read_text() == NOTE


def test_project_docs_edit_as_a_draft(plan: Path) -> None:
    async def body(app: DocsApp, pilot: Pilot) -> Any:
        await app.choose('project')
        app.query_one('#list', Tree).select_node(node(app, 'README.md'))
        await pilot.pause()
        title = str(app.query_one('#doc-title').render())
        await pilot.press('e')
        await pilot.pause()
        editor = app.screen
        return isinstance(editor, Editor) and editor.whole == '# Readme\n', title, str(editor.query_one('#edit-title').render())

    draft_editor, title, edit_title = play(plan, body)
    assert draft_editor and 'edits become a draft' in title and 'as a draft for a PR' in edit_title


def test_writers_since(plan: Path) -> None:
    base = docs.read_doc(plan, ROOTS, 'notes/plan.md')['version']
    docs.edit_doc(plan, ROOTS, 'notes/plan.md', base, 'x\n', section='Gamma', mode='append', who='codex1')
    assert writers_since(plan, 'notes/plan.md', base) == ['codex1']
    assert writers_since(plan, 'notes/plan.md', base, skip_last=True) == []
