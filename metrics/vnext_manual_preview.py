"""C24 partial selections scoped to one current, read-only recommendation."""

import hashlib
import json
from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import date, datetime, time
from enum import Enum
from fractions import Fraction

from metrics.utils.recommendation_text import complete_setup_allowed
from metrics.vnext_adaptation import settings_available
from metrics.vnext_decision_text import explanation
from models.progression import SetGoal
from models.progression_vnext._validation import instance, integer, items
from models.progression_vnext.context import MeasurementUnit, ScheduledPhase
from models.progression_vnext.recommendation import (
    Action,
    Confidence,
    Decision,
    ExerciseDecision,
    ManualPreviewScope,
    PreviewSlot,
    ReserveBand,
    TargetStatus,
)
from models.set_load import SetLoad

_ELIGIBLE = frozenset(
    (
        "new_required_set",
        "required_slot_missing",
        "load_setting_missing",
        "current_external_weight_unavailable",
        "adaptation_setting_unverified",
        "adaptation_higher_range_unverified",
        "adaptation_reserve_unverified",
    )
)


def _stable(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime, time)):
        return {"date_or_time": value.isoformat()}
    if type(value) is float:
        return {"float": value.hex()}
    if isinstance(value, Fraction):
        return {"fraction": [value.numerator, value.denominator]}
    if is_dataclass(value):
        return {
            "type": type(value).__name__,
            "fields": {item.name: _stable(getattr(value, item.name)) for item in fields(value)},
        }
    if type(value) is tuple:
        return [_stable(item) for item in value]
    if type(value) is frozenset:
        return sorted(
            (_stable(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True)
        )
    return value


def _ordinary_preview_allowed(decision):
    return (
        decision.context.phase in (ScheduledPhase.NORMAL, ScheduledPhase.UNCONFIGURED)
        and decision.primary.action not in (Action.MANUAL_REVIEW, Action.INSUFFICIENT_DATA)
        and not (
            decision.phase_evidence is not None
            and decision.phase_evidence.boundary is not None
            and not decision.phase_evidence.fresh_baseline.executions
        )
    )


def preview_scope(analysis, decision, phase):
    """Issue a preview scope only for independently eligible unresolved slots."""
    if not _ordinary_preview_allowed(decision) or phase.requires_ordinary_return:
        return None
    conventions = {item.goal.load_type for item in decision.targets if item.goal is not None}
    if not conventions:
        # The existing complete-start workflow owns an entirely empty exercise.
        return None
    common = next(iter(conventions)) if len(conventions) == 1 else None
    slots = []
    for item in decision.targets:
        if item.goal is not None or item.decision.reason_code not in _ELIGIBLE:
            continue
        measured = analysis.performance.slots[item.slot - 1].latest
        convention = (
            measured.loading.load_type
            if measured is not None and measured.loading is not None
            else common
        )
        slots.append(PreviewSlot(item.slot, convention))
    if not slots:
        return None
    history = analysis.performance.history
    encoded = json.dumps(
        _stable(("vnext-partial-preview-v1", history, decision, tuple(slots))),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return ManualPreviewScope(hashlib.sha256(encoded.encode("utf-8")).hexdigest(), tuple(slots))


@dataclass(frozen=True, slots=True)
class ManualTargetSelection:
    actual_exercise_id: int
    slot: int
    unit: MeasurementUnit
    quantity: int
    loading: SetLoad

    def __post_init__(self):
        integer(self.actual_exercise_id, "manual actual exercise")
        integer(self.slot, "manual working slot")
        integer(self.quantity, "manual target quantity")
        instance(self.unit, MeasurementUnit, "manual target unit")
        instance(self.loading, SetLoad, "manual setting")
        if self.loading.assistance_kg is None or self.loading.body_mass_kg is not None:
            raise ValueError(
                "Manual settings require known assistance and exclude body-mass snapshots"
            )


def apply_manual_preview(
    current: ExerciseDecision,
    scope: ManualPreviewScope,
    selections: tuple[ManualTargetSelection, ...],
) -> ExerciseDecision:
    """Merge selections into a freshly resolved decision without regenerating other slots."""
    instance(scope, ManualPreviewScope, "manual preview scope")
    items(selections, ManualTargetSelection, "manual preview selections")
    if current.manual_preview != scope or not _ordinary_preview_allowed(current):
        raise ValueError("The manual preview is stale or unavailable")
    eligible = {item.number: item for item in scope.slots}
    numbers = tuple(choice.slot for choice in selections)
    if len(set(numbers)) != len(numbers):
        raise ValueError("Each preview slot may receive only one selection")
    context = current.context
    plan = context.prescription
    targets = list(current.targets)
    for choice in selections:
        rule = eligible.get(choice.slot)
        if rule is None or not 1 <= choice.slot <= len(targets):
            raise ValueError("The working slot is not eligible for a manual preview")
        prior = targets[choice.slot - 1]
        if (
            prior.goal is not None
            or prior.status is not TargetStatus.MANUAL
            or prior.decision.reason_code not in _ELIGIBLE
        ):
            raise ValueError("A manual preview cannot override an existing target")
        if choice.actual_exercise_id != context.actual_exercise_id or choice.unit is not plan.unit:
            raise ValueError("The manual selection does not match the current exercise or unit")
        if not plan.target_min <= choice.quantity <= plan.target_max:
            raise ValueError("The manual quantity must be within the current prescription")
        load = choice.loading
        if rule.load_type not in (None, load.load_type) or not settings_available(
            load, context.equipment
        ):
            raise ValueError("The manual selection uses an unsupported load convention or setting")
        goal = SetGoal(
            load.external_weight_kg,
            choice.quantity,
            choice.quantity,
            choice.unit.value,
            load.load_type,
            load.assistance_kg,
        )
        reserve = ReserveBand(plan.target_rir) if plan.target_rir is not None else None
        reason = "manual_preview_selected"
        previous = prior.decision
        text = explanation(
            reason, choice.unit, previous.details, previous.evidence, goal=goal, reserve=reserve
        )
        decision = Decision(
            Action.ESTABLISH_BASELINE,
            reason,
            text,
            Confidence.HIGH,
            previous.evidence,
            previous.details,
        )
        targets[choice.slot - 1] = replace(prior, decision=decision, goal=goal, reserve=reserve)
    return replace(current, targets=tuple(targets))


def apply_complete_start(current, goals, *, saved):
    """Project complete prospective settings onto the internal decision."""
    items(goals, SetGoal, "complete starting loads")
    if not complete_setup_allowed(current) or len(goals) != len(current.targets):
        raise ValueError("A complete start requires every unresolved ordinary target")
    plan = current.context.prescription
    reserve = ReserveBand(plan.target_rir) if plan.target_rir is not None else None
    code = "manual_start_selected"
    text = (
        "Saved starting loads. Log and link the workout."
        if saved
        else "Starting loads for this preview. Log and link the workout."
    )
    primary = Decision(
        Action.ESTABLISH_BASELINE, code, text, Confidence.HIGH, current.primary.evidence
    )
    targets = []
    for existing, goal in zip(current.targets, goals, strict=True):
        if (
            goal.weight is None
            or goal.unit != plan.unit
            or (goal.minimum, goal.maximum) != (plan.target_min, plan.target_max)
            or goal.load_type == "assisted_bodyweight"
            and goal.assistance_kg is None
        ):
            raise ValueError("Provide a complete setting in the planned quantity range")
        decision = replace(primary, evidence=existing.decision.evidence)
        targets.append(replace(existing, decision=decision, goal=goal, reserve=reserve))
    return replace(current, primary=primary, targets=tuple(targets))
