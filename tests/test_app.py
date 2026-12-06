import asyncio
from collections.abc import Callable
from datetime import datetime, timezone

import pytest
from textual.pilot import Pilot
from textual.widgets import Button

from tomville import __version__
from tomville.cli import main
from tomville.tui.app import HelpScreen, MenuScreen, OptionsScreen, PerformanceScreen, TomvilleApp
from tomville.tui.office import OfficeView


def test_large_office_throttles_rendering_without_changing_selected_fps(tmp_path):
    app = TomvilleApp(project=tmp_path, live=False, fps=60)

    assert app._effective_fps(140, 40) == 30
    assert app._effective_fps(200, 50) == 20
    assert app._effective_fps(400, 50) == 20
    assert app.fps == 60


def test_performance_mode_prioritizes_input_over_selected_fps(tmp_path):
    app = TomvilleApp(project=tmp_path, live=False, fps=60)

    app.settings.performance_mode = "performance"
    assert app._effective_fps(140, 40) == 15
    assert app._effective_fps(400, 50) == 15


def test_moving_office_never_exceeds_the_effective_fps(tmp_path):
    from tomville.core.models import Agent, Status
    from tomville.tui.app import TomvilleApp

    app = TomvilleApp(project=tmp_path, live=False, fps=5)
    app.world.load([Agent("coder", "codex", Status.WORKING, "p1")], [])
    app.world.pets["coder"].path = [(1, 1)]

    class Office:
        world = app.world

    assert app._office_frame_rate(Office(), 5) == 5


