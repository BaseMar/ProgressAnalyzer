from dataclasses import replace
from datetime import date, datetime, time, timedelta
from math import isnan

import pytest

from metrics.vnext_history import select_history
from models.progression_vnext.context import (
    ExercisePosition,
    HistoricalContext,
    HistoricalPhase,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
    UpcomingContext,
)
from models.progression_vnext.evidence import (
    Attribution,
    EvidenceClass,
    ExecutionCompleteness,
    ExecutionSource,
    ExerciseOmission,
    RecordedExecution,
    RecordedLoad,
    RecordedSet,
    SetSource,
    WorkingSlot,
)
from models.progression_vnext.history import HistoryReason
from models.set_load import SetLoad

AS_OF = date(2026, 11, 20)
POSITION = ExercisePosition(
    plan_id=1,
    plan_created_at=datetime(2026, 1, 1),
    version_id=2,
    day_id=3,
    workout_position=1,
    plan_exercise_id=4,
    exercise_position=1,
    history_key="established-position",
    preceding_exercise_ids=(),
)
PRESCRIPTION = Prescription(2, 8, 12, target_rir=2)
UPCOMING = UpcomingContext(11, 11, POSITION, PRESCRIPTION, ScheduledPhase.NORMAL, AS_OF, AS_OF)
CONTEXT = HistoricalContext(HistoricalPhase.NORMAL, 11, POSITION, PRESCRIPTION)


def execution(
    session, age=0, *, context=CONTEXT, start=None, actual=11, occurrence=None, weight=60
):
    source = ExecutionSource(
        session, AS_OF - timedelta(days=age), actual, occurrence or session, start
    )
    sets = tuple(
        RecordedSet(
            SetSource(source, source.occurrence_id * 10 + slot, slot),
            10,
            rir=2,
            is_warmup=False,
            load=SetLoad("external", weight),
        )
        for slot in (1, 2)
    )
    return RecordedExecution(source, sets, context, Attribution.CONFIRMED)


def omission(session, age=0, context=CONTEXT):
    return ExerciseOmission(ExecutionSource(session, AS_OF - timedelta(days=age)), context)


def item(result, day=-1):
    return result.days[day].observations[0]


@pytest.mark.parametrize("count,selected", [(0, 0), (1, 1), (5, 5), (7, 5)])
def test_window_counts_and_reordered_candidates(count, selected):
    candidates = tuple(execution(i + 1, count - i) for i in range(count))
    result = select_history(UPCOMING, candidates)
    assert result == select_history(UPCOMING, reversed(candidates))
    assert len(result.days) == count
    assert len(result.ordinary_window) == selected
    assert len(result.confirmation_candidate_dates) == selected


def test_age_boundary_and_future_cutoff_are_independent_from_scheduled_date():
    old, boundary, future = execution(1, 57), execution(2, 56), execution(3, -1)
    result = select_history(
        replace(UPCOMING, scheduled_date=AS_OF + timedelta(days=3)), (old, future, boundary)
    )
    assert len(result.days) == 2
    assert HistoryReason.EXPIRED in item(result, 0).reasons
    assert item(result, 0).evidence.classification is EvidenceClass.REFERENCE_ONLY
    assert result.ordinary_window == (result.days[1],)
    assert result.continuation_gap_days == 59
    assert result.within_continuation_gap is False


@pytest.mark.parametrize("gap", [21, 22])
def test_adjacent_gaps_and_continuation_gaps_use_distinct_anchors(gap):
    result = select_history(
        replace(UPCOMING, scheduled_date=AS_OF + timedelta(days=gap - 1)),
        (execution(1, gap + 1), execution(2, 1)),
    )
    assert len(result.ordinary_window) == (2 if gap == 21 else 1)
    assert result.days[-1].gap_days == gap
    assert result.continuation_gap_days == gap
    assert result.within_continuation_gap is (gap == 21)
    assert (HistoryReason.CONSECUTIVE_GAP in result.days[-1].boundaries) is (gap == 22)


def test_gap_anchor_uses_incomplete_latest_ordinary_execution():
    latest = execution(2, 1)
    result = select_history(UPCOMING, (execution(1, 24), replace(latest, sets=latest.sets[:1])))
    assert result.latest_ordinary_execution_date == latest.source.performed_on
    assert result.continuation_gap_days == 1
    assert result.confirmation_candidate_dates == ()


