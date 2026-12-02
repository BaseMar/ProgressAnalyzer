"""Pure vNext history selection, independent of deployed recommendations."""

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import replace
from itertools import groupby
from math import isnan

from metrics.vnext_cycle import (
    historical_return_boundary,
    recorded_cycle_starts,
    same_planned_position,
    unrelated_assignment,
)
from metrics.vnext_history_sets import inspect_set_coverage, verified_settings
from models.progression_vnext.context import (
    HistoricalPhase,
    MeasurementUnit,
    UpcomingContext,
)
from models.progression_vnext.evidence import (
    Attribution,
    EvidenceClass,
    ExecutionCompleteness,
    ExecutionEvidence,
    ExerciseOmission,
    RecordedExecution,
    RecordedLoad,
)
from models.progression_vnext.history import (
    HistoryDay,
    HistoryObservation,
    HistoryReason,
    HistorySelection,
)
from models.progression_vnext.policy import VNextPolicy

_ORDINARY = (HistoricalPhase.NORMAL, HistoricalPhase.ORDINARY_UNCONFIGURED)
_ATTRIBUTED = (Attribution.CONFIRMED, Attribution.UNAMBIGUOUS)
_NAN = float("nan")


def _identity(event):
    source = event.source
    if isinstance(event, ExerciseOmission):
        position = event.context.position
        if position is None:
            return None
        locator = position.plan_exercise_id or position.history_key
        return (
            (
                "omission",
                source.session_id,
                position.plan_id,
                position.plan_created_at,
                position.version_id,
                position.day_id,
                locator,
            )
            if locator is not None
            else None
        )
    if source.occurrence_id is not None:
        return ("execution", source.session_id, source.occurrence_id)
    # Without a trusted occurrence ID, a stable set ID can identify the source
    # snapshot. Records without either ID cannot be proven to be duplicates.
    set_ids = tuple(sorted(item.source.set_id for item in event.sets if item.source.set_id))
    return ("sets", source.session_id, set_ids) if set_ids else None


def _representation(event):
    # Identity groups are built first. Repr compares the surviving immutable
    # snapshots for disagreement, including stable representations of NaN.
    return repr(event)


def _wall_time(start):
    return (start.hour, start.minute, start.second, start.microsecond) if start is not None else ()


def _normalize_nan(record):
    """Keep NaN invalid and stable when equivalent snapshots arrive in a different order."""
    measurements = {
        field: _NAN
        for field in ("repetitions", "duration_seconds", "rir")
        if type(value := getattr(record, field)) is float and isnan(value)
    }
    if isinstance(record.load, RecordedLoad):
        load_values = {
            field: _NAN
            for field in ("weight_kg", "body_mass_kg", "assistance_kg")
            if type(value := getattr(record.load, field)) is float and isnan(value)
        }
        if load_values:
            measurements["load"] = replace(record.load, **load_values)
    return replace(record, **measurements) if measurements else record


def _in_scope(event, upcoming):
    if isinstance(event, ExerciseOmission):
        return same_planned_position(event.context, upcoming)
    return event.source.actual_exercise_id == upcoming.actual_exercise_id


def _canonical_candidates(upcoming, candidates):
    grouped = defaultdict(dict)
    retained = []
    for event in candidates:
        source = event.source
        if source.performed_on > upcoming.as_of:
            continue
        if isinstance(event, RecordedExecution):
            event = replace(
                event,
                sets=tuple(
                    sorted(
                        (_normalize_nan(item) for item in event.sets),
                        key=lambda item: (
                            item.source.recorded_ordinal or 0,
                            item.source.set_id or 0,
                            repr(item),
                        ),
                    )
                ),
            )
        identity = _identity(event)
        if identity is None:
            if _in_scope(event, upcoming):
                retained.append((event, False))
        else:
            grouped[identity][_representation(event)] = event
    retained.extend(
        (event, len(variants) > 1)
        for variants in grouped.values()
        if any(_in_scope(event, upcoming) for event in variants.values())
        for event in variants.values()
    )
    return sorted(
        retained,
        key=lambda pair: (
            pair[0].source.performed_on,
            pair[0].source.start_time is None,
            _wall_time(pair[0].source.start_time),
            pair[0].source.session_id,
            pair[0].source.occurrence_id or 0,
            _representation(pair[0]),
        ),
    )