def test_version(capsys):
    with pytest.raises(SystemExit) as exit:
        main(["--version"])
    assert exit.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_office_opens_and_q_quits(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            office = app.query_one(OfficeView)
            await pilot.pause()
            assert "BOSS" in office.office.text()
            assert not app.query_one("#main").has_class("portrait")
            await pilot.press("q")
        return app

    app = asyncio.run(run())
    assert app.return_code == 0


def test_menu_opens_options_and_applies_runtime_values(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("m")
            assert isinstance(app.screen, MenuScreen)
            assert "TOMVILLE" in app.screen.query_one("#menu-title").render().plain
            await pilot.press("enter")
            assert isinstance(app.screen, OptionsScreen)
            await pilot.press("tab", "down", "right")
            assert app.fps == 60
            await pilot.press("escape")
            assert isinstance(app.screen, MenuScreen)
            await pilot.press("escape")
            assert not isinstance(app.screen, MenuScreen)

    asyncio.run(run())


def test_office_header_menu_button_opens_workspace_menu(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            button = app.query_one("#office-options", Button)
            assert button.label.plain == "Menu"
            await pilot.click("#office-options")
            assert isinstance(app.screen, MenuScreen)
            assert app.screen.choices == ("Options", "Help", "Quit")
            await pilot.press("enter")
            assert isinstance(app.screen, OptionsScreen)
            await pilot.press("escape")
            assert isinstance(app.screen, MenuScreen)

    asyncio.run(run())


def test_command_bar_buttons_are_clickable(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False, fps=10)
        async with app.run_test(size=(140, 40)) as pilot:
            sidebar = app.query_one("#sidebar")
            shown = sidebar.display
            await pilot.click("#command-sidebar")
            assert sidebar.display != shown
            await pilot.click("#command-fps")
            assert app.fps == 15
            await pilot.click("#command-diagnostics")
            assert isinstance(app.screen, PerformanceScreen)
            metrics = app.screen.query_one("#performance-metrics").render().plain
            assert "Frame rate" in metrics
            await pilot.press("escape")
            await pilot.click("#command-style")
            assert app.sprites.style == "ascii"
            await pilot.click("#command-menu")
            assert isinstance(app.screen, MenuScreen)
            await pilot.press("escape")
            await pilot.click("#command-help")
            assert isinstance(app.screen, HelpScreen)

    asyncio.run(run())


def test_options_can_switch_performance_mode_and_open_diagnostics(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False, fps=60)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("m", "enter", "tab", "down", "down", "right")
            assert app.settings.performance_mode == "performance"
            assert app._effective_fps(140, 40) == 15
            await pilot.press("down", "right")
            assert isinstance(app.screen, PerformanceScreen)
            await pilot.press("escape", "escape")
            assert isinstance(app.screen, MenuScreen)

    asyncio.run(run())


def test_changing_fps_replaces_the_active_timer(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False, fps=10)
        async with app.run_test(size=(140, 40)):
            previous = app._frame_timer
            app.action_cycle_fps()
            assert previous is not None
            assert app._frame_timer is not None
            assert app._frame_timer is not previous

    asyncio.run(run())


def test_modal_menu_stops_the_background_office_timer(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            assert app._frame_timer is not None
            app.action_menu()
            await pilot.pause()
            assert app._frame_timer is None
            await pilot.press("escape")
            await pilot.pause()
            assert app._frame_timer is not None

    asyncio.run(run())


def test_task_summary_shows_compact_column_previews_and_opens_full_board(tmp_path):
    from tomville.core.models import Agent, Card, Column, Status
    from tomville.tui.app import BoardPanel, FocusScreen

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            app.reader.cards = {
                "T1": Card("T1", "todo work", Column.TODO),
                "T2": Card("T2", "login form", Column.DOING, "codex1"),
                "T3": Card("T3", "review tests", Column.REVIEW, "claude"),
                "T4": Card("T4", "doing work", Column.DOING),
            }
            app.reader.agents = {"w1:p1": Agent("codex1", "codex", Status.BLOCKED, "w1:p1")}
            app._show_state()
            board = app.query_one(BoardPanel)
            summary = board.query_one("Static").render().plain
            assert "Total 4 · Active 3 · Blocked 1" in summary
            assert "TODO 1" in summary and "DOING 2" in summary
            assert "REVIEW 1" in summary and "DONE 0" in summary
            assert "TODO · 1" in summary and "T1  todo work" in summary
            assert "DOING · 2" in summary and "T2  login form" in summary
            assert "codex1 · BLOCKED" in summary
            assert "REVIEW · 1" in summary and "T3  review tests" in summary
            assert "+1 more" in summary and "doing work" not in summary
            assert [card.id for card in board.summary_tasks] == ["T1", "T2", "T3"]

            board.focus()
            await pilot.press("down")
            assert board.selected_task_id == "T2"
            await pilot.press("enter")
            assert isinstance(app.screen, FocusScreen)
            await pilot.press("escape")
            await pilot.pause()
            board.focus()
            await pilot.press("escape")
            assert board.selected_task_id is None
            await pilot.press("b")
            assert app.workspace_mode == "board"
            board_text = board.query_one("Static").render().plain
            assert "FULL BOARD" in board.border_title
            assert "todo work" in board_text and "login form" in board_text and "review tests" in board_text
            app.open_board_column(Column.TODO)
            board_text = board.query_one("Static").render().plain
            assert app._board_column_filter is Column.TODO
            assert "TODO" in board_text and "todo work" in board_text
            assert "doing work" not in board_text

    asyncio.run(run())


def test_task_summary_filter_shows_matching_nonpriority_tasks(tmp_path):
    from tomville.core.models import Card, Column
    from tomville.tui.app import BoardPanel, TaskFilterScreen

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            app.reader.cards = {
                "T1": Card("T1", "Review login flow", Column.TODO),
                "T2": Card("T2", "Write release notes", Column.DOING),
            }
            app._show_state()
            board = app.query_one(BoardPanel)
            board.focus()
            await pilot.press("slash")
            assert isinstance(app.screen, TaskFilterScreen)
            await pilot.press("r", "e", "l", "e", "a", "s", "e", "enter")
            await pilot.pause()
            assert app._task_filter == "release"
            assert [card.id for card in board.summary_tasks] == ["T2"]
            rendered = board.query_one("Static").render().plain
            assert "MATCHES 1 · release" in rendered
            assert "DOING 1" in rendered
            assert "T2" in rendered and "T1" not in rendered

    asyncio.run(run())


@pytest.mark.parametrize("size", [(80, 24), (100, 30), (140, 40), (237, 64)])
def test_overview_task_summary_is_bounded_at_supported_sizes(tmp_path, size):
    from tomville.core.models import Card, Column
    from tomville.tui.app import BoardPanel

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=size):
            app.reader.cards = {
                f"{column.value}-{number}": Card(
                    f"{column.value}-{number}", f"{column.value} task {number}", column,
                )
                for column in Column
                for number in range(4)
            }
            app._show_state()
            board = app.query_one(BoardPanel)
            rendered = board.query_one("Static").render().plain
            assert [card.id for card in board.summary_tasks] == ["todo-0", "doing-0", "review-0", "done-0"]
            assert "Total 16 · Active 8 · Blocked 0" in rendered
            assert "TODO 4" in rendered and "DOING 4" in rendered
            assert "REVIEW 4" in rendered and "DONE 4" in rendered
            for first_card in ("todo-0", "doing-0", "review-0", "done-0"):
                assert first_card in rendered
            for second_card in ("todo-1", "doing-1", "review-1", "done-1"):
                assert second_card not in rendered
            assert rendered.count("+3 more") == 4

    asyncio.run(run())


def test_overview_shows_team_and_task_summaries_with_demo_content(tmp_path):
    from tomville.core.settings import OfficeSettings
    from tomville.tui.app import BoardPanel, TeamPanel

    async def run():
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(demo=True), live=False)
        async with app.run_test(size=(140, 40)):
            team = app.query_one(TeamPanel)
            board = app.query_one(BoardPanel)
            team_text = team.query_one("#panel-content").render().plain
            board_text = board.query_one("Static").render().plain
            assert team.display and board.display
            assert team.border_title == "TEAM SUMMARY"
            assert board.border_title == "TASK SUMMARY"
            assert "2 working · 1 blocked" in team_text
            assert "codex1 BLOCKED" in team_text
            assert "TODO" in board_text

    asyncio.run(run())


def test_overlay_hides_and_disables_all_sidebar_resize_handles(tmp_path):
    from tomville.tui.app import SidebarResizeHandle, SidebarWidthHandle

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(50, 24)) as pilot:
            await pilot.press("t")
            await pilot.pause()
            assert app.query_one("#main").has_class("sidebar-overlay")
            assert not app.query_one(SidebarWidthHandle).display
            assert not any(handle.display for handle in app.query(SidebarResizeHandle))
            original = app._sidebar_width_override
            app._resize_sidebar_width(4)
            assert app._sidebar_width_override == original

            app._apply_layout(140, 40)
            assert not app.query_one("#main").has_class("sidebar-overlay")
            assert app.query_one(SidebarWidthHandle).display

    asyncio.run(run())


def test_attention_down_keeps_the_selected_item_in_view(tmp_path):
    from tomville.core.models import AttentionItem, Severity
    from tomville.tui.app import AttentionPanel

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(80, 24)) as pilot:
            panel = app.query_one(AttentionPanel)
            app._sidebar_panel_heights["attention"] = 3
            panel.focus()
            app._sync_focus_to(panel)
            await pilot.pause()
            panel.set_items([
                AttentionItem(
                    id=f"attention-{number}", agent="coder", task_id=None,
                    reason=f"action {number}", created_at=datetime.now(timezone.utc),
                    pane_id="p1", url=None, severity=Severity.URGENT,
                )
                for number in range(6)
            ])
            await pilot.press("down", "down", "down", "down")
            await pilot.pause()
            assert panel.selected == 4
            row_start, row_end = panel._attention_rows[panel.selected]
            viewport_end = int(panel.scroll_y) + panel.content_region.height
            assert int(panel.scroll_y) <= row_start < viewport_end
            if row_end - row_start + 1 <= panel.content_region.height:
                assert row_end < viewport_end

    asyncio.run(run())