def test_known_start_times_preserve_all_distinct_sessions_and_count_date_once():
    earlier = execution(1, 2)
    morning = execution(3, 1, start=time(9))
    late = execution(2, 1, start=time(17))
    late = replace(late, sets=tuple(replace(s, repetitions=8) for s in late.sets))
    result = select_history(UPCOMING, (late, earlier, morning))
    assert [row.evidence.event.source.session_id for row in result.days[-1].observations] == [3, 2]
    assert result.days[-1].observations[-1].evidence.event.sets[-1].repetitions == 8
    assert result.days[-1].chronological_order_known
    assert len(result.confirmation_candidate_dates) == 2
    assert sum(len(day.observations) for day in result.ordinary_window) == 3


@pytest.mark.parametrize("second_time", [None, time(9)])
def test_unknown_or_tied_times_are_not_chronology(second_time):
    result = select_history(
        UPCOMING, (execution(2, 1, start=second_time), execution(1, 1, start=time(9)))
    )
    assert len(result.days[0].observations) == 2
    assert not result.days[0].chronological_order_known
    assert HistoryReason.SAME_DAY_ORDER_UNKNOWN in result.days[0].boundaries
    assert result.confirmation_candidate_dates == ()


def test_same_day_group_is_indivisible_at_the_five_execution_limit():
    first_day = [execution(i, 3, start=time(8 + i)) for i in (1, 2)]
    last_days = [execution(3 + i, 2 - i) for i in range(3)]
    result = select_history(UPCOMING, (*first_day, *last_days))
    assert len(result.ordinary_window) == 4
    over = select_history(UPCOMING, (*first_day, execution(6, 3, start=time(19)), *last_days))
    assert len(over.days[0].observations) == 3
    assert len(over.ordinary_window) == 3


def test_same_day_incompatible_observation_breaks_continuity():
    wrong = replace(CONTEXT, prescription=replace(PRESCRIPTION, target_min=7))
    events = (
        execution(1, 3),
        execution(2, 2, start=time(9), context=wrong),
        execution(3, 2, start=time(17)),
        execution(4, 1),
    )
    result = select_history(UPCOMING, events)
    assert len(result.days[1].observations) == 2
    assert result.ordinary_window == (result.days[-1],)
    assert result.confirmation_candidate_dates == (AS_OF - timedelta(days=1),)


def test_identity_based_deduplication_preserves_nan_boolean_and_conflicts():
    raw = execution(1)

    def malformed(first):
        return replace(
            raw, sets=(replace(raw.sets[0], rir=float("nan"), repetitions=first), raw.sets[1])
        )

    one, two = malformed(True), malformed(True)
    result = select_history(UPCOMING, (one, two))
    assert result == select_history(UPCOMING, (two, one))
    assert len(result.days[0].observations) == 1
    observed = item(result).evidence.event.sets[0]
    assert isnan(observed.rir) and observed.repetitions is True
    assert HistoryReason.SET_INVALID in item(result).reasons
    conflicting = select_history(UPCOMING, (one, malformed(1)))
    assert len(conflicting.days[0].observations) == 2
    assert all(
        HistoryReason.DUPLICATE_CONFLICT in row.reasons for row in conflicting.days[0].observations
    )
    assert conflicting.ordinary_window == ()


def test_duplicate_ids_with_conflicting_occurrence_identity_cannot_supply_history():
    candidates = [execution(1, actual=11), execution(1, actual=12)]
    result = select_history(UPCOMING, candidates)
    assert len(result.days[0].observations) == 2
    assert result == select_history(UPCOMING, candidates[::-1])
    assert result.confirmation_candidate_dates == ()


def test_actual_exercise_ids_not_planned_ids_control_separate_histories():
    replacement = replace(UPCOMING, actual_exercise_id=22)
    result = select_history(replacement, (execution(1, actual=11), execution(2, actual=22)))
    assert item(result).evidence.event.source.actual_exercise_id == 22
    assert item(result).evidence.event.context.planned_exercise_id == 11
    assert len(result.confirmation_candidate_dates) == 1


