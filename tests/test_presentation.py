import pytest

from tomville.core.models import WorkCategory
from tomville.core.presentation import (
    DEFAULT_AGENT_COLORS,
    agent_color,
    agent_color_map,
    normalize_agent_color,
    resolve_work_category,
)


def test_agent_colors_are_stable_unique_and_configurable():
    agents = ["researcher", "planner", "coder", "reviewer"]
    first = agent_color_map(agents)
    second = agent_color_map(reversed(agents))

    assert first == second
    assert len(set(first.values())) == len(agents)
    assert first["coder"] == DEFAULT_AGENT_COLORS[0]
    assert agent_color("researcher", first) == first["researcher"]
    assert agent_color_map(["coder", "planner"], {"coder": "#123abc"})["coder"] == "#123ABC"


def test_agent_colors_extend_palette_without_collisions():
    names = [f"agent-{index}" for index in range(12)]
    colors = agent_color_map(names)

    assert len(colors) == len(names)
    assert len(set(colors.values())) == len(names)
    assert set(DEFAULT_AGENT_COLORS) <= set(colors.values())


@pytest.mark.parametrize("value", ["red", "#123", "123456", "#12345G", ""])
def test_agent_color_rejects_invalid_hex(value):
    with pytest.raises(ValueError):
        normalize_agent_color(value)


def test_configured_agent_colors_must_be_unique():
    with pytest.raises(ValueError, match="used more than once"):
        agent_color_map(["a", "b"], {"a": "#123456", "b": "#123456"})


def test_work_category_resolution_uses_explicit_then_metadata_then_inference():
    assert resolve_work_category(
        explicit=WorkCategory.TESTING,
        task_category=WorkCategory.REVIEW,
        agent_category=WorkCategory.PLANNING,
        source="github",
        event_type="task_moved",
        message="#10 moved to review",
    ) == (WorkCategory.TESTING, False)
    assert resolve_work_category(
        task_category="review",
        agent_category=WorkCategory.PLANNING,
        source="github",
        event_type="task_moved",
        message="#10 moved to doing",
    ) == (WorkCategory.REVIEW, False)
    assert resolve_work_category(
        agent_category="planning",
        source="github",
        event_type="task_moved",
        message="#10 moved to doing",
    ) == (WorkCategory.PLANNING, False)
    assert resolve_work_category(
        source="github",
        event_type="task_moved",
        message="#10 moved to doing",
    ) == (WorkCategory.DEVELOPMENT, True)


@pytest.mark.parametrize(("source", "event_type", "message", "expected"), [
    ("herdr", "blocked", "coder is blocked", WorkCategory.BLOCKED),
    ("telegram", "message_sent", "tom → lead: please assign this", WorkCategory.COORDINATION),
    ("agent", "doc_changed", "researcher updated notes.md", WorkCategory.DOCUMENTATION),
    ("github", "task_moved", "#9 moved to review", WorkCategory.REVIEW),
    ("herdr", "status_changed", "coder became idle", WorkCategory.IDLE),
    ("github", "task_moved", "#10 changed", WorkCategory.UNKNOWN),
])
def test_work_category_inference_is_source_aware(source, event_type, message, expected):
    category, inferred = resolve_work_category(source=source, event_type=event_type, message=message)
    assert category is expected
    assert inferred


def test_work_category_does_not_guess_from_agent_name():
    category, inferred = resolve_work_category(
        source="agent", event_type="unknown", message="", agent_category=None,
    )
    assert category is WorkCategory.UNKNOWN
    assert inferred