def test_live_status_survives_a_later_unversioned_snapshot(tmp_path):
    from tomville.core.models import Agent, AgentStatusChanged, Status

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)):
            working = Agent("coder", "codex", Status.WORKING, "p1")
            app.reader.agents = {working.pane_id: working}
            app.load_snapshot([working], [])
            app.handle_event(AgentStatusChanged("coder", Status.WORKING, Status.BLOCKED))

            stale = Agent("coder", "codex", Status.WORKING, "p1")
            app.reader.agents = {stale.pane_id: stale}
            app.load_snapshot([stale], [])
            assert app._agents_by_name()["coder"].status is Status.BLOCKED
            assert app.world.pets["coder"].status is Status.BLOCKED

            app.handle_event(AgentStatusChanged("coder", Status.BLOCKED, Status.WORKING))
            assert app._agents_by_name()["coder"].status is Status.WORKING

    asyncio.run(run())


def test_menu_button_does_not_stack_modal_screens(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.click("#office-options")
            first_menu = app.screen
            app.action_menu()  # the equivalent of a duplicate click or key event
            assert app.screen is first_menu
            await pilot.press("escape")
            assert not isinstance(app.screen, MenuScreen)

    asyncio.run(run())


def test_options_blocks_style_renders_without_freezing(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.click("#office-options")
            await pilot.press("enter")
            await pilot.press("tab", "right", "right")
            assert app.settings.style == "blocks"
            assert app.sprites.style == "blocks"
            await pilot.press("escape", "escape")
            assert not isinstance(app.screen, OptionsScreen)

    asyncio.run(run())


def test_options_green_screen_theme_uses_safe_dark_preview(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.click("#office-options")
            await pilot.press("enter")
            await pilot.press("right", "right")
            assert app.settings.theme == "green-screen"
            assert app.theme == "textual-dark"

    asyncio.run(run())


def test_menu_opens_help_and_help_can_close(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("m", "down", "enter")
            assert isinstance(app.screen, HelpScreen)
            help_text = app.screen.query_one("#help-descriptions").render().plain
            assert "Open or close the workspace menu" in help_text
            assert "Quit Tomville" in help_text
            await pilot.press("question_mark")
            assert isinstance(app.screen, MenuScreen)

    asyncio.run(run())


def test_menu_quit_exits_the_workspace(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.press("m", "down", "down", "enter")
            await pilot.pause()
        return app.return_code

    assert asyncio.run(run()) == 0


def test_portrait_layout(tmp_path):
    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(80, 50)) as pilot:
            await pilot.pause()
            return app.query_one("#main").has_class("portrait")

    assert asyncio.run(run())


async def wait_until(pilot: Pilot, check: Callable[[], bool], timeout: float = 5.0) -> None:
    """Pause until `check()` is true: live panels redraw after a background poll, at their own pace (#170)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not check():
        assert loop.time() < deadline, 'timed out waiting for the panel to redraw'
        await pilot.pause(.02)


def test_live_panels_with_offline_sources(tmp_path, monkeypatch):
    from dataclasses import replace
    from tomville.core import events
    from tomville.core.models import Agent, Status
    from tomville.core.settings import ReaderSettings
    from tomville.tui.app import TeamPanel, BoardPanel, EventsPanel

    async def run():
        monkeypatch.setenv('HERDR_SOCKET_PATH', str(tmp_path / 'missing.sock'))
        agent = Agent('codex1', 'codex', Status.WORKING, 'w4:p1')
        current = [agent]
        async def snapshot():
            return current
        monkeypatch.setattr(events, 'agent_list', snapshot)
        path = tmp_path / 'TASKS.md'
        path.write_text('| id | title | status | agent |\n| T1 | [red]literal | doing | codex1 |\n')
        app = TomvilleApp(project=tmp_path, settings=ReaderSettings(source='tasks-md', poll_seconds=.02))
        async with app.run_test(size=(140, 40)) as pilot:
            def team() -> str:
                return str(app.query_one(TeamPanel).query_one('#panel-content').render())

            def board() -> str:
                return str(app.query_one(BoardPanel).query_one('Static').render())

            await wait_until(pilot, lambda: 'codex1' in team())
            app.action_board_mode()
            await wait_until(pilot, lambda: '[red]literal' in board())
            current[:] = [replace(agent, status=Status.BLOCKED)]
            await wait_until(pilot, lambda: 'blocked' in team())
            path.unlink()
            await wait_until(pilot, lambda: 'offline since' in board())
            assert 'T1' in board()  # the last known cards stay, under the offline line
            await pilot.press('g')
            assert app.reader.settings.check_seconds == 120
            assert app.query_one(EventsPanel).lines
    asyncio.run(run())


def test_f_cycles_frame_rate_and_events_reach_the_world(tmp_path):
    from tomville.core.models import Agent, AgentAppeared, Status

    async def run():
        app = TomvilleApp(project=tmp_path, fps=10, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await pilot.press("f")
            fps = app.fps
            app.handle_event(AgentAppeared(Agent("codex1", "codex", Status.WORKING, "w1:p1")))
            await pilot.pause(0.5)
            return fps, "codex1" in app.world.pets, any("codex1 appeared" in line.text for line in app.query_one("EventsPanel").lines)

    assert asyncio.run(run()) == (15, True, True)


def test_agent_colors_categories_status_and_activity_are_rendered_separately(tmp_path):
    from tomville.core.models import Agent, Card, Column, ReportedEvent, Status, TimelineType, WorkCategory
    from tomville.core.settings import AgentSpec, OfficeSettings
    from tomville.core.timeline import normalize
    from tomville.tui.app import BoardPanel, TeamPanel, timeline_line

    async def run():
        settings = OfficeSettings(
            agents={"coder": AgentSpec("coder", "codex", color="#123ABC", work_category=WorkCategory.DEVELOPMENT)},
        )
        app = TomvilleApp(project=tmp_path, settings=settings, live=False)
        async with app.run_test(size=(140, 40)):
            agent = Agent("coder", "codex", Status.BLOCKED, "w1:p1")
            card = Card("T42", "ship feature", Column.DOING, "coder", work_category=WorkCategory.TESTING)
            app.reader.agents = {agent.name: agent}
            app.reader.cards = {card.id: card}
            app.world.load([agent], [card])
            app._show_state()
            app.action_board_mode()
            team = app.query_one(TeamPanel).query_one('#panel-content').render()
            board = app.query_one(BoardPanel).query_one("Static").render()
            record = normalize(
                ReportedEvent("herdr", TimelineType.STATUS_CHANGED, "coder is blocked", agent="coder", work_category=WorkCategory.BLOCKED),
                app.reader.agents,
            )
            activity = timeline_line(record, app.world.agent_colors)
            office = app.query_one(OfficeView)
            app.world.resize(140, 40)
            appearance = next(item for item in app.world.appearances() if item.name == "coder")
            sprite_overlay = next(row for row in office._overlays()[appearance.y] if row[1] in office.sprites.frames("coder", "codex"))
            assert app.world.agent_colors["coder"] == "#123ABC"
            assert team.spans and team.spans[0].style
            assert "testing" in team.plain and "blocked" in team.plain
            assert "testing" in board.plain and "BLOCKED" in board.plain and "coder" in board.plain
            assert any("#123ABC" in str(span.style) for span in activity.spans)
            assert "blocked" in activity.plain
            assert "#123ABC" in sprite_overlay[2]

    asyncio.run(run())


def test_start_up_snapshot_places_pets_without_handover(tmp_path, monkeypatch):
    from tomville.core import events
    from tomville.core.models import Agent, Status
    from tomville.core.settings import ReaderSettings

    async def run():
        monkeypatch.setenv('HERDR_SOCKET_PATH', str(tmp_path / 'missing.sock'))
        team = [Agent('claude', 'claude', Status.WORKING, 'w1:p1'), Agent('codex1', 'codex', Status.WORKING, 'w4:p1'), Agent('claude2', 'claude', Status.WORKING, 'w5:p1')]

        async def snapshot():
            return team

        monkeypatch.setattr(events, 'agent_list', snapshot)
        (tmp_path / 'TASKS.md').write_text('| id | title | status | agent |\n| -- | -- | -- | -- |\n| T1 | a | todo | codex1 |\n| T2 | b | todo | claude2 |\n')
        app = TomvilleApp(project=tmp_path, settings=ReaderSettings(source='tasks-md', poll_seconds=.02))
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(.3)
            world = app.world
            seats = world.office.seats
            assert {n: world.pets[n].cell for n in team_names(team)} == {n: seats[n] for n in team_names(team)}
            assert not any(p.script or p.bubbles for p in world.pets.values())
            assert set(world.cards) == {'T1', 'T2'}

    def team_names(team):
        return [a.name for a in team]

    asyncio.run(run())


def _rows(app):
    from tomville.tui.office import OfficeView

    return app.query_one(OfficeView).render().plain.split("\n")


def test_demo_shows_three_animated_pets_and_s_switches_style_without_shifting_the_map(tmp_path):
    from rich.cells import cell_len

    from tomville.core.settings import OfficeSettings
    from tomville.core.sprites import load_frames

    async def run():
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(demo=True), live=False, fps=30)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.3)
            assert set(app.world.pets) == {"claude", "codex1", "codex2"}
            app._frame_timer.stop()  # same moment in both renders: blocked pets jump and blink
            emoji = _rows(app)
            await pilot.press("s")
            ascii_ = _rows(app)
            return app.sprites.style, emoji, ascii_

    style, emoji, ascii_ = asyncio.run(run())
    assert style == "ascii"
    text, plain = "".join(emoji), "".join(ascii_)
    assert any(f in text for f in load_frames("cat", "emoji")) and any(f in text for f in load_frames("dog", "emoji"))
    assert any(f in plain for f in load_frames("cat", "ascii")) and any(f in plain for f in load_frames("dog", "ascii"))
    assert len(emoji) == len(ascii_)
    for a, b in zip(emoji, ascii_):
        assert cell_len(a) == cell_len(b)
        for pet in ("cat", "dog", "sheep"):
            for f in load_frames(pet, "emoji"):
                a = a.replace(f, "  ")
            for f in load_frames(pet, "ascii"):
                b = b.replace(f, "  ")
        assert a == b


def test_working_pet_animates():
    from tomville.core.models import Agent, Status
    from tomville.core.world import World
    from tomville.core.sprites import Sprites
    from tomville.tui.office import OfficeView

    world = World()
    world.resize(128, 30)
    world.load([Agent("claude", "claude", Status.WORKING, "p1"), Agent("codex1", "codex", Status.IDLE, "p2")], [])
    view = OfficeView(world, Sprites())
    seen = set()
    for _ in range(12):
        world.tick(0.1)
        seen.add(tuple(view._overlays()[world.pets["claude"].cell[1]][0][1:2]))
    assert len(seen) == 2  # both frames of the cat


def test_cli_rejects_bad_pets(tmp_path, capsys):
    for args in (["--pet", "codex1"], ["--pet", "codex1=fox"]):
        with pytest.raises(SystemExit) as exit:
            main([*args, '-C', str(tmp_path)])
        assert exit.value.code == 2
    err = capsys.readouterr().err
    assert "AGENT=PET" in err and "unknown pet" in err


def test_short_screen_keeps_latest_events_visible_and_board_scrollable(tmp_path):
    from rich.text import Text
    from tomville.core.settings import OfficeSettings
    from tomville.tui.app import BoardPanel, EventsPanel

    async def run():
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(demo=True), live=False)
        async with app.run_test(size=(140, 24)) as pilot:
            board = app.query_one(BoardPanel)
            log = app.query_one(EventsPanel)
            board.update(Text('\n'.join(f'#{i} task' for i in range(30))))
            for i in range(20):
                log.write(f'event {i}')
            await pilot.pause()
            assert log.content_size.height >= 4
            assert log.region.bottom <= app.query_one('#sidebar').region.bottom
            visible = '\n'.join(log.render_line(y).text for y in range(log.content_size.height))
            assert 'event 19' in visible
            assert board.max_scroll_y > 0
            board.scroll_end(animate=False, immediate=True)
            await pilot.pause()
            assert board.scroll_y > 0

    asyncio.run(run())


@pytest.mark.parametrize('size', [(40, 16), (60, 20), (80, 24), (100, 30), (140, 40), (148, 44), (200, 60), (237, 64), (50, 70), (70, 90)])
def test_layout_size_matrix_and_sidebar_toggle(tmp_path, size):
    from tomville.core.settings import OfficeSettings
    from tomville.tui.app import EventsPanel

    async def run():
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(demo=True), live=False)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            office = app.query_one(OfficeView)
            sidebar = app.query_one('#sidebar')
            assert app.query_one('#main').has_class('portrait') == (size[1] * 2 > size[0])
            assert office.size.width >= 30 and office.size.height >= 10
            assert app.query_one('#command-bar').region.bottom == size[1]
            if sidebar.display:
                assert app.query_one(EventsPanel).content_size.height >= 2
                if size[1] * 2 > size[0]:
                    assert office.size.height + 2 >= (size[1] - 2) * 2 / 3
            shown = sidebar.display
            await pilot.press('t')
            assert sidebar.display != shown
            if sidebar.display:
                assert app.query_one(EventsPanel).content_size.height >= 2
                assert sidebar.region.x >= 0 and sidebar.region.right <= size[0]
            assert office.size.width >= 30 and office.size.height >= 10
            await pilot.press('t')
            assert sidebar.display == shown

    asyncio.run(run())


def test_layout_resize_and_forced_orientation(tmp_path):
    from tomville.core.settings import OfficeSettings
    from tomville.tui.office import OfficeView

    async def run():
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(), live=False)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            office = app.query_one(OfficeView)
            assert office.world.size == (office.size.width, office.size.height)
            assert not app.query_one('#main').has_class('portrait')
            await pilot.resize_terminal(50, 70)
            await pilot.pause()
            assert office.world.size == (office.size.width, office.size.height)
            assert app.query_one('#main').has_class('portrait')
            await pilot.resize_terminal(40, 16)
            await pilot.pause()
            assert office.world.size == (office.size.width, office.size.height)
            assert not app.query_one('#sidebar').display
            await pilot.resize_terminal(148, 44)
            await pilot.pause()
            # Mirrors closing a split pane: OfficeView regains its old width
            # and its world map is rebuilt for that restored size immediately.
            assert office.world.size == (office.size.width, office.size.height)
            assert app.query_one('#sidebar').display
            app.settings.layout = 'portrait'
            app._apply_layout(148, 44)
            assert app.query_one('#main').has_class('portrait')
            app.settings.layout = 'landscape'
            await pilot.resize_terminal(50, 70)
            assert not app.query_one('#main').has_class('portrait')

    asyncio.run(run())


def test_portrait_sidebar_is_an_overlay_without_resize_handles(tmp_path):
    from tomville.core.settings import OfficeSettings

    async def run():
        app = TomvilleApp(project=tmp_path, settings=OfficeSettings(demo=True), live=False)
        async with app.run_test(size=(80, 50)) as pilot:
            await pilot.pause()
            office = app.query_one(OfficeView)
            sidebar = app.query_one('#sidebar')
            width_handle = app.query_one('#sidebar-width-handle')
            assert sidebar.display
            assert app.query_one('#main').has_class('sidebar-overlay')
            original_office_size = office.size
            assert office.region.width == 80 and office.size.width >= 30 and office.size.height >= 10
            assert not width_handle.display
            assert not app.query_one('#resize-attention-team').display
            assert not app.query_one('#resize-team-board').display
            assert not app.query_one('#resize-board-timeline').display
            assert app.query_one('#command-bar').region.bottom == 50

            await pilot.press('t')
            assert not sidebar.display
            assert office.size == original_office_size
            await pilot.press('t')
            assert sidebar.display
            assert app.query_one('#main').has_class('sidebar-overlay')
            assert office.size == original_office_size

            await pilot.resize_terminal(140, 40)
            await pilot.pause()
            assert not app.query_one('#main').has_class('sidebar-overlay')
            assert office.size.width >= 30 and office.size.height >= 10
            assert width_handle.display

    asyncio.run(run())


def test_newer_snapshot_recovers_live_block_and_clears_related_attention(tmp_path):
    from tomville.core.models import (
        Agent, AgentStatusChanged, ReportedEvent, Severity, Status, TimelineType,
    )
    from tomville.core.timeline import TimelineStore
    from tomville.tui.app import AttentionPanel

    async def run():
        app = TomvilleApp(project=tmp_path, live=False)
        async with app.run_test(size=(140, 40)):
            snapshot = Agent("coder", "codex", Status.WORKING, "p1", state_change_seq=10)
            app.reader.agents = {snapshot.pane_id: snapshot}
            app.load_snapshot([snapshot], [])
            app.handle_event(AgentStatusChanged(
                "coder", Status.WORKING, Status.BLOCKED, state_change_seq=11,
            ))
            app.handle_event(ReportedEvent(
                "hook", TimelineType.BLOCKED, "coder needs a decision",
                Severity.ACTION, agent="coder", pane_id="p1", needs_user_action=True,
            ))
            assert len(app.query_one(AttentionPanel).items) == 1

            stale = Agent("coder", "codex", Status.WORKING, "p1", state_change_seq=10)
            app.reader.agents = {stale.pane_id: stale}
            app.load_snapshot([stale], [])
            assert app._agent_state["coder"].status is Status.BLOCKED
            assert app.query_one(AttentionPanel).items

            recovered = Agent("coder", "codex", Status.WORKING, "p1", state_change_seq=12)
            app.reader.agents = {recovered.pane_id: recovered}
            app.load_snapshot([recovered], [])
            assert app._agent_state["coder"].status is Status.WORKING
            assert app._agent_state["coder"].source_sequence == 12
            assert app.world.pets["coder"].status is Status.WORKING
            assert app.query_one(AttentionPanel).items == []
            assert any(record.type is TimelineType.RESUMED for record in TimelineStore(tmp_path).read())

    asyncio.run(run())
