"""Independent set-level performance analysis of selected vNext history."""

from dataclasses import replace
from itertools import chain

from metrics.vnext_set_measurement import fits_body_mass_window, measure_set
from models.progression_vnext.assessment import ExerciseAssessment, Restriction, RestrictionScope
from models.progression_vnext.context import HistoricalPhase, ScheduledPhase
from models.progression_vnext.evidence import (
    EvidenceClass,
    EvidenceRefs,
    ExecutionCompleteness,
    RecordedExecution,
)
from models.progression_vnext.history import HistoryReason, HistorySelection
from models.progression_vnext.performance import (
    MeasuredDay,
    MeasuredExecution,
    MeasurementState,
    PerformanceAnalysis,
    SlotDay,
    SlotPerformance,
)

_CONTEXT_BARRIERS = frozenset(
    (
        HistoryReason.EXPIRED,
        HistoryReason.DUPLICATE_CONFLICT,
        HistoryReason.AMBIGUOUS_OCCURRENCE,
        HistoryReason.UNATTRIBUTED_OCCURRENCE,
        HistoryReason.OMISSION,
        HistoryReason.UNKNOWN_PHASE,
        HistoryReason.DELOAD,
        HistoryReason.UNKNOWN_PRESCRIPTION,
        HistoryReason.UNIT_CHANGED,
        HistoryReason.PRESCRIPTION_CHANGED,
        HistoryReason.ORDER_UNKNOWN,
        HistoryReason.ORDER_CHANGED,
    )
)


def measured_set_refs(measurements):
    """Keep distinct execution IDs and the original set sources in input order."""
    sources = tuple(item.assessment.evidence.observation.source for item in measurements)
    return EvidenceRefs(tuple(dict.fromkeys(source.execution for source in sources)), sources)


def _set_limit(code, slot, refs=EvidenceRefs()):
    return Restriction(code, RestrictionScope.SET, refs, slot)


def _exercise_limit(code, refs=EvidenceRefs()):
    return Restriction(code, RestrictionScope.EXERCISE, refs)


def _analyze_days(history):
    for day in history.days:
        relevant = tuple(item for item in day.observations if item.ordinary_relevant)
        if not relevant:
            continue
        sources = tuple(item.evidence.event.source for item in relevant)
        known_order = day.chronological_order_known and len(
            {source.session_id for source in sources}
        ) == len(sources)
        barriers = [
            _exercise_limit(reason.value, EvidenceRefs((item.evidence.event.source,)))
            for item in relevant
            for reason in item.reasons
            if reason in _CONTEXT_BARRIERS
        ]
        if not known_order:
            barriers.append(_exercise_limit("observation_order_unresolved", EvidenceRefs(sources)))
        yield MeasuredDay(
            day,
            tuple(
                MeasuredExecution(
                    item,
                    tuple(
                        measure_set(record, item.evidence.event.context, history.policy)
                        for record in item.evidence.sets
                    ),
                )
                for item in relevant
            ),
            tuple(barriers),
            known_order,
        )


def slot_comparison_problem(item, *, require_body_mass=True):
    """Name the measurement or attribution issue that stops a direct comparison."""
    if item.quantity_state is not MeasurementState.VALID:
        return f"quantity_{item.quantity_state}"
    if item.reserve_state in (MeasurementState.MISSING, MeasurementState.INVALID):
        return f"reserve_{item.reserve_state}"
    if item.setting_state is not MeasurementState.VALID:
        return f"load_setting_{item.setting_state}"
    if item.assessment.evidence.classification is not EvidenceClass.COMPARABLE:
        return "set_evidence_not_comparable"
    if (
        require_body_mass
        and item.loading.load_type != "external"
        and item.loading.body_mass_kg is None
    ):
        return "body_mass_missing"
    return None