def test_explicit_repeated_position_is_independent_and_unassigned_repeat_is_a_barrier():
    selected = execution(1, occurrence=1)
    other_position = replace(POSITION, plan_exercise_id=5, history_key="other", exercise_position=2)
    other = execution(1, occurrence=2, context=replace(CONTEXT, position=other_position))
    result = select_history(UPCOMING, (selected, other))
    assert len(result.days[0].observations) == 2
    assert result.confirmation_candidate_dates == (AS_OF,)
    assert HistoryReason.OTHER_OCCURRENCE in result.days[0].observations[1].reasons
    unknown = replace(other, attribution=Attribution.UNKNOWN, context=HistoricalContext())
    unresolved = select_history(UPCOMING, (selected, unknown))
    assert not unresolved.confirmation_candidate_dates
    assert HistoryReason.AMBIGUOUS_OCCURRENCE in unresolved.days[0].observations[1].reasons


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({"workout_position": 3, "day_id": 88, "plan_id": 2}, None),
        ({"exercise_position": 2}, HistoryReason.ORDER_CHANGED),
        ({"preceding_exercise_ids": (7,)}, HistoryReason.ORDER_CHANGED),
        ({"preceding_exercise_ids": None}, HistoryReason.ORDER_UNKNOWN),
    ],
)
def test_administrative_and_material_context_changes(changes, expected):
    context = replace(CONTEXT, position=replace(POSITION, **changes))
    observation = item(select_history(UPCOMING, (execution(1, context=context),)))
    assert observation.reasons == (() if expected is None else (expected,))


@pytest.mark.parametrize(
    "changed,reason",
    [
        (Prescription(3, 8, 12, target_rir=2), HistoryReason.PRESCRIPTION_CHANGED),
        (Prescription(2, 6, 8, target_rir=2), HistoryReason.PRESCRIPTION_CHANGED),
        (Prescription(2, 8, 12, target_rir=3), HistoryReason.PRESCRIPTION_CHANGED),
        (Prescription(2, 20, 40, MeasurementUnit.SECONDS), HistoryReason.UNIT_CHANGED),
        (None, HistoryReason.UNKNOWN_PRESCRIPTION),
    ],
)
def test_a_b_a_cannot_skip_changed_or_unknown_prescription(changed, reason):
    middle = execution(2, 2, context=replace(CONTEXT, prescription=changed))
    if reason is HistoryReason.UNIT_CHANGED:
        middle = replace(
            middle,
            sets=tuple(
                replace(record, repetitions=0, duration_seconds=30, rir=None)
                for record in middle.sets
            ),
        )
    result = select_history(UPCOMING, (execution(1, 3), middle, execution(3, 1)))
    assert result.ordinary_window == (result.days[-1],)
    assert reason in item(result, 1).reasons
    assert item(result, 1).evidence.classification is EvidenceClass.REFERENCE_ONLY
    assert item(result, 1).evidence.event.context.prescription == changed


def test_deload_and_unknown_phase_remain_visible_and_stop_ordinary_continuity():
    deload = execution(2, 5, context=replace(CONTEXT, phase=HistoricalPhase.DELOAD))
    ordinary = execution(
        3, 2, context=replace(CONTEXT, phase=HistoricalPhase.ORDINARY_UNCONFIGURED)
    )
    unknown = execution(4, 1, context=replace(CONTEXT, phase=HistoricalPhase.UNKNOWN))
    result = select_history(UPCOMING, (execution(1, 8), deload, ordinary))
    assert result.ordinary_window == (result.days[-1],)
    assert result.deload_observations[0].evidence.event == deload
    blocked = select_history(UPCOMING, (deload, ordinary, unknown))
    assert blocked.ordinary_window == ()
    assert HistoryReason.UNKNOWN_PHASE in item(blocked).reasons


def test_only_established_relevant_omissions_are_barriers():
    unrelated = replace(CONTEXT, position=replace(POSITION, plan_id=2, history_key="unrelated"))
    recycled = replace(CONTEXT, position=replace(POSITION, plan_created_at=datetime(2026, 2, 1)))
    shared = replace(CONTEXT, position=replace(POSITION, plan_id=2))
    ordinary = [execution(1, 3), execution(5)]
    result = select_history(
        UPCOMING, (*ordinary, omission(2, 2, unrelated), omission(3, 1, recycled))
    )
    assert len(result.ordinary_window) == 2
    interrupted = select_history(UPCOMING, (*ordinary, omission(4, 1, shared)))
    assert len(interrupted.ordinary_window) == 1
    assert HistoryReason.OMISSION in item(interrupted, 1).reasons
    assert item(interrupted, 1).evidence.sets == ()


