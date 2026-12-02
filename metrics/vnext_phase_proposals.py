"""Read-only deload and first-return proposals from complete recorded workouts."""

from dataclasses import replace
from datetime import timedelta
from fractions import Fraction
from math import ceil, floor

from metrics.vnext_cycle import configured_phase, source_cycle, unrelated_assignment
from metrics.vnext_performance import measured_set_refs, slot_comparison_problem
from metrics.vnext_proposal_evidence import (
    combine_refs,
    representable_setting,
    required_measurements,
    setting_available,
)
from models.progression_vnext.context import HistoricalPhase, MeasurementUnit, ScheduledPhase
from models.progression_vnext.evidence import EvidenceRefs, ExecutionCompleteness, ExerciseOmission
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.history_assessment import HistoryAnalysis
from models.progression_vnext.phase_proposal import (
    DeloadReserveOverride,
    PhaseProposalKind,
    PhaseProposals,
    PhaseSetProposal,
    ReductionDimension,
)
from models.progression_vnext.proposal import ProposalLimit, ProposedSet
from models.progression_vnext.recommendation import Action, ReserveBand, TargetStatus

_SEVERE = frozenset(("unresolved_severe_regression", "severe_history_needs_baseline_review"))
_CRITICAL = frozenset(
    (
        HistoryReason.DUPLICATE_CONFLICT,
        HistoryReason.AMBIGUOUS_OCCURRENCE,
        HistoryReason.UNATTRIBUTED_OCCURRENCE,
    )
)
_ADAPTATION = frozenset(
    (
        HistoryReason.UNIT_CHANGED,
        HistoryReason.PRESCRIPTION_CHANGED,
        HistoryReason.ORDER_CHANGED,
    )
)


def _ordinary_candidates(day, context):
    return tuple(
        execution
        for execution in day.executions
        if execution.observation.evidence.event.context.phase is not HistoricalPhase.DELOAD
        and not unrelated_assignment(execution.observation.evidence.event.context, context)
    )


def _ordinary_source(performance, cycle, through):
    """Keep the latest possible source, including unknown or failed evidence."""
    for day in reversed(performance.measured_days):
        if day.history.performed_on < cycle.cycle_start:
            break
        if day.history.performed_on > through:
            continue
        candidates = _ordinary_candidates(day, performance.history.context)
        if candidates:
            if not day.order_known:
                return None, combine_refs(*(item.refs for item in candidates))
            return candidates[-1], EvidenceRefs()
    return None, EvidenceRefs()


def _same_cycle(event, context, cycle):
    assigned = source_cycle(event, context)
    return (
        assigned is not None
        and event.context.block == context.block
        and assigned.cycle_start == cycle.cycle_start
    )


def _fresh_baseline(analysis, phase, boundary):
    performance = analysis.performance
    context = performance.history.context
    attempted = EvidenceRefs()
    recovery_date = max(
        (
            source.performed_on
            for slot in analysis.slots
            for source in slot.severe.recovery.executions
        ),
        default=boundary.ordinary_from,
    )
    for day in performance.measured_days:
        if day.history.performed_on < boundary.ordinary_from:
            continue
        candidates = _ordinary_candidates(day, context)
        if not candidates:
            continue
        attempted = combine_refs(attempted, *(item.refs for item in candidates))
        if day.barriers or day.history.performed_on < recovery_date:
            continue
        records = tuple(
            required_measurements(item, context.prescription.set_count, require_body_mass=False)
            for item in candidates
            if _same_cycle(item.observation.evidence.event, context, phase)
        )
        if len(records) == len(candidates) and all(
            group and all(item.minimum_attained is True for item in group) for group in records
        ):
            return measured_set_refs(item for group in records for item in group), attempted
    return EvidenceRefs(), attempted


def _intervening_ordinary_evidence(performance, phase, boundary):
    """Keep ambiguous records between the reference interval and ordinary return visible."""
    context = performance.history.context
    return combine_refs(
        *(
            item.refs
            for day in performance.measured_days
            if boundary.source_before <= day.history.performed_on < boundary.ordinary_from
            for item in _ordinary_candidates(day, context)
            if boundary.reference_cycle.cycle_start == phase.cycle_start
            or not _same_cycle(item.observation.evidence.event, context, phase)
        )
    )