def _occurrence_roles(candidates, upcoming):
    """Resolve the scope of repeated exercises without merging occurrences."""
    by_session = defaultdict(list)
    for index, (event, conflict) in enumerate(candidates):
        if isinstance(event, RecordedExecution):
            by_session[event.source.session_id].append((index, event, conflict))
    roles = {}
    for records in by_session.values():
        if len(records) == 1:
            continue
        exact = [
            index
            for index, event, conflict in records
            if not conflict
            and event.attribution in _ATTRIBUTED
            and same_planned_position(event.context, upcoming)
        ]
        if len(exact) != 1:
            roles.update((index, HistoryReason.AMBIGUOUS_OCCURRENCE) for index, _, _ in records)
            continue
        for index, event, conflict in records:
            if index != exact[0] and not conflict:
                roles[index] = (
                    HistoryReason.OTHER_OCCURRENCE
                    if event.attribution in _ATTRIBUTED and event.context.position is not None
                    else HistoryReason.AMBIGUOUS_OCCURRENCE
                )
    return roles


def _context_reasons(event, upcoming):
    source = event.context
    if source.phase is HistoricalPhase.UNKNOWN:
        yield HistoryReason.UNKNOWN_PHASE
    elif source.phase is HistoricalPhase.DELOAD:
        yield HistoryReason.DELOAD
    if event.attribution is Attribution.AMBIGUOUS:
        yield HistoryReason.AMBIGUOUS_OCCURRENCE
    elif event.attribution not in _ATTRIBUTED:
        yield HistoryReason.UNATTRIBUTED_OCCURRENCE
    if source.prescription is None:
        yield HistoryReason.UNKNOWN_PRESCRIPTION
    elif source.prescription.unit is not upcoming.prescription.unit:
        yield HistoryReason.UNIT_CHANGED
    elif source.prescription != upcoming.prescription:
        yield HistoryReason.PRESCRIPTION_CHANGED
    position = source.position
    active = upcoming.position
    if (
        position is None
        or position.exercise_position is None
        or active.exercise_position is None
        or position.preceding_exercise_ids is None
        or active.preceding_exercise_ids is None
    ):
        yield HistoryReason.ORDER_UNKNOWN
    elif (
        position.exercise_position != active.exercise_position
        or position.preceding_exercise_ids != active.preceding_exercise_ids
    ):
        yield HistoryReason.ORDER_CHANGED


def _classify(event, conflict, role, upcoming, policy):
    reasons = []
    if conflict:
        reasons.append(HistoryReason.DUPLICATE_CONFLICT)
    if role is not None:
        reasons.append(role)
    if event.context.phase is HistoricalPhase.DELOAD and unrelated_assignment(
        event.context, upcoming
    ):
        reasons.append(HistoryReason.UNRELATED_DELOAD)
    if (upcoming.as_of - event.source.performed_on).days > policy.history.max_age_days:
        reasons.append(HistoryReason.EXPIRED)
    if isinstance(event, ExerciseOmission):
        reason = (
            HistoryReason.AMBIGUOUS_OCCURRENCE
            if event.attribution is Attribution.AMBIGUOUS
            else HistoryReason.OMISSION
        )
        return HistoryObservation(
            ExecutionEvidence(
                event,
                EvidenceClass.EXCLUDED,
                ExecutionCompleteness.UNKNOWN
                if event.attribution is Attribution.AMBIGUOUS
                else ExecutionCompleteness.INCOMPLETE,
                reason_code=reason.value,
            ),
            (reason, *reasons),
        )
    reasons.extend(reason for reason in _context_reasons(event, upcoming) if reason not in reasons)
    coverage = inspect_set_coverage(event, context_comparable=not reasons)
    classification = EvidenceClass.REFERENCE_ONLY
    if (
        conflict
        or HistoryReason.AMBIGUOUS_OCCURRENCE in reasons
        or (
            coverage.evidence
            and all(item.classification is EvidenceClass.EXCLUDED for item in coverage.evidence)
            and HistoryReason.SET_INVALID in coverage.reasons
        )
    ):
        classification = EvidenceClass.EXCLUDED
    elif not reasons and any(
        item.classification is EvidenceClass.COMPARABLE for item in coverage.evidence
    ):
        classification = EvidenceClass.COMPARABLE
    reasons.extend(coverage.reasons)
    prescription = event.context.prescription
    if (
        prescription is not None
        and prescription.unit is MeasurementUnit.REPS
        and prescription.target_rir is None
        and HistoryReason.RESERVE_UNKNOWN not in reasons
    ):
        reasons.append(HistoryReason.RESERVE_UNKNOWN)
    return HistoryObservation(
        ExecutionEvidence(
            event,
            classification,
            coverage.completeness,
            coverage.evidence,
            coverage.missing_slots,
            reasons[0].value if reasons else None,
        ),
        tuple(reasons),
    )