def test_known_load_changes_bound_structural_confirmation_without_losing_context():
    result = select_history(
        UPCOMING, (execution(1, 3), execution(2, 2, weight=62.5), execution(3, 1))
    )
    assert len(result.ordinary_window) == 3
    assert HistoryReason.LOAD_CHANGED in result.days[-1].boundaries
    assert result.confirmation_candidate_dates == (AS_OF - timedelta(days=1),)


def test_bodyweight_snapshots_preserve_settings_and_defer_mass_compatibility():
    def assisted(event, added, assistance):
        return replace(
            event,
            sets=tuple(
                replace(s, load=SetLoad("assisted_bodyweight", added, 80, assistance))
                for s in event.sets
            ),
        )

    result = select_history(
        UPCOMING, (assisted(execution(1, 1), 0, 40), assisted(execution(2), 5, 45))
    )
    assert HistoryReason.LOAD_CHANGED in result.days[-1].boundaries
    assert HistoryReason.LOAD_COMPARISON_PENDING in item(result).reasons
    assert result.confirmation_candidate_dates == ()
    assert item(result).evidence.event.sets[0].load.body_mass_kg == 80


def test_complete_working_order_does_not_replace_recorded_ordinals():
    raw = execution(1)
    warmup = replace(raw.sets[0], source=replace(raw.sets[0].source, set_id=13), is_warmup=True)
    shifted = tuple(
        replace(s, source=replace(s.source, recorded_ordinal=i)) for i, s in enumerate(raw.sets, 2)
    )
    observation = item(select_history(UPCOMING, (replace(raw, sets=(warmup, *shifted)),)))
    assert observation.evidence.completeness is ExecutionCompleteness.COMPLETE
    assert [s.slot.number for s in observation.evidence.sets] == [None, 1, 2]
    assert [s.observation.source.recorded_ordinal for s in observation.evidence.sets] == [1, 2, 3]
    assert observation.evidence.sets[0].classification is EvidenceClass.EXCLUDED


def test_missing_middle_or_invalid_set_never_invents_completeness():
    three_sets = replace(PRESCRIPTION, set_count=3)
    target = replace(UPCOMING, prescription=three_sets)
    raw = execution(1, context=replace(CONTEXT, prescription=three_sets))
    first, last = raw.sets
    last = replace(last, source=replace(last.source, recorded_ordinal=3))
    unknown = item(select_history(target, (replace(raw, sets=(first, last)),))).evidence
    assert unknown.completeness is ExecutionCompleteness.INCOMPLETE
    assert unknown.missing_slots == ()
    assert all(s.slot.number is None for s in unknown.sets)
    known = tuple(
        replace(s, slot_hint=WorkingSlot(Attribution.CONFIRMED, slot))
        for slot, s in ((1, first), (3, last))
    )
    partial_result = select_history(target, (replace(raw, sets=known),))
    assert item(partial_result).evidence.missing_slots == (2,)
    assert all(
        s.classification is EvidenceClass.COMPARABLE for s in item(partial_result).evidence.sets
    )
    assert partial_result.confirmation_candidate_dates == ()
    invalid = replace(
        raw, sets=(replace(first, load=RecordedLoad("legacy", weight_kg="bad")), last)
    )
    assert (
        item(select_history(target, (invalid,))).evidence.completeness
        is not ExecutionCompleteness.COMPLETE
    )


def test_unambiguous_extra_slot_does_not_block_required_sets():
    raw = execution(1)
    extra = replace(raw.sets[-1], source=SetSource(raw.source, set_id=13, recorded_ordinal=3))
    ambiguous = item(select_history(UPCOMING, (replace(raw, sets=(*raw.sets, extra)),)))
    assert ambiguous.evidence.completeness is ExecutionCompleteness.UNKNOWN
    established = replace(extra, slot_hint=WorkingSlot(Attribution.CONFIRMED, 3))
    result = select_history(UPCOMING, (replace(raw, sets=(*raw.sets, established)),))
    assert item(result).evidence.completeness is ExecutionCompleteness.COMPLETE
    assert result.confirmation_candidate_dates == (AS_OF,)