def _source_problem(execution, context, cycle):
    event = execution.observation.evidence.event
    reasons = execution.observation.reasons
    critical = next((reason.value for reason in reasons if reason in _CRITICAL), None)
    if critical is not None:
        return critical
    if isinstance(event, ExerciseOmission):
        return "latest_ordinary_source_omitted"
    if event.context.phase is HistoricalPhase.UNKNOWN:
        return "ordinary_source_phase_unverified"
    if not _same_cycle(event, context, cycle):
        return "ordinary_source_cycle_unverified"
    if any(reason in _ADAPTATION for reason in reasons):
        return "ordinary_source_adaptation_required"
    if event.context.prescription is None or HistoryReason.ORDER_UNKNOWN in reasons:
        return "ordinary_source_context_unverified"
    return None


def _reserve(context, policy, override):
    ordinary = context.prescription.target_rir
    if context.prescription.unit is MeasurementUnit.SECONDS:
        return None, None, None
    if ordinary is None:
        return None, None, "ordinary_reserve_unknown"
    if override is not None:
        if override.band.minimum < ordinary:
            return None, None, "deload_reserve_below_ordinary"
        return override.band, override.source, None
    if ordinary >= 4 or ordinary > policy.min_rir:
        return None, None, "explicit_deload_reserve_required"
    return ReserveBand(policy.min_rir, policy.max_rir), "default_deload_policy", None


def _setting_problem(load, equipment):
    if not setting_available(load.external_weight_kg, equipment.available_weights_kg):
        return "phase_source_weight_unavailable"
    if load.load_type == "assisted_bodyweight" and not setting_available(
        load.assistance_kg, equipment.available_assistance_kg
    ):
        return "phase_source_assistance_unavailable"
    return None


def _external_deload(weight, equipment, minimum, maximum):
    if equipment.weight_increment_kg is None:
        return None, None, "deload_weight_step_missing"
    current = Fraction(str(weight))
    if current <= 0:
        return None, None, "deload_weight_reduction_infeasible"
    step = Fraction(str(equipment.weight_increment_kg))
    first = ceil(current * minimum / step)
    if equipment.available_weights_kg is None:
        target = current - first * step
    else:
        target = max(
            (
                Fraction(str(value))
                for value in equipment.available_weights_kg
                if 0 < (candidate := Fraction(str(value))) < current
                and (steps := (current - candidate) / step).denominator == 1
                and first <= steps <= current * maximum / step
            ),
            default=Fraction(0),
        )
    drop = (current - target) / current
    kg = representable_setting(target)
    if target <= 0 or kg is None or not minimum <= drop <= maximum:
        return None, None, "deload_weight_reduction_infeasible"
    return kg, drop, None


def _phase_set(item, context, policy, kind):
    prescription = context.prescription
    limitation = slot_comparison_problem(item, require_body_mass=False)
    if limitation is not None:
        return None, limitation
    if item.quantity <= 0:
        return None, "phase_source_quantity_nonpositive"
    loading = item.loading
    problem = _setting_problem(loading, context.equipment)
    if problem is not None:
        return None, problem
    loading = replace(loading, body_mass_kg=None)
    quantity = min(item.quantity, prescription.target_max)
    dimension = drop = None
    if kind is PhaseProposalKind.DELOAD:
        minimum, maximum = Fraction(str(policy.min_reduction)), Fraction(str(policy.max_reduction))
        if prescription.unit is MeasurementUnit.REPS and loading.load_type == "external":
            weight, drop, problem = _external_deload(
                loading.external_weight_kg, context.equipment, minimum, maximum
            )
            if problem is not None:
                return None, problem
            loading = replace(loading, external_weight_kg=weight)
            dimension = ReductionDimension.WEIGHT
        else:
            quantity = min(quantity, floor(item.quantity * (1 - minimum)))
            drop = Fraction(item.quantity - quantity, item.quantity)
            if quantity <= 0 or not minimum <= drop <= maximum:
                return None, "deload_quantity_reduction_infeasible"
            dimension = (
                ReductionDimension.TIME
                if prescription.unit is MeasurementUnit.SECONDS
                else ReductionDimension.REPS
            )
    target = ProposedSet(
        item.assessment.evidence.slot.number,
        quantity,
        loading,
        prescription.target_rir if kind is PhaseProposalKind.RETURN else None,
        TargetStatus.ESTABLISHED if kind is PhaseProposalKind.DELOAD else TargetStatus.PROVISIONAL,
        "supported_deload_source"
        if kind is PhaseProposalKind.DELOAD
        else "first_ordinary_baseline",
        measured_set_refs((item,)),
    )
    return PhaseSetProposal(target, dimension, drop), None


