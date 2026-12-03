"""Readable set targets for workout cards; preserve order and load conventions."""

from html import escape

from metrics.utils.recommendation_text import (
    goal_load,
    goal_quantity,
    goal_reserve,
    slot_status_text,
)


def recommendation_sets_html(item):
    """Collapse identical sets; show different targets in numbered rows."""
    if not item.goals:
        return ""
    uniform_status = ""
    if item.decision is not None:
        targets = item.decision.targets
        statuses = {slot_status_text(target) for target in targets}
        if any(target.goal is None for target in targets) or len(statuses) > 1:
            rows = []
            for target in targets:
                goal = target.goal
                label = f"Set {target.slot}"
                status = slot_status_text(target) if goal is not None else ""
                if status:
                    label += f" · {status}"
                quantity = goal_quantity(goal) if goal else "Unavailable"
                load = goal_load(goal) if goal else ""
                rows.append(
                    '<div class="recommendation-set-row">'
                    f'<span class="recommendation-set-label">{escape(label)}</span>'
                    f'<span class="recommendation-set-quantity">{escape(quantity)}</span>'
                    f'<span class="recommendation-set-load">{escape(load)}</span></div>'
                )
            content = '<div class="recommendation-set-list">' + "".join(rows) + "</div>"
            if reserve := goal_reserve(item):
                content += f'<div class="recommendation-set-rir">{escape(reserve)}</div>'
            return content
        uniform_status = next(iter(statuses))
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
    if uniform_status:
        content += f'<div class="recommendation-set-rir">{escape(uniform_status)}</div>'
    return content
