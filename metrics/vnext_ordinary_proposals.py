"""Pure ordinary quantity and setting proposals."""

from metrics.vnext_bodyweight_load import (
    BODYWEIGHT_CONVENTIONS,
    bodyweight_increase,
    bodyweight_reductions,
)
from metrics.vnext_external_load import (
    external_increase,
    external_reduction,
    external_setting_available,
)
from metrics.vnext_performance import measured_set_refs
from metrics.vnext_proposal_evidence import combine_refs, required_measurements
from metrics.vnext_repetition import repetition_candidate
from metrics.vnext_timed import rank_timed_candidates, timed_candidate
from models.progression_vnext.context import MeasurementUnit, ScheduledPhase
from models.progression_vnext.evidence import EvidenceClass, EvidenceRefs
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.history_assessment import HistoryAnalysis
from models.progression_vnext.performance import MeasurementState
from models.progression_vnext.proposal import (
    OrdinaryProposals,
    ProposalLimit,
    ProposalScope,
    ProposedChange,
    ProposedSet,
    SlotProposal,
)
from models.progression_vnext.recommendation import Action, TargetStatus

_INCREASE_ONLY = frozenset(("confirmed_regression_no_increase", "persistent_exercise_plateau"))
_ADAPTATION = frozenset(
    (HistoryReason.ORDER_CHANGED, HistoryReason.PRESCRIPTION_CHANGED, HistoryReason.UNIT_CHANGED)
)
_SEVERE = frozenset(("unresolved_severe_regression", "severe_history_needs_baseline_review"))
_LOCAL_INCREASE = frozenset(("manual_baseline_review", "persistent_set_plateau"))


def _return_requires_baseline(performance):
    history = performance.history
    boundary = max(
        (item.evidence.event.source.performed_on for item in history.deload_observations),
        default=None,
    )
    if boundary is None:
        return False
    for day in reversed(performance.measured_days):
        if day.history.performed_on <= boundary:
            break
        if day.barriers:
            continue
        executions = tuple(
            required_measurements(item, history.context.prescription.set_count)
            for item in day.executions
        )
        if all(
            required and all(item.minimum_attained is True for item in required)
            for required in executions
        ):
            return False
    return True


def _scope(analysis):
    performance = analysis.performance
    context = performance.history.context
    if context.phase is ScheduledPhase.DELOAD:
        return ProposalScope.DELOAD_DEFERRED
    if context.phase is ScheduledPhase.NOT_STARTED:
        return ProposalScope.PHASE_DEFERRED
    if _return_requires_baseline(performance):
        return ProposalScope.RETURN_DEFERRED
    restrictions = {item.code for item in analysis.restrictions}
    if restrictions & _SEVERE:
        return ProposalScope.BASELINE_REVIEW
    if restrictions & _ADAPTATION:
        return ProposalScope.ADAPTATION_DEFERRED
    if restrictions - _INCREASE_ONLY:
        return ProposalScope.BASELINE_REVIEW
    return ProposalScope.ORDINARY


def _slot_baseline(slot, measured, context):
    item = measured.latest if measured.latest is not None else measured.provisional_source
    if any(entry.code == "manual_baseline_review" for entry in slot.restrictions):
        return None, None
    if item is None:
        stop = measured.comparison_stop
        return None, ProposalLimit(
            Action.MAINTAIN,
            "required_slot_unresolved",
            stop.evidence if stop is not None else EvidenceRefs(),
            slot.working_slot,
        )
    refs = measured_set_refs((item,))
    if (
        item.assessment.evidence.classification is not EvidenceClass.COMPARABLE
        or item.quantity_state is not MeasurementState.VALID
        or item.setting is None
    ):
        return None, ProposalLimit(
            Action.MAINTAIN, "recorded_target_unsupported", refs, slot.working_slot
        )
    if item.loading.load_type == "external" and not external_setting_available(
        item.loading.external_weight_kg, context.equipment
    ):
        return None, ProposalLimit(
            Action.MAINTAIN, "current_external_weight_unavailable", refs, slot.working_slot
        )
    prescription = context.prescription
    status = TargetStatus.PROVISIONAL
    if measured.latest is None:
        reason = "prior_compatible_missing_slot_source"
    elif item.quantity < prescription.target_min:
        reason = "recorded_below_minimum"
    elif prescription.unit is MeasurementUnit.REPS and item.assessment.rir_delta is None:
        reason = "recorded_target_reserve_unresolved"
    else:
        status = TargetStatus.ESTABLISHED
        reason = (
            "recorded_quantity_capped_at_ceiling"
            if item.quantity > prescription.target_max
            else "supported_recorded_maintenance"
        )
    return ProposedSet(
        slot.working_slot,
        min(item.quantity, prescription.target_max),
        item.loading,
        prescription.target_rir,
        status,
        reason,
        refs,
    ), None


