"""The Office UI chooser (#210): u, the arrows, Enter switches live, the choice is saved.

No herdr, no network: demo data and hand-made items only. Settings go to a file in tmp_path.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from textual.widgets._footer import FooterKey

from tomville.core.models import AttentionItem, Severity
from tomville.core.settings import OfficeSettings, load_settings
from tomville.tui.app import TomvilleApp
from tomville.tui.chooser import UiChooser, UiSwitch
from tomville.tui.switch import app_class, run_office, save_ui, switched_app
from tomville.tui.workspace import WorkspaceApp
from tomville.tui.workspace.panels import AttentionPanel as WorkspaceAttention
from tomville.tui.workspace.screens import HelpScreen, MenuScreen

PORTRAIT, LANDSCAPE = (50, 70), (140, 40)


def office(kind: type[TomvilleApp], tmp_path: Path) -> TomvilleApp:
    return kind(project=tmp_path, settings=OfficeSettings(demo=True, ui='workspace' if kind is WorkspaceApp else 'classic'),
                live=False)


def attention_item() -> AttentionItem:
    return AttentionItem('a1', 'codex1', None, 'codex1 is blocked', datetime(2026, 12, 5, tzinfo=timezone.utc),
                         'p1', None, Severity.URGENT)


@pytest.mark.parametrize('size', [LANDSCAPE, PORTRAIT])
@pytest.mark.parametrize('kind', [TomvilleApp, WorkspaceApp])
def test_u_opens_the_chooser_arrows_move_and_esc_changes_nothing(tmp_path: Path, kind: type[TomvilleApp],
                                                                   size: tuple[int, int]) -> None:
    async def run() -> None:
        app = office(kind, tmp_path)
        async with app.run_test(size=size) as pilot:
            await pilot.press('u')
            chooser = app.screen
            assert isinstance(chooser, UiChooser)
            current = 'Workspace ✓' if kind is WorkspaceApp else 'Classic ✓'
            text = chooser.choices_text().plain
            assert text.startswith('Office UI:  ◀ ') and text.endswith(' ▶') and current in text
            start = chooser.choice
            await pilot.press('right')
            assert chooser.choice != start
            await pilot.press('left')
            assert chooser.choice == start
            await pilot.press('down')
            assert chooser.choice != start
            await pilot.press('up', 'right', 'escape')
            assert not isinstance(app.screen, UiChooser) and app.is_running
            await pilot.press('u', 'enter')  # Enter on the current UI only closes
            assert not isinstance(app.screen, UiChooser) and app.is_running
        assert app.return_value is None

    asyncio.run(run())


@pytest.mark.parametrize('size', [LANDSCAPE, PORTRAIT])
def test_enter_switches_live_with_the_same_agents_board_and_attention(tmp_path: Path, size: tuple[int, int]) -> None:
    async def first() -> TomvilleApp:
        app = office(TomvilleApp, tmp_path)
        async with app.run_test(size=size) as pilot:
            app.attention_rules.items['a1'] = attention_item()
            await pilot.press('u', 'right', 'enter')
            await pilot.pause()
        assert app.return_value == UiSwitch('workspace')
        return app

    classic = asyncio.run(first())
    workspace = switched_app(classic, 'workspace', 'Workspace, saved for the next start')
    assert isinstance(workspace, WorkspaceApp) and workspace.settings.ui == 'workspace'
    assert classic.settings.ui == 'classic'  # the old settings are left alone
    assert workspace.reader is classic.reader and workspace.world is classic.world
    pets = dict(classic.world.pets)

    async def second() -> None:
        async with workspace.run_test(size=size) as pilot:
            await pilot.pause()
            # the classic demo carried over, not the workspace's own bigger demo
            assert set(workspace.world.cards) == set(classic.reader.cards)
            assert set(workspace.world.pets) == set(pets)
            assert workspace.attention_rules is classic.attention_rules
            assert [item.id for item in workspace.query_one(WorkspaceAttention).items] == ['a1']
            assert any('saved' in n.message for n in workspace._notifications)
            await pilot.press('u', 'left', 'enter')
            await pilot.pause()
        assert workspace.return_value == UiSwitch('classic')

    asyncio.run(second())
    back = switched_app(workspace, 'classic')
    assert type(back) is TomvilleApp and back.world is classic.world


def test_the_choice_is_saved_and_used_at_the_next_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / 'settings.toml'
    runs: list[str] = []
    answers = {TomvilleApp: UiSwitch('workspace'), WorkspaceApp: None}

    def fake_run(self: TomvilleApp) -> UiSwitch | None:
        runs.append(type(self).__name__)
        return answers[type(self)]

    monkeypatch.setattr(TomvilleApp, 'run', fake_run)
    run_office(tmp_path, load_settings(tmp_path, config=config, demo=True), live=False, config=config)
    assert runs == ['TomvilleApp', 'WorkspaceApp']
    assert 'workspace' in config.read_text()
    settings = load_settings(tmp_path, config=config)
    assert settings.ui == 'workspace' and app_class(settings.ui) is WorkspaceApp


def test_saving_reports_what_it_could_not_do(tmp_path: Path) -> None:
    config = tmp_path / 'settings.toml'
    assert save_ui('workspace', tmp_path, config) == 'Workspace, saved for the next start'
    (tmp_path / '.tomville').mkdir()
    (tmp_path / '.tomville/ville.toml').write_text('ui = "classic"\n')
    assert "ville.toml opens 'classic'" in save_ui('workspace', tmp_path, config)
    broken = tmp_path / 'broken.toml'
    broken.write_text('fps = 7\n')  # not a valid fps: the file is refused, the switch still happens
    assert 'could not save' in save_ui('classic', tmp_path, broken)


def test_a_bad_saved_ui_opens_classic_with_a_notice(tmp_path: Path) -> None:
    config = tmp_path / 'settings.toml'
    config.write_text('ui = "fancy"\n')
    settings = load_settings(tmp_path, config=config, demo=True)
    assert app_class(settings.ui) is TomvilleApp

    async def run() -> None:
        app = TomvilleApp(project=tmp_path, settings=settings, live=False)
        async with app.run_test(size=LANDSCAPE) as pilot:
            await pilot.pause()
            assert any("'fancy'" in n.message for n in app._notifications)

    asyncio.run(run())


def test_the_footer_and_help_show_u(tmp_path: Path) -> None:
    async def classic() -> None:
        app = office(TomvilleApp, tmp_path)
        async with app.run_test(size=PORTRAIT) as pilot:
            await pilot.pause()
            u = next(key for key in app.query(FooterKey) if (key.key, key.description) == ('u', 'UI'))
            assert u.region.right <= PORTRAIT[0]  # seen even in a narrow footer
            await pilot.press('question_mark')
            assert any('u office UI' in n.message for n in app._notifications)

    async def workspace() -> None:
        app = office(WorkspaceApp, tmp_path)
        async with app.run_test(size=LANDSCAPE) as pilot:
            assert str(app.query_one('#command-ui').label) == 'u UI'
            await pilot.press('question_mark')
            assert isinstance(app.screen, HelpScreen)
            assert 'Switch the office UI' in app.screen.query_one('#help-descriptions').render().plain
            await pilot.press('escape')
            await pilot.click('#command-ui')
            assert isinstance(app.screen, UiChooser)

    asyncio.run(classic())
    asyncio.run(workspace())


def test_the_workspace_menu_opens_the_chooser(tmp_path: Path) -> None:
    async def run() -> None:
        app = office(WorkspaceApp, tmp_path)
        async with app.run_test(size=LANDSCAPE) as pilot:
            await pilot.press('m', 'down', 'enter')
            assert isinstance(app.screen, UiChooser)
            await pilot.press('escape')
            assert isinstance(app.screen, MenuScreen)  # back to the menu
            await pilot.press('enter', 'left', 'enter')
            await pilot.pause()
        assert app.return_value == UiSwitch('classic')

    asyncio.run(run())
