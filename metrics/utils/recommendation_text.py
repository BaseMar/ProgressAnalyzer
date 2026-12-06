"""Shared text for recommendation cards, workout notes and analytical summaries."""

from models.progression import MANUAL_START_REASONS

_COMPLETE_START_CODES = frozenset(
    (
        "no_history",
        "omission",
        "expired",
        "continuation_gap_exceeded",
        "adaptation_higher_range_unverified",
        "adaptation_reserve_unverified",
        "adaptation_setting_unverified",
    )
)


def complete_setup_allowed(decision):
    return (
        decision.context.phase in ("normal", "unconfigured")
        and decision.primary.reason_code in _COMPLETE_START_CODES
        and all(item.goal is None for item in decision.targets)
        and not (
            decision.phase_evidence is not None
            and decision.phase_evidence.boundary is not None
            and not decision.phase_evidence.fresh_baseline.executions
        )
        and not any(
            item.code
            in (
                "duplicate_conflict",
                "ambiguous_occurrence",
                "unattributed_occurrence",
                "exercise_identity_unverified",
                "observation_order_unresolved",
                "unit_changed",
                "unresolved_severe_regression",
                "severe_history_needs_baseline_review",
            )
            for item in decision.restrictions
        )
    )


def needs_starting_loads(item, block):
    if item.decision is not None:
        return block.phase in ("normal", "unconfigured") and complete_setup_allowed(item.decision)
    return (
        not item.goals
        and block.phase in ("normal", "unconfigured")
        and item.reason_code in MANUAL_START_REASONS
    )


def empty_target_text(item, block):
    """Label and explain an empty target using the editor's actual eligibility."""
    if needs_starting_loads(item, block):
        return "Starting loads needed", recommendation_note(item)

    guidance = recommendation_note(item)
    if item.reason_code == "incomplete_sets":
        guidance = (
            "The latest relevant workout is missing the working sets needed for this target. "
            "Review the workout in History."
        )
    elif item.reason_code == "missing_rir":
        guidance = "Complete the recorded RIR in History."
    if block.phase == "deload":
        if item.reason_code in (
            "no_normal_baseline",
            "manual_start",
            "no_ordinary_source_in_cycle",
        ):
            guidance = "A comparable ordinary execution is needed for this deload."
        elif item.reason_code == "history_gap":
            guidance = "The ordinary execution is too old to calculate a deload target."
        return "No deload target available", guidance
    return "Unavailable", guidance


def plan_reference(planned):
    unit = "reps" if planned.target_unit == "reps" else "s"
    sets = "set" if planned.set_count == 1 else "sets"
    text = f"{planned.set_count} {sets}, {quantity_range(planned.target_min, planned.target_max)} {unit}"
    if planned.target_unit == "reps" and planned.target_rir is not None:
        text += f"; RIR: {planned.target_rir}"
    return text


def quantity_range(minimum, maximum):
    return str(minimum) if minimum == maximum else f"{minimum}–{maximum}"


def goal_quantity(goal):
    unit = "s" if goal.unit == "seconds" else "reps"
    return f"{quantity_range(goal.minimum, goal.maximum)} {unit}"


def goal_load(goal):
    if goal.load_type == "manual_bodyweight":
        return "choose added weight or assistance"
    value = f"{goal.weight:g} kg" if goal.weight is not None else "choose load"
    if goal.load_type in ("bodyweight", "assisted_bodyweight"):
        value = (
            f"bodyweight + {value}"
            if goal.weight is not None
            else "bodyweight · choose added weight"
        )
        if goal.load_type == "assisted_bodyweight":
            assistance = (
                f"{goal.assistance_kg:g} kg" if goal.assistance_kg is not None else "unknown"
            )
            value += f" · assistance {assistance}"
    return value


def goal_reserve(item):
    if item.target_rir is None:
        return ""
    if item.target_rir_max is not None:
        return f"RIR {item.target_rir}–{item.target_rir_max}"
    return f"RIR ≥ {item.target_rir}"


def slot_status_text(target):
    return {"established": "", "provisional": "Provisional", "manual": "Manual"}[target.status]


def goal_summary(item):
    """Keep uniform loads compact while preserving unequal per-set targets."""
    if not item.goals:
        return "Target not available yet"
    uniform_status = ""
    if item.decision is not None:
        targets = item.decision.targets
        statuses = {slot_status_text(target) for target in targets}
        if any(target.goal is None for target in targets) or len(statuses) > 1:
            labels = []
            for target in targets:
                goal = target.goal
                label = f"{goal_load(goal)} × {goal_quantity(goal)}" if goal else "Unavailable"
                if goal and (status := slot_status_text(target)):
                    label += f" ({status.lower()})"
                labels.append(f"S{target.slot}: {label}")
            if reserve := goal_reserve(item):
                labels.append(reserve)
            return " · ".join(labels)
        uniform_status = next(iter(statuses))
    first = item.goals[0]
    if (
        first.load_type in ("legacy", "external")
        and first.weight is not None
        and all(
            goal.weight == first.weight
            and goal.unit == first.unit
            and goal.load_type == first.load_type
            for goal in item.goals
        )
    ):
        quantities = [quantity_range(goal.minimum, goal.maximum) for goal in item.goals]
        unit = "s" if first.unit == "seconds" else "reps"
        quantity = (
            f"{len(item.goals)} × {quantities[0]}"
            if len(set(quantities)) == 1
            else " / ".join(quantities)
        )
        load = f"{goal_load(first)} · " if first.weight or item.decision is not None else ""
        label = f"{load}{quantity} {unit}"
    else:
        label = " · ".join(
            f"S{index}: {goal_load(goal)} × {goal_quantity(goal)}"
            for index, goal in enumerate(item.goals, 1)
        )
    if reserve := goal_reserve(item):
        label += f" · {reserve}"
    if uniform_status:
        label += f" · {uniform_status}"
    if item.reason_code == "time_below_range":
        label += f" · {recommendation_note(item)}"
    return label


