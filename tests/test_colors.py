"""Agent colours from [pets.NAME] color (M20, #182). Map tests based on #117. No herdr, no network."""
from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest

from tomville.core.colors import DEFAULT_AGENT_COLORS, agent_color, agent_color_map, normalize_agent_color
from tomville.core.models import Agent, Card, Column, Status
from tomville.core.settings import OfficeSettings, settings_from_data, write_config_value
from tomville.core.shapes import LeadShape
from tomville.core.sprites import Sprites
from tomville.core.world import World
from tomville.tui.office import CARD_COLORS, STATUS_STYLE, OfficeView

BLUE = "#2997FF"


# --- settings ---------------------------------------------------------------------------------

def test_pet_colors_are_upper_case_and_the_stored_text_is_unchanged() -> None:
    settings = settings_from_data({'pets': {'codex1': {'sprite': 'dog', 'color': '#2997ff'}, 'claude': {'sprite': 'cat'}}})
    assert settings.pets['codex1']['color'] == '#2997ff'
    assert settings.pet_colors == {'codex1': BLUE}


@pytest.mark.parametrize('value', ['red', '#123', '123456', '#12345G', '', 7])
def test_a_bad_colour_names_its_key(value: object) -> None:
    with pytest.raises(ValueError, match=r'pets\.codex1\.color must be a #RRGGBB hex colour'):
        settings_from_data({'pets': {'codex1': {'color': value}}})


def test_two_agents_may_share_a_colour() -> None:
    # Tom, 2026-12-05 (#185): e.g. one colour per role.
    settings = OfficeSettings(pets={'a': {'color': '#abcdef'}, 'b': {'color': '#ABCDEF'}})
    assert settings.pet_colors == {'a': '#ABCDEF', 'b': '#ABCDEF'}


def test_tmv_config_refuses_a_bad_colour(tmp_path: Path) -> None:
    path = tmp_path / 'settings.toml'
    assert write_config_value(path, 'pets.codex1.color', '"#2997ff"') == '#2997ff'
    with pytest.raises(ValueError, match='pets.codex1.color must be'):
        write_config_value(path, 'pets.codex1.color', 'blue')
    assert 'color = "#2997ff"' in path.read_text()  # the bad value was not written


# --- the map ----------------------------------------------------------------------------------

def test_colours_are_stable_unique_and_configurable() -> None:
    agents = ['researcher', 'planner', 'coder', 'reviewer']
    first = agent_color_map(agents)
    assert first == agent_color_map(reversed(agents))
    assert len(set(first.values())) == len(agents)
    assert first['coder'] == DEFAULT_AGENT_COLORS[0]  # name order: coder comes first
    assert agent_color('researcher', first) == first['researcher']
    assert agent_color_map(['coder', 'planner'], {'coder': '#123abc'})['coder'] == '#123ABC'


def test_configured_colours_come_first_and_are_never_reused() -> None:
    palette_blue = DEFAULT_AGENT_COLORS[1]
    colors = agent_color_map(['a', 'b', 'c'], {'c': DEFAULT_AGENT_COLORS[0], 'absent': palette_blue})
    assert colors['c'] == DEFAULT_AGENT_COLORS[0]
    assert palette_blue not in colors.values()  # kept for its agent, even while it's away
    assert colors['a'] == DEFAULT_AGENT_COLORS[2] and colors['b'] == DEFAULT_AGENT_COLORS[3]


def test_more_agents_than_the_palette_still_get_distinct_colours() -> None:
    names = [f'agent-{index}' for index in range(12)]
    colors = agent_color_map(names)
    assert len(set(colors.values())) == len(names)
    assert set(DEFAULT_AGENT_COLORS) <= set(colors.values())


@pytest.mark.parametrize('value', ['red', '#123', '123456', '#12345G', ''])
def test_map_refuses_bad_hex(value: str) -> None:
    with pytest.raises(ValueError):
        normalize_agent_color(value)


