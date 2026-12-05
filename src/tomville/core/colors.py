"""Each agent's colour (M20, #182): `[pets.NAME] color`, or a palette colour by name.

Based on the colour half of #117 by IamDavidLe. The pet itself keeps its status
colour; names and office board cards use these.
"""
from __future__ import annotations

import colorsys
import re
from collections.abc import Iterable, Mapping

DEFAULT_AGENT_COLORS = (
    "#F59E0B",  # amber
    "#2997FF",  # blue
    "#A855F7",  # purple
    "#22C55E",  # green
    "#EC4899",  # pink
    "#06B6D4",  # cyan
    "#EAB308",  # yellow
    "#14B8A6",  # teal
)

_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_GOLDEN_RATIO = 0.618033988749895


def normalize_agent_color(value: object, key: str = "agent color") -> str:
    """A configured `#RRGGBB` colour in upper case; `key` names the setting in the error."""
    if not isinstance(value, str) or not _HEX_COLOR.fullmatch(value):
        raise ValueError(f"{key} must be a #RRGGBB hex colour")
    return value.upper()


def check_pet_colors(pets: Mapping[str, Mapping[str, object]]) -> dict[str, str]:
    """Every `[pets.NAME] color`, upper case; refuses a bad format or one colour on two agents."""
    colors: dict[str, str] = {}
    owner: dict[str, str] = {}
    for name, table in pets.items():
        if "color" not in table:
            continue
        color = normalize_agent_color(table["color"], f"pets.{name}.color")
        if color in owner:
            raise ValueError(f"pets.{owner[color]}.color and pets.{name}.color are both {color}; "
                             "each agent needs its own colour")
        owner[color] = name
        colors[name] = color
    return colors


def _generated_color(index: int) -> str:
    """Bright colours past the palette, the same for the same index."""
    hue = (index * _GOLDEN_RATIO) % 1.0
    red, green, blue = colorsys.hls_to_rgb(hue, 0.64, 0.72)
    return f"#{round(red * 255):02X}{round(green * 255):02X}{round(blue * 255):02X}"


def agent_color_map(agents: Iterable[str], configured: Mapping[str, str] | None = None) -> dict[str, str]:
    """One different colour per agent, whatever the order of `agents`.

    Configured colours come first, and no other agent gets one of them, even when
    its agent isn't in `agents`. The rest take the next unused palette colour in
    name order, then generated colours when the palette runs out.
    """
    names = sorted({name for name in agents if name})
    configured = {name: normalize_agent_color(color) for name, color in (configured or {}).items()}
    if len(set(configured.values())) < len(configured):
        raise ValueError("configured agent colours must all be different")
    used = set(configured.values())
    result = {name: configured[name] for name in names if name in configured}
    palette = [color for color in DEFAULT_AGENT_COLORS if color not in used]
    generated = len(DEFAULT_AGENT_COLORS)
    for name in names:
        if name in result:
            continue
        if palette:
            color = palette.pop(0)
        else:
            color = _generated_color(generated)
            generated += 1
            while color in used:
                color = _generated_color(generated)
                generated += 1
        result[name] = color
        used.add(color)
    return result


def agent_color(agent: str, colors: Mapping[str, str]) -> str:
    """An agent's colour from the map; the first palette colour for one it doesn't know."""
    return colors.get(agent, DEFAULT_AGENT_COLORS[0])

