"""The workspace office UI (#202, ported from #125 by IamDavidLe) and the `ui` switch.

No herdr, no network: demo data and hand-made agents and cards only.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from textual.widgets import Button

from tomville.cli import main
from tomville.core.models import (Agent, AgentStatusChanged, AttentionItem, Card, Column, Severity, Status,
                                  TimelineEvent, TimelineType)
from tomville.core.settings import AgentSpec, OfficeSettings, load_settings
from tomville.tui.app import TomvilleApp
from tomville.tui.office import OfficeView
from tomville.tui.workspace import WorkspaceApp
from tomville.tui.workspace.board import board_layout, overflow_label
from tomville.tui.workspace.office import WorkspaceOfficeView, short_label
from tomville.tui.workspace.panels import (AttentionPanel, BoardPanel, EventsPanel, SidebarResizeHandle,
                                           SidebarWidthHandle, TeamPanel, timeline_line)
from tomville.tui.workspace.screens import (FocusScreen, HelpScreen, MenuScreen, OptionsScreen, PerformanceScreen,
                                            TaskFilterScreen)

SIZES = [(80, 24), (100, 30), (140, 40), (237, 64), (50, 70)]


def workspace(tmp_path: Path, **settings: object) -> WorkspaceApp:
    return WorkspaceApp(project=tmp_path, settings=OfficeSettings(**settings), live=False)


def board_text(app: WorkspaceApp) -> str:
    return app.query_one(BoardPanel).query_one('Static').render().plain


# --- the switch ----------------------------------------------------------------------------------

def test_classic_stays_the_default_and_ui_is_checked(tmp_path: Path) -> None:
    assert OfficeSettings().ui == 'classic'
    assert load_settings(tmp_path, ui='workspace').ui == 'workspace'
    with pytest.raises(ValueError, match='ui'):
        OfficeSettings(ui='fancy')
    path = tmp_path / 'settings.toml'
    path.write_text('ui = "fancy"\n')
    settings = load_settings(tmp_path, config=path)  # a bad saved choice opens classic, with a notice (#210)
    assert settings.ui == 'classic' and "'fancy'" in settings.ui_notice and 'classic' in settings.ui_notice
    overridden = load_settings(tmp_path, config=path, ui='workspace')
    assert overridden.ui == 'workspace' and overridden.ui_notice == ''


@pytest.mark.parametrize(('argv', 'expected'), [([], TomvilleApp), (['--ui', 'workspace'], WorkspaceApp),
                                               (['--ui', 'classic'], TomvilleApp)])
def test_the_cli_starts_the_chosen_ui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str],
                                      expected: type) -> None:
    started: list[type] = []
    monkeypatch.setattr(TomvilleApp, 'run', lambda self: started.append(type(self)))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'none.toml'))
    assert main([*argv, '--demo', '-C', str(tmp_path)]) == 0
    assert started == [expected]


def test_config_set_ui_is_used_at_the_next_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / 'settings.toml'
    assert main(['config', 'set', 'ui', 'workspace', '--config', str(path)]) == 0
    assert 'next start' in capsys.readouterr().out
    with pytest.raises(SystemExit) as refused:
        main(['config', 'set', 'ui', 'nope', '--config', str(path)])
    assert refused.value.code == 2 and 'workspace' in path.read_text()
    started: list[type] = []
    monkeypatch.setattr(TomvilleApp, 'run', lambda self: started.append(type(self)))
    assert main(['--demo', '--config', str(path), '-C', str(tmp_path)]) == 0
    assert started == [WorkspaceApp]


# --- both UIs at the office sizes ----------------------------------------------------------------

@pytest.mark.parametrize('size', SIZES)
@pytest.mark.parametrize('kind', [TomvilleApp, WorkspaceApp])
def test_both_uis_draw_the_demo_at_every_size(tmp_path: Path, size: tuple[int, int], kind: type) -> None:
    async def run() -> None:
        app = kind(project=tmp_path, settings=OfficeSettings(demo=True), live=False)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            office = app.query_one(OfficeView)
            assert office.world.size == (office.size.width, office.size.height)
            drawn = office.render().plain
            assert 'codex1' in drawn or 'C1' in drawn
            assert all(len(line) <= office.size.width for line in drawn.splitlines())
            for _ in range(100):  # #227: the pets settle at their seats; blocked codex1 blinks and jumps there
                office.world.tick(0.1)
            for phase in (0.0, 0.3, 0.6, 0.9):
                office.world.time = phase
                drawn = office.render().plain
                assert 'codex1' in drawn or 'C1' in drawn, (phase, drawn)

    asyncio.run(run())


def test_portrait_sidebar_floats_over_the_office_without_grips(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path, demo=True)
        async with app.run_test(size=(80, 50)) as pilot:
            await pilot.pause()
            office = app.query_one(OfficeView)
            assert app.query_one('#sidebar').display and app.query_one('#main').has_class('sidebar-overlay')
            assert office.region.width == 80  # the office keeps its rows and columns
            assert not app.query_one(SidebarWidthHandle).display
            assert not any(grip.display for grip in app.query(SidebarResizeHandle))
            width = app.sidebar_width
            app.resize_sidebar_width(4)
            assert app.sidebar_width == width
            await pilot.press('t')
            assert not app.query_one('#sidebar').display
            app._sidebar_visible = None
            await pilot.resize_terminal(140, 40)
            await pilot.pause()
            assert not app.query_one('#main').has_class('sidebar-overlay')
            assert app.query_one(SidebarWidthHandle).display

    asyncio.run(run())


def test_landscape_sidebar_can_be_resized(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path, demo=True)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            sidebar = app.query_one('#sidebar')
            before = sidebar.region.width
            await pilot.press('alt+right')
            await pilot.pause()
            assert sidebar.region.width == before + 2
            team, board = app.query_one(TeamPanel), app.query_one(BoardPanel)
            team_h, board_h = team.region.height, board.region.height
            app.resize_sidebar_split('team', 'board', 2)
            await pilot.pause()
            assert (team.region.height, board.region.height) == (team_h + 2, board_h - 2)
            app.resize_sidebar_split('team', 'board', -100)  # never below three rows
            await pilot.pause()
            assert team.region.height == 3

    asyncio.run(run())


# --- header, command bar, menu, options, help ----------------------------------------------------

def test_header_and_command_bar(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path, demo=True)
        async with app.run_test(size=(140, 40)) as pilot:
            title = app.query_one('#office-title').render().plain
            assert 'TOMVILLE' in title and tmp_path.name.upper()[:0] in title and 'Overview · DEMO' in title
            assert app.query_one('#office-options', Button).label.plain == 'Menu'
            sidebar = app.query_one('#sidebar')
            shown = sidebar.display
            await pilot.click('#command-sidebar')
            assert sidebar.display != shown
            fps = app.fps
            await pilot.click('#command-fps')
            assert app.fps != fps
            await pilot.click('#command-diagnostics')
            assert isinstance(app.screen, PerformanceScreen)
            assert 'Frame rate' in app.screen.query_one('#performance-metrics').render().plain
            await pilot.press('escape')
            style = app.sprites.style
            await pilot.click('#command-style')
            assert app.sprites.style != style
            await pilot.click('#command-help')
            assert isinstance(app.screen, HelpScreen)

    asyncio.run(run())


def test_menu_opens_options_help_and_quits(tmp_path: Path) -> None:
    async def run() -> int | None:
        app = workspace(tmp_path)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.click('#office-options')
            assert isinstance(app.screen, MenuScreen) and app.screen.choices == ('Options', 'Office UI', 'Help', 'Quit')
            app.action_menu()  # a second click never stacks a second menu
            assert len(app.screen_stack) == 2
            await pilot.press('enter')
            assert isinstance(app.screen, OptionsScreen)
            await pilot.press('escape')
            assert isinstance(app.screen, MenuScreen)
            await pilot.press('down', 'down', 'enter')
            assert isinstance(app.screen, HelpScreen)
            assert 'Open or close the workspace menu' in app.screen.query_one('#help-descriptions').render().plain
            await pilot.press('question_mark')
            assert isinstance(app.screen, MenuScreen)
            await pilot.press('q')  # workspace keys wait while a menu is open
            assert app.is_running and isinstance(app.screen, MenuScreen)
            await pilot.press('down', 'enter')  # Help → Quit
            await pilot.pause()
        return app.return_code

    assert asyncio.run(run()) == 0


def test_options_change_this_run_only(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path, fps=10)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press('m', 'enter')
            await pilot.press('right')  # General · Theme
            assert app.settings.theme == 'game-boy' and app.theme == 'textual-light'
            await pilot.press('right')
            assert app.settings.theme == 'green-screen' and app.office().terminal_colors and app.theme == 'ansi-dark'
            await pilot.press('tab', 'right')  # Display · Sprite style
            assert app.sprites.style == 'ascii'
            await pilot.press('down', 'right')  # Frame rate
            assert app.fps == 15
            await pilot.press('down', 'right')  # Render diagnostics
            assert isinstance(app.screen, PerformanceScreen)
            before = app.reader.settings.check_seconds
            await pilot.press('escape', 'tab', 'right')  # Workspace · Board check
            assert app.reader.settings.check_seconds != before
            await pilot.press('escape', 'escape')
            assert not isinstance(app.screen, (OptionsScreen, MenuScreen))
        assert not (tmp_path / '.tomville' / 'ville.toml').exists()

    asyncio.run(run())


def test_the_office_stops_animating_under_a_menu(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path)
        async with app.run_test(size=(140, 40)) as pilot:
            assert app._frame_timer is not None
            app.action_menu()
            await pilot.pause()
            assert app._frame_timer is None
            await pilot.press('escape')
            await pilot.pause()
            assert app._frame_timer is not None

    asyncio.run(run())


# --- modes and the panels ------------------------------------------------------------------------

def test_modes_show_the_panels_they_need(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path, demo=True)
        async with app.run_test(size=(140, 40)) as pilot:
            shown = lambda: [type(w).__name__ for w in (app.office(), app.query_one(AttentionPanel), app.query_one(TeamPanel),
                                                        app.query_one(BoardPanel), app.query_one(EventsPanel)) if w.display]
            assert shown() == ['WorkspaceOfficeView', 'AttentionPanel', 'TeamPanel', 'BoardPanel', 'EventsPanel']
            await pilot.press('2')
            assert shown() == ['WorkspaceOfficeView', 'AttentionPanel', 'TeamPanel']
            await pilot.press('3')
            assert shown() == ['BoardPanel'] and 'FULL BOARD' in app.query_one(BoardPanel).border_title
            assert 'Board' in app.query_one('#office-title').render().plain
            await pilot.press('1')
            assert len(shown()) == 5
            await pilot.press('tab')
            assert isinstance(app.focused, AttentionPanel)
            await pilot.press('tab', 'tab')
            assert isinstance(app.focused, BoardPanel)
            await pilot.pause()
            assert 'Board' in app.query_one('#command-context').render().plain

    asyncio.run(run())


def test_task_summary_previews_each_column_and_opens_the_board(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path)
        async with app.run_test(size=(140, 40)) as pilot:
            app.reader.cards = {
                'T1': Card('T1', 'todo work', Column.TODO),
                'T2': Card('T2', 'login form', Column.DOING, 'codex1'),
                'T3': Card('T3', 'review tests', Column.REVIEW, 'claude'),
                'T4': Card('T4', 'doing work', Column.DOING),
            }
            app.reader.agents = {'p1': Agent('codex1', 'codex', Status.BLOCKED, 'p1')}
            app._show_state()
            board = app.query_one(BoardPanel)
            summary = board_text(app)
            assert 'Total 4 · Active 3 · Blocked 1' in summary
            assert 'TODO 1' in summary and 'DOING 2' in summary and 'REVIEW 1' in summary and 'DONE 0' in summary
            assert 'T1  todo work' in summary and 'T2  login form' in summary and 'codex1 · BLOCKED' in summary
            assert '+1 more' in summary and 'doing work' not in summary
            assert [card.id for card in board.summary_tasks] == ['T1', 'T2', 'T3']
            board.focus()
            app._sync_focus_to(board)
            await pilot.press('down')
            assert board.selected_task_id == 'T2'
            await pilot.press('enter')
            assert isinstance(app.screen, FocusScreen) and app.screen.item.task_id == 'T2'
            await pilot.press('escape')
            board.focus()
            await pilot.press('escape')
            assert board.selected_task_id is None
            await pilot.press('b')
            assert app.workspace_mode == 'board'
            assert all(title in board_text(app) for title in ('todo work', 'login form', 'review tests', 'doing work'))
            app.open_board_column(Column.TODO)
            assert app.board_column is Column.TODO
            assert 'todo work' in board_text(app) and 'doing work' not in board_text(app)

    asyncio.run(run())


def test_task_filter(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path)
        async with app.run_test(size=(140, 40)) as pilot:
            app.reader.cards = {'T1': Card('T1', 'Review login flow', Column.TODO),
                                'T2': Card('T2', 'Write release notes', Column.DOING)}
            app._show_state()
            board = app.query_one(BoardPanel)
            board.focus()
            await pilot.press('slash')
            assert isinstance(app.screen, TaskFilterScreen)
            await pilot.press(*'release', 'enter')
            await pilot.pause()
            assert app.task_filter == 'release'
            assert [card.id for card in board.summary_tasks] == ['T2']
            assert 'MATCHES 1 · release' in board_text(app) and 'T1 ' not in board_text(app)
            assert 'release' in board.border_title

    asyncio.run(run())


@pytest.mark.parametrize('size', [(80, 24), (100, 30), (140, 40), (237, 64)])
def test_task_summary_stays_short_at_every_size(tmp_path: Path, size: tuple[int, int]) -> None:
    async def run() -> None:
        app = workspace(tmp_path)
        async with app.run_test(size=size):
            app.reader.cards = {f'{c.value}-{n}': Card(f'{c.value}-{n}', f'{c.value} task {n}', c)
                                for c in Column for n in range(4)}
            app._show_state()
            text = board_text(app)
            assert 'Total 16 · Active 8 · Blocked 0' in text and text.count('+3 more') == 4
            assert all(f'{c.value}-0' in text and f'{c.value}-1' not in text for c in Column)

    asyncio.run(run())


def test_team_and_attention_panels(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path, demo=True)
        async with app.run_test(size=(80, 24)) as pilot:
            team = app.query_one(TeamPanel).query_one('#panel-content').render().plain
            assert '2 working · 1 blocked' in team and 'codex1 BLOCKED' in team
            assert 'Total 8' in board_text(app) and '+3 more' in board_text(app)  # the busier workspace demo
            panel = app.query_one(AttentionPanel)
            app.sidebar_panel_heights['attention'] = 3
            panel.focus()
            app._sync_focus_to(panel)
            panel.set_items([AttentionItem(f'a{n}', 'coder', None, f'action {n}', datetime.now(timezone.utc), 'p1', None,
                                           Severity.URGENT) for n in range(6)])
            await pilot.press('down', 'down', 'down', 'down')
            await pilot.pause()
            assert panel.selected == 4
            start, _end = panel.rows[panel.selected]
            assert int(panel.scroll_y) <= start < int(panel.scroll_y) + panel.content_region.height

    asyncio.run(run())


def test_enter_on_attention_goes_to_the_pane_and_on_a_link_opens_it(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    focused: list[str | None] = []
    monkeypatch.setattr(WorkspaceApp, 'focus_pane', lambda self, target: focused.append(target) or True)

    async def run() -> None:
        app = workspace(tmp_path)
        async with app.run_test(size=(140, 40)) as pilot:
            panel = app.query_one(AttentionPanel)
            now = datetime.now(timezone.utc)
            panel.set_items([AttentionItem('a', 'coder', None, 'blocked', now, 'p1', None, Severity.URGENT)])
            panel.focus()
            app._sync_focus_to(panel)
            await pilot.press('enter')
            assert focused == ['p1'] and not isinstance(app.screen, FocusScreen)
            panel.set_items([AttentionItem('b', None, '#7', 'review #7', now, None, 'https://x/7', Severity.ACTION
                                           if hasattr(Severity, 'ACTION') else Severity.INFO)])
            await pilot.press('enter')
            assert isinstance(app.screen, FocusScreen) and 'O open link' in app.screen.query_one('#focus-hint').render().plain

    asyncio.run(run())


# --- the office ----------------------------------------------------------------------------------

def test_office_board_cards_and_overflow_can_be_clicked(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path)
        async with app.run_test(size=(140, 40)) as pilot:
            cards = [Card(f'T{n}', f'task {n}', Column.TODO) for n in range(1, 5)]
            app.reader.cards = {card.id: card for card in cards}
            app.world.load([], cards)
            await pilot.pause()
            office = app.office()
            layout = office.board()
            # The Planning room's board (#211): column titles, two cards and the overflow row.
            assert [cell.kind for cell in layout.cells] == ['card', 'card', 'overflow']
            assert layout.cells[-1].title == '+2 more' and layout.cells[-1].overflow_count == 2
            drawn = office.render().plain.splitlines()
            first = layout.cells[0].rect
            assert drawn[first.y][first.x:first.x + 2] == 'T1'
            await pilot.click(WorkspaceOfficeView, offset=(first.x + 1, first.y + 1))  # +1: the border
            assert isinstance(app.screen, FocusScreen) and app.screen.item.task_id == 'T1'
            await pilot.press('escape')
            more = layout.cells[-1].rect
            await pilot.click(WorkspaceOfficeView, offset=(more.x + 1, more.y + 1))
            assert app.workspace_mode == 'board' and app.board_column is Column.TODO

    asyncio.run(run())


def test_pets_keep_status_colours_and_names_take_agent_colours(tmp_path: Path) -> None:
    async def run() -> None:
        app = workspace(tmp_path, pets={'coder': {'color': '#123abc'}})
        async with app.run_test(size=(140, 40)) as pilot:
            agent = Agent('coder', 'codex', Status.BLOCKED, 'p1')
            app.reader.agents = {'p1': agent}
            app.world.load([agent], [])
            await pilot.pause()
            office = app.office()
            spans = [item for row in office._overlays().values() for item in row]
            frames = office.sprites.frames('coder', 'codex')
            assert any(text in frames and 'red' in style for _x, text, style in spans)  # blocked shows red
            app.world.apply(AgentStatusChanged('coder', Status.BLOCKED, Status.IDLE))
            spans = [item for row in office._overlays().values() for item in row]
            assert any(text == 'coder' and '#123ABC' in style for _x, text, style in spans)
            record = TimelineEvent(id='e1', time=datetime.now(timezone.utc), type=TimelineType.STATUS_CHANGED,
                                   agent='coder', task_id=None, message='coder became idle', source='herdr',
                                   severity=Severity.INFO)
            line = timeline_line(record, office.agent_colors())
            assert any('#123ABC' in str(span.style) for span in line.spans)

    asyncio.run(run())


def test_a_newer_status_clears_a_stale_blocked_pet(tmp_path: Path) -> None:
    async def run() -> Status:
        app = workspace(tmp_path, source='tasks-md')
        async with app.run_test(size=(140, 40)) as pilot:
            coder = lambda status, seq: Agent('coder', 'codex', status, 'p1', state_change_seq=seq)
            for event in app.reader.update_agents([coder(Status.WORKING, 12)]):
                app.handle_event(event)
            assert app.reader.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 11}) is None
            app.handle_event(app.reader.status_event({'pane_id': 'p1', 'agent_status': 'blocked', 'state_change_seq': 13}))
            for event in app.reader.update_agents([coder(Status.WORKING, 14)]):
                app.handle_event(event)
            await pilot.pause()
            assert 'BLOCKED' not in app.query_one(TeamPanel).query_one('#panel-content').render().plain
            return app.world.pets['coder'].status

    assert asyncio.run(run()) is Status.WORKING


def test_labels_and_board_helpers() -> None:
    assert (short_label('claude'), short_label('codex1'), short_label('code-review')) == ('CLAUDE', 'C1', 'CODE')
    assert [overflow_label(12, width) for width in (8, 3, 2)] == ['+12 more', '+12', '12']


def test_work_categories_show_when_turned_on(tmp_path: Path) -> None:
    async def run() -> None:
        settings = OfficeSettings(work_categories=True, agents={'coder': AgentSpec('coder', 'codex', work_category='development')})
        app = WorkspaceApp(project=tmp_path, settings=settings, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            app.reader.agents = {'p1': Agent('coder', 'codex', Status.WORKING, 'p1')}
            app.reader.cards = {'T1': Card('T1', 'ship it', Column.DOING, 'coder')}
            app._show_state()
            await pilot.pause()
            assert 'development' in app.query_one(TeamPanel).query_one('#panel-content').render().plain
            assert 'development' in board_text(app)

    asyncio.run(run())
