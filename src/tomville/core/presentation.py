"""Shared presentation rules for stable agent identity and work categories."""
from __future__ import annotations

import colorsys
import re

from tomville.core.models import WorkCategory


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

_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_GOLDEN_RATIO = 0.618033988749895


def normalize_agent_color(value: str) -> str:
    """Validate and normalize a configured #RRGGBB agent color."""
    if not isinstance(value, str) or not _HEX_COLOR.fullmatch(value):
        raise ValueError("agent color must be a #RRGGBB hex value")
    return value.upper()


def _generated_color(index: int) -> str:
    """Extend the default palette with deterministic, bright colors."""
    hue = (index * _GOLDEN_RATIO) % 1.0
    red, green, blue = colorsys.hls_to_rgb(hue, 0.64, 0.72)
    return f"#{round(red * 255):02X}{round(green * 255):02X}{round(blue * 255):02X}"


def agent_color_map(
    agent_ids,
    configured: dict[str, str | None] | None = None,
) -> dict[str, str]:
    """Return one unique, stable color per agent for the supplied roster.

    Configured colors are kept first; remaining agents receive the next unused
    palette color in sorted agent-id order. Additional colors are generated
    deterministically when a team has more agents than the built-in palette.
    """
    names = sorted({name for name in agent_ids if isinstance(name, str) and name})
    configured = configured or {}
    result: dict[str, str] = {}
    used: set[str] = set()
    for name in names:
        value = configured.get(name)
        if value:
            color = normalize_agent_color(value)
            if color in used:
                raise ValueError(f"configured agent color {color} is used more than once")
            result[name] = color
            used.add(color)

    generated_index = len(DEFAULT_AGENT_COLORS)
    for name in names:
        if name in result:
            continue
        color = next((candidate for candidate in DEFAULT_AGENT_COLORS if candidate not in used), None)
        while color is None:
            candidate = _generated_color(generated_index)
            generated_index += 1
            if candidate not in used:
                color = candidate
        result[name] = color
        used.add(color)
    return result


def agent_color(agent_id: str, colors: dict[str, str]) -> str:
    """Look up an agent's identity color through the centralized color map."""
    return colors.get(agent_id, DEFAULT_AGENT_COLORS[0])


def parse_work_category(value) -> WorkCategory | None:
    """Return a known category, or None when metadata is absent or unrecognized."""
    if isinstance(value, WorkCategory):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return WorkCategory(value.strip().lower())
    except ValueError:
        return None


def infer_work_category(source: str, event_type: str, message: str) -> WorkCategory:
    """Infer only categories supported by the event's source and content."""
    kind = str(event_type).lower()
    source = str(source).lower()
    message = str(message).lower()

    if kind in {"blocked", "approval_needed", "login_needed", "merge_conflict"}:
        return WorkCategory.BLOCKED
    if kind == "doc_changed" or source in {"doc", "docs", "document", "documentation"}:
        return WorkCategory.DOCUMENTATION
    if kind == "message_sent" or source in {"message", "telegram"}:
        return WorkCategory.COORDINATION
    if kind == "status_changed":
        if re.search(r"\b(blocked|waiting for approval)\b", message):
            return WorkCategory.BLOCKED
        if re.search(r"\b(idle|done)\b", message):
            return WorkCategory.IDLE
        if re.search(r"\bworking\b", message):
            return WorkCategory.DEVELOPMENT
    if kind == "task_moved":
        if re.search(r"\b(review|reviewing|changes requested|approved)\b", message):
            return WorkCategory.REVIEW
        if re.search(r"\b(doing|development|implement|coding|fix(?:ed|ing)?)\b", message):
            return WorkCategory.DEVELOPMENT
        if re.search(r"\btodo\b", message):
            return WorkCategory.PLANNING
    return WorkCategory.UNKNOWN


def resolve_work_category(
    *,
    explicit=None,
    task_category=None,
    agent_category=None,
    source="",
    event_type="",
    message="",
    fallback=WorkCategory.UNKNOWN,
) -> tuple[WorkCategory, bool]:
    """Resolve event category in explicit → task → agent → inferred → fallback order.

    The boolean is true when inference or the generic fallback supplied the
    category, allowing callers to retain the confidence signal for debugging.
    Agent names are never used as category hints.
    """
    for candidate in (explicit, task_category, agent_category):
        category = parse_work_category(candidate)
        if category is not None:
            return category, False
    inferred = infer_work_category(source, event_type, message)
    if inferred is not WorkCategory.UNKNOWN:
        return inferred, True
    return parse_work_category(fallback) or WorkCategory.UNKNOWN, True