def _reductions(analysis):
    external, limits = external_reduction(analysis)
    changes, bodyweight_limits = bodyweight_reductions(analysis)
    if external is not None:
        changes = (external, *changes)
    limits = (*limits, *bodyweight_limits)
    if len(changes) <= 1:
        return (changes[0] if changes else None), limits
    refs = combine_refs(*(change.evidence for change in changes))
    if len({change.action for change in changes}) != 1:
        # No approved preference between these independent setting changes.
        return None, (
            *limits,
            ProposalLimit(None, "mixed_reduction_actions_require_manual_review", refs),
        )
    targets = tuple(
        sorted(
            (target for change in changes for target in change.targets),
            key=lambda target: target.working_slot,
        )
    )
    return ProposedChange(
        Action.REDUCE_WEIGHT, "persistent_weight_regression", targets, refs
    ), limits


def _setting_increase(analysis, blocked_slots):
    measured = tuple(
        slot.latest
        for slot in analysis.performance.slots
        if slot.latest is not None and slot.latest.loading is not None
    )
    modes = {item.loading.load_type for item in measured}
    if len(modes) > 1:
        return (
            None,
            EvidenceRefs(),
            (ProposalLimit(None, "mixed_load_conventions", measured_set_refs(measured)),),
        )
    convention = next(iter(modes), "external")
    if convention in BODYWEIGHT_CONVENTIONS:
        return bodyweight_increase(analysis, convention, blocked_slots)
    return external_increase(analysis, blocked_slots)


def propose_ordinary_progression(analysis: HistoryAnalysis) -> OrdinaryProposals:
    """Offer one mutually exclusive ordinary change and independently supported baselines."""
    performance = analysis.performance
    context = performance.history.context
    timed = context.prescription.unit is MeasurementUnit.SECONDS
    quantity_action = Action.INCREASE_TIME if timed else Action.INCREASE_REPS
    scope = _scope(analysis)
    limits = [
        ProposalLimit(None, entry.code, entry.evidence, entry.working_slot)
        for entry in analysis.restrictions
    ]
    slots = []
    sources = tuple(zip(analysis.slots, performance.slots, strict=True))
    for slot, measured in sources:
        limits.extend(
            ProposalLimit(
                quantity_action if entry.code == "persistent_set_plateau" else None,
                entry.code,
                entry.evidence,
                slot.working_slot,
            )
            for entry in slot.restrictions
            if entry.code in _LOCAL_INCREASE
        )
        baseline = None
        if scope is ProposalScope.ORDINARY:
            baseline, limitation = _slot_baseline(slot, measured, context)
            if limitation is not None:
                limits.append(limitation)
        slots.append(SlotProposal(slot.working_slot, measured.latest, baseline))
    slots = tuple(slots)
    if scope is not ProposalScope.ORDINARY:
        return OrdinaryProposals(
            analysis, scope, slots, None, limits=(*limits, ProposalLimit(None, scope.value))
        )

    change, reduction_limits = _reductions(analysis)
    limits.extend(reduction_limits)
    if change is not None or any(entry.code in _INCREASE_ONLY for entry in analysis.restrictions):
        return OrdinaryProposals(analysis, scope, slots, change, limits=tuple(limits))

    blocked_slots = frozenset(
        slot.working_slot
        for slot in analysis.slots
        if any(item.code in _LOCAL_INCREASE for item in slot.restrictions)
    )
    change, confirmation, load_limits = _setting_increase(analysis, blocked_slots)
    limits.extend(load_limits)
    if change is not None:
        return OrdinaryProposals(
            analysis, scope, slots, change, load_confirmation=confirmation, limits=tuple(limits)
        )

    candidates = []
    for (slot, measured), proposed in zip(sources, slots, strict=True):
        if proposed.baseline is None or slot.working_slot in blocked_slots:
            continue
        if timed:
            candidate, limitation = timed_candidate(
                slot, measured, context.prescription, performance.history.policy, proposed.baseline
            )
        else:
            candidate, limitation = repetition_candidate(
                slot, measured, performance, proposed.baseline
            )
        if candidate is not None:
            candidates.append(candidate)
        if limitation is not None:
            limits.append(limitation)
    if timed:
        ranked, change, limitation = rank_timed_candidates(candidates)
        if limitation is not None:
            limits.append(limitation)
        return OrdinaryProposals(
            analysis,
            scope,
            slots,
            change,
            load_confirmation=confirmation,
            limits=tuple(limits),
            timed_candidates=ranked,
        )
    candidates.sort(
        key=lambda item: (-item.reliable_additional_reserve, item.change.affected_slots)
    )
    change = candidates[0].change if candidates else None
    return OrdinaryProposals(
        analysis, scope, slots, change, tuple(candidates), confirmation, tuple(limits)
    )