def _observed_slot_problem(execution, slot):
    current = execution.slot(slot)
    if current is None:
        code = (
            "required_slot_missing"
            if slot in execution.observation.evidence.missing_slots
            else "working_slot_unresolved"
        )
        return _set_limit(code, slot, execution.refs)
    code = slot_comparison_problem(current)
    return _set_limit(code, slot, measured_set_refs((current,))) if code is not None else None


def slot_settings_problem(reference, measurements, policy):
    """Validate actual settings and the full body-mass spread for one slot."""
    if any(item.setting != reference.setting for item in measurements):
        return "load_setting_changed"
    if reference.loading.load_type != "external" and not fits_body_mass_window(
        reference.loading, tuple(item.loading for item in measurements), policy.load
    ):
        return "body_mass_spread_exceeded"
    return None


def slot_comparison_window(days, slot, policy):
    """Apply the same bounded continuity rules to current and historical endpoints."""
    selected = []
    observations = ()
    stop = None
    for day in reversed(days):
        if day.barriers:
            stop = day.barriers[0]
            break
        if len(observations) + len(day.executions) > policy.history.max_executions:
            stop = _set_limit("analytical_window_limit", slot, day.refs)
            break
        stop = next(
            (
                problem
                for execution in day.executions
                if (problem := _observed_slot_problem(execution, slot)) is not None
            ),
            None,
        )
        if stop is not None:
            break
        current = tuple(execution.slot(slot) for execution in day.executions)
        proposed = (*current, *observations)
        code = slot_settings_problem(proposed[-1], proposed, policy)
        if code is not None:
            stop = _set_limit(code, slot, measured_set_refs(proposed))
            break
        selected.append(SlotDay(day.history.performed_on, current))
        observations = proposed
        if day.history.comparison_boundary is not None:
            stop = _exercise_limit(day.history.comparison_boundary.value, day.refs)
            break
    return tuple(reversed(selected)), stop


def _provisional_source(days, slot, policy):
    """Look across proven missing slots only, preserving all other interruptions."""
    count = 0
    for day in reversed(days):
        count += len(day.executions)
        if day.barriers or count > policy.history.max_executions:
            break
        observed = []
        for execution in day.executions:
            current = execution.slot(slot)
            if current is None:
                if slot not in execution.observation.evidence.missing_slots:
                    return None
            elif slot_comparison_problem(current) is not None:
                return None
            else:
                observed.append(current)
        if observed:
            source = observed[-1]
            if slot_settings_problem(source, tuple(observed), policy) is not None:
                return None
            restriction = _set_limit("provisional_source_only", slot, measured_set_refs((source,)))
            return replace(
                source,
                quantity_history_required=None,
                assessment=replace(
                    source.assessment,
                    eligible_paths=frozenset(),
                    restrictions=(*source.assessment.restrictions, restriction),
                ),
            )
        if day.history.comparison_boundary is not None:
            break
    return None


def _high_rir_sources(latest, window, policy):
    code = "high_rir_verification_required"
    if latest is None or all(item.code != code for item in latest.assessment.restrictions):
        return EvidenceRefs(), None
    current_date = latest.assessment.evidence.observation.source.execution.performed_on
    earlier = tuple(
        day
        for day in window
        if day.performed_on < current_date
        and all(
            item.assessment.evidence.observation.rir <= policy.repetitions.high_rir_threshold
            for item in day.observations
        )
    )
    refs = measured_set_refs(chain.from_iterable(day.observations for day in earlier))
    return refs, len(earlier) >= policy.repetitions.high_rir_corroborating_executions


