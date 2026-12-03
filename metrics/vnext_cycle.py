"""Verify cycle identity from saved assignments and configured calendar intervals."""

from datetime import date

from metrics.training_block import training_block_phase
from models.progression_vnext.context import (
    HistoricalContext,
    HistoricalPhase,
    ScheduledPhase,
    UpcomingContext,
)
from models.progression_vnext.evidence import EvidenceRefs, RecordedExecution
from models.progression_vnext.history import HistoryReason, ReturnBoundary


def _plan_identity(position):
    if (
        position is not None
        and position.plan_id is not None
        and position.plan_created_at is not None
    ):
        return position.plan_id, position.plan_created_at
    return None


def same_planned_position(source: HistoricalContext, upcoming: UpcomingContext) -> bool:
    """Establish position identity for omission and repeated-occurrence relevance."""
    earlier = source.position
    active = upcoming.position
    if source.planned_exercise_id != upcoming.planned_exercise_id or earlier is None:
        return False
    prior_plan, current_plan = _plan_identity(earlier), _plan_identity(active)
    if prior_plan is None or current_plan is None:
        return False
    same_plan_id = earlier.plan_id == active.plan_id
    if same_plan_id and prior_plan != current_plan:
        return False
    return bool(
        (earlier.history_key and earlier.history_key == active.history_key)
        or (
            same_plan_id
            and earlier.version_id is not None
            and earlier.version_id == active.version_id
            and earlier.day_id is not None
            and earlier.day_id == active.day_id
            and earlier.plan_exercise_id is not None
            and earlier.plan_exercise_id == active.plan_exercise_id
        )
    )


def unrelated_assignment(source, upcoming):
    prior, current = _plan_identity(source.position), _plan_identity(upcoming.position)
    if prior is None or current is None:
        return False
    if prior != current:
        return True
    earlier, active = source.position, upcoming.position
    return (
        earlier.version_id is not None
        and earlier.version_id == active.version_id
        and earlier.plan_exercise_id is not None
        and active.plan_exercise_id is not None
        and earlier.plan_exercise_id != active.plan_exercise_id
        and not same_planned_position(source, upcoming)
    )


def unrelated_deload(source, upcoming):
    if unrelated_assignment(source, upcoming):
        return True
    earlier, active = source.position, upcoming.position
    # Distinct known lineages in different workout positions remain distinct
    # across revisions. Different positions alone could be an administrative move.
    return bool(
        _plan_identity(earlier) is not None
        and _plan_identity(active) is not None
        and earlier.history_key
        and active.history_key
        and earlier.history_key != active.history_key
        and earlier.workout_position is not None
        and active.workout_position is not None
        and earlier.workout_position != active.workout_position
    )


def configured_phase(upcoming):
    if upcoming.block is None or _plan_identity(upcoming.position) is None:
        return None
    if upcoming.position.version_id is None or upcoming.position.day_id is None:
        return None
    phase = training_block_phase(upcoming.scheduled_date, upcoming.block)
    return phase if phase.phase == upcoming.phase else None


def source_cycle(event, upcoming):
    source = event.context
    if (
        source.block is None
        or source.scheduled_date is None
        or unrelated_assignment(source, upcoming)
        or not same_planned_position(source, upcoming)
        or source.position.version_id is None
        or source.position.day_id is None
    ):
        return None
    scheduled = training_block_phase(source.scheduled_date, source.block)
    performed = training_block_phase(event.source.performed_on, source.block)
    if source.phase is HistoricalPhase.DELOAD:
        if scheduled.phase == "deload":
            return scheduled
        if performed.phase == "deload":
            return performed
    if (
        source.phase is HistoricalPhase.NORMAL
        and scheduled.phase == performed.phase == "normal"
        and scheduled.cycle_start == performed.cycle_start
    ):
        # Both dates place the assigned ordinary workout in this cycle.
        return performed
    return None


def recorded_cycle_starts(upcoming, observations):
    """Keep earlier verified cycle transitions available to historical safety analysis."""
    starts = set()
    if upcoming.block is not None:
        for item in observations:
            event = item.evidence.event
            if (
                item.ordinary_relevant
                and event.context.phase is HistoricalPhase.NORMAL
                and event.context.block == upcoming.block
                and not any(
                    reason in item.reasons
                    for reason in (
                        HistoryReason.DUPLICATE_CONFLICT,
                        HistoryReason.AMBIGUOUS_OCCURRENCE,
                        HistoryReason.UNATTRIBUTED_OCCURRENCE,
                    )
                )
                and (cycle := source_cycle(event, upcoming)) is not None
                and cycle.cycle > 1
            ):
                starts.add(cycle.cycle_start)
    return starts


def historical_return_boundary(upcoming, observations, policy):
    if upcoming.phase not in (ScheduledPhase.NORMAL, ScheduledPhase.UNCONFIGURED):
        return None
    current = configured_phase(upcoming)
    previous = (
        training_block_phase(date.fromordinal(current.cycle_start.toordinal() - 1), upcoming.block)
        if current is not None and current.cycle > 1
        else None
    )
    reference = previous
    ordinary_from = current.cycle_start if previous is not None else None
    source_before = previous.deload_start if previous is not None else None
    earliest = previous.deload_start if previous is not None else None
    performed, omitted, unverified = [], [], []
    for item in observations:
        event = item.evidence.event
        source = event.source
        if (
            not item.relevant
            or event.context.phase is not HistoricalPhase.DELOAD
            or (upcoming.as_of - source.performed_on).days > policy.history.max_age_days
        ):
            continue
        scheduled = event.context.scheduled_date
        if earliest is not None and max(source.performed_on, scheduled or date.min) < earliest:
            continue
        cycle = source_cycle(event, upcoming)
        if (
            current is None
            or cycle is None
            or event.context.block != upcoming.block
            or HistoryReason.DUPLICATE_CONFLICT in item.reasons
            or HistoryReason.AMBIGUOUS_OCCURRENCE in item.reasons
            or HistoryReason.UNATTRIBUTED_OCCURRENCE in item.reasons
        ):
            unverified.append(source)
            continue
        if cycle.cycle_start not in (
            current.cycle_start,
            previous.cycle_start if previous else None,
        ):
            continue
        if isinstance(event, RecordedExecution) and event.sets:
            performed.append(source)
            if ordinary_from is None or source.performed_on >= ordinary_from:
                # The mixed-phase date remains intact for same-day safety.
                ordinary_from = date.fromordinal(source.performed_on.toordinal() + 1)
                reference = cycle
                source_before = min(source.performed_on, cycle.deload_start)
        else:
            omitted.append(source)
    if ordinary_from is None and not unverified:
        return None
    return ReturnBoundary(
        reference,
        ordinary_from,
        source_before,
        EvidenceRefs(tuple(performed)),
        EvidenceRefs(tuple(omitted)),
        EvidenceRefs(tuple(unverified)),
    )
