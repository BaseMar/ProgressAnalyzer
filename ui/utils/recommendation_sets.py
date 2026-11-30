"""Readable set targets for workout cards; preserve order and load conventions."""

from html import escape

from metrics.utils.recommendation_text import goal_load, goal_quantity, goal_reserve


def recommendation_sets_html(item):
    """Collapse identical sets; show different targets in numbered rows."""
    if not item.goals:
        return ""
    first = item.goals[0]
    if all(goal == first for goal in item.goals):
        content = (
            '<div class="recommendation-goal">'
            f"{len(item.goals)} × {escape(goal_quantity(first))} · {escape(goal_load(first))}</div>"
        )
    else:
        rows = "".join(
            '<div class="recommendation-set-row">'
            f'<span class="recommendation-set-label">Set {index}</span>'
            f'<span class="recommendation-set-quantity">{escape(goal_quantity(goal))}</span>'
            f'<span class="recommendation-set-load">{escape(goal_load(goal))}</span></div>'
            for index, goal in enumerate(item.goals, 1)
        )
        content = f'<div class="recommendation-set-list">{rows}</div>'
    if reserve := goal_reserve(item):
        content += f'<div class="recommendation-set-rir">{escape(reserve)}</div>'
    return content