def _relevant(observations):
    return tuple(item for item in observations if item.ordinary_relevant)


def _load_conflict(observations):
    settings = {}
    for item in observations:
        for slot, setting in verified_settings(item.evidence).items():
            if settings.setdefault(slot, setting) != setting:
                return True
    return False


def _days(observations, policy, reset_dates):
    days = []
    previous_date = None
    previous_relevant = ()
    pending_resets = deque(sorted(reset_dates))
    for day, items in groupby(
        observations, key=lambda item: item.evidence.event.source.performed_on
    ):
        items = tuple(items)
        relevant = _relevant(items)
        starts = defaultdict(set)
        for item in relevant:
            source = item.evidence.event.source
            starts[source.session_id].add(_wall_time(source.start_time))
        times = {next(iter(values)) for values in starts.values() if len(values) == 1}
        known = len(starts) <= 1 or (() not in times and len(times) == len(starts))
        gap = (day - previous_date).days if relevant and previous_date is not None else None
        boundaries = []
        if relevant and pending_resets and day >= pending_resets[0]:
            boundaries.append(HistoryReason.DELOAD_RESET)
            while pending_resets and day >= pending_resets[0]:
                pending_resets.popleft()
        if not known:
            boundaries.append(HistoryReason.SAME_DAY_ORDER_UNKNOWN)
        if gap is not None and gap > policy.history.max_consecutive_gap_days:
            boundaries.append(HistoryReason.CONSECUTIVE_GAP)
        if relevant and _load_conflict((*previous_relevant, *relevant)):
            boundaries.append(HistoryReason.LOAD_CHANGED)
        days.append(HistoryDay(day, items, gap, known, tuple(boundaries)))
        if relevant:
            previous_date, previous_relevant = day, relevant
    return tuple(days)


def _ordinary_window(days, max_executions):
    window = []
    count = 0
    for day in reversed(days):
        relevant = _relevant(day.observations)
        if not relevant:
            continue
        if any(item.evidence.classification is not EvidenceClass.COMPARABLE for item in relevant):
            break
        count += len(relevant)
        if count > max_executions:
            break
        window.append(day)
        if not day.chronological_order_known or day.comparison_boundary is not None:
            break
    return tuple(reversed(window))


def _confirmation_dates(window):
    dates = []
    for day in reversed(window):
        relevant = _relevant(day.observations)
        if (
            not day.chronological_order_known
            or any(
                item.reasons or item.evidence.completeness is not ExecutionCompleteness.COMPLETE
                for item in relevant
            )
            or _load_conflict(relevant)
        ):
            break
        dates.append(day.performed_on)
        if HistoryReason.LOAD_CHANGED in day.boundaries:
            break
    return tuple(reversed(dates))


def select_history(
    upcoming: UpcomingContext,
    candidates: Iterable[RecordedExecution | ExerciseOmission],
    *,
    policy: VNextPolicy = VNextPolicy(),
) -> HistorySelection:
    """Select an ordinary context window and structural confirmation dates.

    Every relevant same-day observation remains available. A date represents
    at most one possible confirmation; no performance outcome is decided here.
    """
    ordered = _canonical_candidates(upcoming, candidates)
    roles = _occurrence_roles(ordered, upcoming)
    observations = tuple(
        _classify(event, conflict, roles.get(index), upcoming, policy)
        for index, (event, conflict) in enumerate(ordered)
    )
    boundary = historical_return_boundary(upcoming, observations, policy)
    resets = recorded_cycle_starts(upcoming, observations)
    if boundary is not None and boundary.ordinary_from is not None:
        resets.add(boundary.ordinary_from)
    days = _days(observations, policy, resets)
    window = _ordinary_window(days, policy.history.max_executions)
    latest = next(
        (
            day.performed_on
            for day in reversed(days)
            if any(
                isinstance(item.evidence.event, RecordedExecution)
                and item.evidence.event.context.phase in _ORDINARY
                for item in _relevant(day.observations)
            )
        ),
        None,
    )
    return HistorySelection(
        upcoming,
        policy,
        days,
        window,
        _confirmation_dates(window),
        latest,
        (upcoming.scheduled_date - latest).days if latest is not None else None,
        boundary,
    )