def test_a_shared_configured_colour_is_kept_and_automatic_ones_stay_distinct() -> None:
    shared = DEFAULT_AGENT_COLORS[0]
    colors = agent_color_map(['a', 'b', 'c', 'd', 'e'], {'a': shared, 'b': shared.lower()})
    assert colors['a'] == colors['b'] == shared
    automatic = [colors[name] for name in 'cde']
    assert len(set(automatic)) == 3 and shared not in automatic
    assert automatic == list(DEFAULT_AGENT_COLORS[1:4])  # the next unused palette colours, in name order


# --- the office -------------------------------------------------------------------------------

def office(statuses: dict[str, Status], order: list[str] | None = None, terminal_colors: bool = False) -> OfficeView:
    world = World(LeadShape(), lead='claude', rng=random.Random(1), still=True)
    world.resize(100, 30)
    names = order or list(statuses)
    world.load([Agent(n, 'claude', statuses[n], f'p-{n}') for n in names],
               [Card('#5', 'task', Column.DOING, 'codex1'), Card('#6', 'task', Column.TODO, 'codex2')])
    return OfficeView(world, Sprites('ascii'), pet_colors={'codex1': BLUE}, terminal_colors=terminal_colors)


def styles(view: OfficeView) -> dict[str, str]:
    """Each drawn text (card, name, sprite frame) with its style."""
    return {text: style for row in view._overlays().values() for _, text, style in row}


TEAM = {'claude': Status.WORKING, 'codex1': Status.IDLE, 'codex2': Status.WORKING}


def test_cards_and_names_take_the_agents_colour() -> None:
    view = office(TEAM)
    drawn = styles(view)
    other = view.agent_colors()['codex2']
    assert drawn['#5'] == f'bold {BLUE}' and drawn['codex1'] == BLUE
    assert drawn['#6'] == f'bold {other}' and drawn['codex2'] == other and other in DEFAULT_AGENT_COLORS
    assert view.name_style('codex1') == BLUE


def test_pets_keep_their_status_colour() -> None:
    view = office(TEAM)
    frames = {style for row in view._overlays().values() for _, text, style in row if text not in TEAM and not text.startswith('#')}
    assert STATUS_STYLE[Status.IDLE] in frames and STATUS_STYLE[Status.WORKING] in frames
    assert BLUE not in frames  # only the name and the card are blue


def test_a_blocked_agents_name_stays_red() -> None:
    drawn = styles(office({**TEAM, 'codex1': Status.BLOCKED}))
    assert drawn['codex1 ❗'] == STATUS_STYLE[Status.BLOCKED] and drawn['#5'] == f'bold {BLUE}'


def test_colours_do_not_follow_the_team_order() -> None:
    first = office(TEAM).agent_colors()
    assert office(TEAM, order=['codex2', 'codex1', 'claude']).agent_colors() == first


def test_green_screen_keeps_the_terminals_colours() -> None:
    view = office(TEAM, terminal_colors=True)
    drawn = styles(view)
    assert drawn['codex1'] == 'dim' and view.name_style('codex1') is None
    assert drawn['#5'] == f'bold {CARD_COLORS[1]}'  # codex1 is second by name: claude, codex1, codex2


def test_team_panel_names_take_the_colour(tmp_path: Path) -> None:
    from tomville.tui.app import TeamPanel, TomvilleApp

    async def run() -> tuple[str, list[tuple[int, str]]]:
        settings = settings_from_data({'demo': True, 'pets': {'codex2': {'color': '#2997ff'}}})
        app = TomvilleApp(project=tmp_path, settings=settings, live=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            rendered = app.query_one(TeamPanel).render()
            return rendered.plain, [(span.start, str(span.style)) for span in rendered.spans]

    plain, spans = asyncio.run(run())
    assert (plain.index('codex2'), 'rgb(41,151,255)') in spans  # #2997FF