def recommendation_source_text(item):
    """Describe the recorded dates cited by the card's decision."""
    decision = item.decision
    if decision is None or item.reason_code == "manual_start_selected":
        return ""
    primary = decision.primary
    review = not item.goals or item.action in ("manual_review", "insufficient_data")
    if primary.reason_code in ("supported_deload_source", "first_ordinary_baseline"):
        phase = decision.phase_evidence
        sources = (phase.source,) if phase and phase.source else ()
    elif review:
        sources = primary.evidence.executions
    else:
        # A change can cite only affected sets. Other displayed goals can have their own sources.
        sources = (
            *primary.evidence.executions,
            *primary.details.corroboration.executions,
            *(
                source
                for comparison in primary.details.timed_ranking
                for refs in (comparison.earlier_evidence, comparison.later_evidence)
                for source in refs.executions
            ),
            *(
                source
                for target in decision.targets
                if target.goal is not None and target.status != "manual"
                for source in target.decision.evidence.executions
            ),
        )
    dates = sorted({source.performed_on for source in sources})
    if not dates:
        return ""
    show_year = any(day.year != item.scheduled_date.year for day in dates)
    date_format = "%b %Y" if show_year else "%b"
    labels = [f"{day.day} {day:{date_format}}" for day in dates]
    if review:
        label = "Source to review" if len(labels) == 1 else "Sources to review"
        return f"{label}: {', '.join(labels)}"
    if len(labels) == 1:
        return f"Based on the {labels[0]} workout"
    return f"Based on workouts on {', '.join(labels[:-1])} and {labels[-1]}"


def repetition_cap_note(item):
    """Explain which displayed set targets were capped by the plan."""
    decision = item.decision
    if decision is None or decision.context.prescription.unit != "reps":
        return ""
    capped = [
        str(target.slot)
        for target in decision.targets
        if target.goal is not None
        and target.decision.reason_code == "recorded_quantity_capped_at_ceiling"
    ]
    if not capped:
        return ""
    maximum = decision.context.prescription.target_max
    limit = f"{maximum} {'rep' if maximum == 1 else 'reps'}"
    if len(capped) == len(decision.targets):
        return f"The plan caps the target at {limit} per set."
    if len(capped) == 1:
        return f"The plan caps set {capped[0]} at {limit}."
    return f"The plan caps sets {', '.join(capped[:-1])} and {capped[-1]} at {limit}."


def recommendation_note(item):
    if item.reason_code == "manual_start_selected":
        return (
            "Saved starting loads. Log and link the workout."
            if item.reason.startswith("Saved starting loads.")
            else "Starting loads for this preview. Log and link the workout."
        )
    notes = {
        "one_more_rep": "Add one rep; keep each set's load and RIR.",
        "upper_range_confirmed": "Every set reached the upper rep limit.",
        "equalize_loads": "Bring lighter sets toward the first working load.",
        "minimum_not_met": "Below the minimum: reduce the affected set by one step.",
        "reduction_step_not_supported": "Choose a lower load manually for the affected set.",
        "manual_start": "The plan context changed.",
        "more_time": "Add up to five seconds within the planned range.",
        "time_ceiling_manual": "Time limit reached. Choose a new range or load.",
        "confirm_upper_range": "Repeat the upper rep limit at the planned RIR.",
        "rir_below_target": "Repeat the result; prioritize the planned RIR.",
        "below_range": "Keep the load and work toward the planned range.",
        "mixed_loads": "Keep per-set loads; increases require equal working loads.",
        "mixed_range": "Keep the load until every set reaches the upper limit.",
        "timed_exercise": "Keep the recorded load and planned time range.",
        "bodyweight_load_manual": "Choose added weight or assistance; keep the displayed rep target.",
        "unknown_load": "Complete body mass or assistance in History.",
        "mixed_load_convention": "Load conventions differ. Choose the next load manually.",
        "zero_load": "Keep this target; choose any added load manually.",
        "weight_step_not_supported": "The weight step is too large. Choose the load manually.",
        "scheduled_deload": "Keep repetitions; use lighter loads and RIR 3–4.",
        "resume_after_deload": "Repeat your last regular loads and reps.",
        "no_history": "No usable history for this prescription.",
        "no_normal_baseline": "No comparable ordinary baseline in this block.",
        "reuse_exercise_baseline": "Repeat recorded results at the planned RIR.",
        "changed_set_count": "Keep recorded sets; establish targets for new sets.",
        "prescription_changed": "Keep compatible results at the current plan targets.",
        "incomplete_sets": "Keep known results; complete missing sets in History.",
        "light_sets": "Log regular working sets before increasing the load.",
        "low_effort_sets": "Sets above RIR 5 cannot confirm progression.",
        "missing_rir": "Repeat known results; complete RIR before increasing.",
        "missing_target_rir": "Set target RIR in Plan → Progression & RIR.",
        "history_gap": "Older result: verify it before increasing.",
        "invalid_values": "Correct the recorded load or RIR in History.",
        "deload_load_not_supported": "Choose a lighter deload load manually.",
        "deload_timed_not_supported": "Choose a lighter timed deload target manually.",
        "already_recorded": "Already linked. Select another workout.",
    }
    if item.reason_code in ("missing_weight_step", "invalid_weight_step"):
        if item.actual_exercise_id != item.planned_exercise_id:
            return "Set a positive weight step for this alternative."
        return "Set the available weight step in Plan → Progression & RIR."
    return notes.get(item.reason_code, item.reason)
