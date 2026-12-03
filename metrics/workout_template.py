"""Editable phone notes: proposed targets are separate from performed results."""

from metrics.utils.recommendation_text import empty_target_text, goal_summary, plan_reference


def workout_template_limitation(recommendation):
    """The TXT loader applies one weight convention per exercise block."""
    for item in recommendation.exercises:
        if item.decision is not None and len({goal.load_type for goal in item.goals}) > 1:
            return "Copy Workout cannot represent multiple load conventions for one exercise."
    return None


def workout_template(upcoming, recommendation, exercise_names):
    if limitation := workout_template_limitation(recommendation):
        raise ValueError(limitation)
    lines = [
        f"Date: {upcoming.slot.scheduled_date:%Y-%m-%d}",
        f"Workout: {upcoming.slot.name}",
        "Time:",
        "",
    ]
    targets = {target.plan_exercise_id: target.exercise for target in upcoming.targets}
    for index, item in enumerate(recommendation.exercises, 1):
        planned = targets[item.plan_exercise_id]
        name = " ".join(
            exercise_names.get(
                item.actual_exercise_id, f"Exercise #{item.actual_exercise_id}"
            ).split()
        )
        lines.append(f"{index}. {name}")
        if item.goals:
            if item.decision is not None and recommendation.block.phase in (
                "normal",
                "unconfigured",
            ):
                lines.append("Plan: " + plan_reference(planned))
            prefix = "Starting loads; " if item.reason_code == "reuse_exercise_baseline" else ""
            lines.append("Target: " + prefix + goal_summary(item))
        else:
            if recommendation.block.phase in ("normal", "unconfigured"):
                lines.append("Plan: " + plan_reference(planned))
            label, guidance = empty_target_text(item, recommendation.block)
            lines.append(f"Target: {label}. {guidance}".rstrip())
        if any(
            goal.load_type in ("bodyweight", "assisted_bodyweight", "manual_bodyweight")
            for goal in item.goals
        ):
            lines.append("Weight: additional")
            if any(goal.load_type == "assisted_bodyweight" for goal in item.goals):
                lines.append("Assistance (kg):")
        lines.append("Result:")
        lines.append("RIR:")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
