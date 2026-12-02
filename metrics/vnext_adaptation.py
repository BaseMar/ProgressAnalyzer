"""C14 adaptations from independently attributed sets in the latest occurrence."""

from metrics.vnext_cycle import same_planned_position
from metrics.vnext_performance import measured_set_refs
from metrics.vnext_proposal_evidence import setting_available
from models.progression_vnext.context import HistoricalPhase, MeasurementUnit
from models.progression_vnext.evidence import EvidenceClass, EvidenceRefs, RecordedExecution
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.performance import MeasurementState
from models.progression_vnext.proposal import ProposalLimit, ProposedSet
from models.progression_vnext.recommendation import Action, TargetStatus


def settings_available(load, equipment):
    return (
        setting_available(load.external_weight_kg, equipment.available_weights_kg)
        and load.assistance_kg is not None
        and (
            load.load_type != "assisted_bodyweight"
            or setting_available(load.assistance_kg, equipment.available_assistance_kg)
        )
    )


def _slot_problem(execution, number, item, old, context):
    active = context.prescription
    if number > old.set_count:
        return "new_required_set"
    if item is None:
        return (
            "required_slot_missing"
            if number in execution.observation.evidence.missing_slots
            else "working_slot_unresolved"
        )
    if (
        item.assessment.evidence.classification is EvidenceClass.EXCLUDED
        or item.assessment.evidence.slot.number != number
        or item.quantity_state is not MeasurementState.VALID
        or item.assessment.evidence.interpretation.kind not in ("working", "timed")
    ):
        return "adaptation_quantity_unverified"
    if item.setting_state is not MeasurementState.VALID or not settings_available(
        item.loading, context.equipment
    ):
        return "adaptation_setting_unverified"
    higher_range = active.target_min > old.target_min or active.target_max > old.target_max
    if higher_range and item.quantity < active.target_min:
        return "adaptation_higher_range_unverified"
    if active.unit is MeasurementUnit.REPS and active.target_rir is not None:
        reserve = item.assessment.evidence.observation.rir
        if item.reserve_state is not MeasurementState.VALID or reserve < active.target_rir:
            return "adaptation_reserve_unverified"
    return None


def adapt_baseline(performance):
    """Return supported provisional slots and their independent limitations."""
    history = performance.history
    context = history.context
    active = context.prescription
    day = performance.measured_days[-1] if performance.measured_days else None
    if day is None or not day.order_known:
        return (), (
            ProposalLimit(
                Action.MANUAL_REVIEW,
                "adaptation_context_unverified",
                day.refs if day else EvidenceRefs(),
            ),
        )
    execution = day.executions[-1]
    event = execution.observation.evidence.event
    old = event.context.prescription
    if (
        not isinstance(event, RecordedExecution)
        or old is None
        or event.context.phase
        not in (HistoricalPhase.NORMAL, HistoricalPhase.ORDINARY_UNCONFIGURED)
        or HistoryReason.ORDER_UNKNOWN in execution.observation.reasons
        or (
            HistoryReason.ORDER_CHANGED in execution.observation.reasons
            and not same_planned_position(event.context, context)
        )
    ):
        return (), (
            ProposalLimit(Action.MANUAL_REVIEW, "adaptation_context_unverified", execution.refs),
        )
    if old.unit is not active.unit:
        return (), (ProposalLimit(Action.MANUAL_REVIEW, "unit_changed", execution.refs),)
    targets = []
    limits = []
    for number in range(1, active.set_count + 1):
        item = execution.slot(number)
        refs = measured_set_refs((item,)) if item is not None else execution.refs
        problem = _slot_problem(execution, number, item, old, context)
        if problem is not None:
            limits.append(ProposalLimit(Action.MANUAL_REVIEW, problem, refs, number))
            continue
        targets.append(
            ProposedSet(
                number,
                min(item.quantity, active.target_max),
                item.loading,
                active.target_rir,
                TargetStatus.PROVISIONAL,
                "adapted_prescription_baseline",
                refs,
            )
        )
    return tuple(targets), tuple(limits)
