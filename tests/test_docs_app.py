import asyncio
from pathlib import Path

import pytest
from textual.widgets import OptionList, Tree
from textual.widgets.markdown import MarkdownTableOfContents

from tomville.cli import main
from tomville.core import docs
from tomville.tui import docs_app
from tomville.tui.docs_app import DocsApp, DocViewer

LONG = '# Plan\n\nIntro.\n\n' + ''.join(f'## Part {n}\n\n' + 'Some words.\n\n' * 12 for n in range(1, 6))


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'notes/team').mkdir(parents=True)
    (tmp_path / 'notes/plan.md').write_text(LONG)
    (tmp_path / 'notes/team/who.md').write_text('# Who\n\nclaude2 draws.\n')
    (tmp_path / 'notes/todo.txt').write_text('not a doc')
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs/guide.md').write_text('# Guide\n')
    (tmp_path / 'README.md').write_text('# Readme\n')
    (tmp_path / 'tool.py').write_text('print(1)\n')
    return tmp_path


def labels(app):
    """(folder or doc path, label text) of every node in the list."""
    out = []

    def walk(node):
        for child in node.children:
            data = child.data or {}
            out.append((data.get('doc') or data.get('folder'), str(child.label)))
            walk(child)

    walk(app.query_one('#list', Tree).root)
    return out


def node(app, path):
    found = []

    def walk(item):
        for child in item.children:
            if (child.data or {}).get('doc') == path:
                found.append(child)
            walk(child)

    walk(app.query_one('#list', Tree).root)
    return found[0]


def run(project, body, size=(120, 30), poll=docs_app.POLL_SECONDS):
    async def go():
        app = DocsApp(project, poll=poll)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            return await body(app, pilot)

    return asyncio.run(go())


def where(app):
    return str(app.query_one('#where').render())


def test_places_switch_and_list_only_md(project):
    async def body(app, pilot):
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


def test_folders_open_and_close_and_stay(project):
    async def body(app, pilot):
        tree = app.query_one('#list', Tree)
        folder = next(n for n in tree.root.children if (n.data or {}).get('folder') == 'team')
        folder.collapse()
        await pilot.pause()
        await app.action_refresh()
        folder = next(n for n in tree.root.children if (n.data or {}).get('folder') == 'team')
        return folder.is_expanded

    assert run(project, body) is False


def test_doc_opens_formatted_with_outline_that_jumps(project):
    async def body(app, pilot):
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


def test_outside_change_refreshes_list_and_open_doc(project):
    async def body(app, pilot):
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


def test_conflicted_doc_shows_warning(project):
    base = docs.read_doc(project, ('.', 'notes'), 'notes/team/who.md')['version']
    (project / 'notes/team/who.md').write_text('# Who\n\nsomeone else.\n')
    docs.edit_doc(project, ('.', 'notes'), 'notes/team/who.md', base, '# Who\n\nme.\n', merge=True)

    async def body(app, pilot):
        app.query_one('#list', Tree).select_node(node(app, 'notes/team/who.md'))
        await pilot.pause()
        return dict(labels(app))['notes/team/who.md'], str(app.query_one('#doc-title').render())

    label, title = run(project, body)
    assert label.startswith('⚠ Who') and title.startswith('⚠ conflicted')


def test_no_project_docs_root(project):
    async def body(app, pilot):
        await app.choose('project')
        return labels(app)

    (project / '.tomville').mkdir()
    app_rows = asyncio.run(_with_roots(project, ('notes',), body))
    assert 'only notes/' in app_rows[0][1]


async def _with_roots(project, roots, body):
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


def test_doc_in_a_terminal_opens_the_app(tmp_path, monkeypatch):
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    monkeypatch.setattr('sys.stdout.isatty', lambda: True)
    opened = []
    monkeypatch.setattr(DocsApp, 'run', lambda self: opened.append((self.project, self.roots)))
    assert main(['doc', '-C', str(tmp_path)]) == 0
    assert opened == [(tmp_path.resolve(), ('.', 'notes'))]