def propose_phase_progression(
    analysis: HistoryAnalysis,
    *,
    reserve_override: DeloadReserveOverride | None = None,
) -> PhaseProposals:
    """Produce deload or first-return targets, or give evidence for withholding them."""
    if reserve_override is not None and not isinstance(reserve_override, DeloadReserveOverride):
        raise ValueError("Invalid explicit deload reserve input")
    performance = analysis.performance
    history = performance.history
    context, policy, boundary = history.context, history.policy, history.return_boundary
    phase = configured_phase(context)
    kind = (
        PhaseProposalKind.DELOAD
        if context.phase is ScheduledPhase.DELOAD
        else PhaseProposalKind.RETURN
        if boundary is not None
        else PhaseProposalKind.NONE
    )
    result = PhaseProposals(analysis, kind, phase, boundary)
    if kind is PhaseProposalKind.NONE:
        if context.block is not None and phase is None:
            return replace(
                result, limits=(ProposalLimit(None, "upcoming_phase_context_unverified"),)
            )
        return result
    action = Action.DELOAD if kind is PhaseProposalKind.DELOAD else Action.ESTABLISH_BASELINE
    limits = [
        ProposalLimit(action, restriction.code, restriction.evidence)
        for restriction in analysis.restrictions
        if restriction.code in _SEVERE
    ]

    def stop(code, refs=EvidenceRefs()):
        return replace(result, limits=(*limits, ProposalLimit(action, code, refs)))

    if phase is None:
        return stop(
            "upcoming_phase_context_unverified",
            boundary.unverified_deloads if boundary is not None else EvidenceRefs(),
        )
    if kind is PhaseProposalKind.DELOAD:
        cycle, through = phase, context.as_of
    else:
        if boundary.unverified_deloads.executions:
            return stop("deload_boundary_unverified", boundary.unverified_deloads)
        fresh, attempts = _fresh_baseline(analysis, phase, boundary)
        if fresh.executions and not limits:
            return replace(result, fresh_baseline=fresh)
        if attempts.executions:
            return stop("ordinary_return_baseline_unestablished", attempts)
        intervening = _intervening_ordinary_evidence(performance, phase, boundary)
        if intervening.executions:
            return stop("ordinary_source_boundary_unverified", intervening)
        cycle, through = boundary.reference_cycle, boundary.source_before - timedelta(days=1)

    source, unresolved_order = _ordinary_source(performance, cycle, through)
    if source is None:
        return stop(
            "ordinary_source_order_unresolved"
            if unresolved_order.executions
            else "no_ordinary_source_in_cycle",
            unresolved_order,
        )
    event = source.observation.evidence.event
    age = (context.as_of - event.source.performed_on).days
    gap = (context.scheduled_date - event.source.performed_on).days
    result = replace(
        result,
        source=source,
        source_cycle=source_cycle(event, context),
        source_age_days=age,
        source_continuation_gap_days=gap,
    )
    if age > policy.history.max_age_days:
        return stop("ordinary_source_expired", source.refs)
    if gap > policy.history.max_continuation_gap_days:
        return stop("ordinary_source_continuation_gap_exceeded", source.refs)
    problem = _source_problem(source, context, cycle)
    if problem is not None:
        return stop(problem, source.refs)
    if limits:
        return replace(result, limits=tuple(limits))
    reserve = reserve_source = None
    if kind is PhaseProposalKind.DELOAD:
        reserve, reserve_source, problem = _reserve(context, policy.deload, reserve_override)
        if problem is not None:
            return stop(problem, source.refs)
    elif (
        context.prescription.unit is MeasurementUnit.REPS
        and context.prescription.target_rir is None
    ):
        return stop("ordinary_reserve_unknown", source.refs)

    if source.observation.evidence.completeness is not ExecutionCompleteness.COMPLETE:
        return stop("phase_source_incomplete", source.refs)
    targets = []
    for number in range(1, context.prescription.set_count + 1):
        item = source.slot(number)
        if item is None:
            limits.append(
                ProposalLimit(action, "phase_source_slot_unresolved", source.refs, number)
            )
            continue
        target, problem = _phase_set(item, context, policy.deload, kind)
        if problem is not None:
            limits.append(ProposalLimit(action, problem, measured_set_refs((item,)), number))
        else:
            targets.append(target)
    if limits:
        return replace(result, limits=tuple(limits))
    return replace(result, targets=tuple(targets), reserve=reserve, reserve_source=reserve_source)