def _assess_slot(history, days, latest, slot):
    current = latest.slot(slot) if latest is not None else None
    window, stop = slot_comparison_window(days, slot, history.policy)
    corroboration, potential = _high_rir_sources(current, window, history.policy)
    provisional = None
    if (
        latest is not None
        and isinstance(latest.observation.evidence.event, RecordedExecution)
        and slot in latest.observation.evidence.missing_slots
        and any(
            item.assessment.evidence.classification is EvidenceClass.COMPARABLE
            for item in latest.measurements
        )
        and history.context.phase in (ScheduledPhase.NORMAL, ScheduledPhase.UNCONFIGURED)
    ):
        provisional = _provisional_source(days, slot, history.policy)
    restrictions = (
        current.assessment.restrictions
        if current is not None
        else (
            _set_limit(
                "required_slot_missing"
                if latest is not None and slot in latest.observation.evidence.missing_slots
                else "required_slot_unresolved",
                slot,
                days[-1].refs if days else EvidenceRefs(),
            ),
        )
    )
    if current is not None:
        assessment = replace(
            current.assessment,
            window=measured_set_refs(chain.from_iterable(day.observations for day in window)),
        )
        current = replace(current, assessment=assessment)
    return SlotPerformance(
        slot, current, window, stop, provisional, corroboration, potential, restrictions
    )


def _completeness(day, count):
    if day is None or not day.order_known:
        return None, ()
    checks = []
    complete = not day.barriers
    for execution in day.executions:
        evidence = execution.observation.evidence
        if evidence.completeness is not ExecutionCompleteness.COMPLETE:
            complete = False
            checks.append(_exercise_limit("common_load_requires_complete_coverage", execution.refs))
        for slot in range(1, count + 1):
            problem = _observed_slot_problem(execution, slot)
            if problem is not None:
                complete = False
                checks.append(problem)
                continue
            item = execution.slot(slot)
            refs = measured_set_refs((item,))
            if item.nominal_load_kg <= 0:
                checks.append(_set_limit("nonpositive_nominal_load", slot, refs))
            for restriction in item.assessment.restrictions:
                if restriction.code in (
                    "target_reserve_missing",
                    "reserve_below_target",
                    "high_rir_verification_required",
                ):
                    checks.append(restriction)
    return complete, tuple(checks)


def assess_history(history: HistorySelection) -> PerformanceAnalysis:
    """Assess each required slot. Eligibility is local; no confirmations are awarded."""
    days = tuple(_analyze_days(history))
    day = days[-1] if days else None
    latest = day.executions[-1] if day is not None and day.order_known else None
    count = history.context.prescription.set_count
    restrictions = day.barriers if day is not None else (_exercise_limit("no_history"),)
    if history.within_continuation_gap is False:
        dated = next(
            item
            for item in days
            if item.history.performed_on == history.latest_ordinary_execution_date
        )
        refs = EvidenceRefs(
            tuple(
                item.observation.evidence.event.source
                for item in dated.executions
                if isinstance(item.observation.evidence.event, RecordedExecution)
                and item.observation.evidence.event.context.phase
                in (HistoricalPhase.NORMAL, HistoricalPhase.ORDINARY_UNCONFIGURED)
            )
        )
        restrictions = (*restrictions, _exercise_limit("continuation_gap_exceeded", refs))
    slots = tuple(_assess_slot(history, days, latest, slot) for slot in range(1, count + 1))
    complete, load_limits = _completeness(day, count)
    load_limits = (
        *load_limits,
        *(
            item.comparison_stop
            for item in slots
            if not item.comparison_window
            and item.comparison_stop is not None
            and item.comparison_stop.code in ("load_setting_changed", "body_mass_spread_exceeded")
        ),
    )
    measurements = ()
    exercise = None
    if latest is not None:
        by_slot = {item.working_slot: item.latest for item in slots}
        measurements = tuple(
            by_slot.get(item.assessment.evidence.slot.number, item) for item in latest.measurements
        )
        exercise = ExerciseAssessment(
            latest.observation.evidence,
            tuple(item.assessment for item in measurements),
            restrictions=restrictions,
        )
    return PerformanceAnalysis(
        history,
        days,
        day.history if day else None,
        exercise,
        measurements,
        slots,
        complete,
        restrictions,
        load_limits,
    )
