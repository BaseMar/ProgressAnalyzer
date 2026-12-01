from dataclasses import FrozenInstanceError, replace
from datetime import time, timedelta
from decimal import Decimal

import pytest

from metrics.vnext_history import select_history
from metrics.vnext_performance import assess_history
from models.progression_vnext.assessment import (
    Plateau,
    ProgressionPath,
    Regression,
    RestrictionScope,
    Trend,
)
from models.progression_vnext.context import HistoricalPhase, MeasurementUnit, Prescription
from models.progression_vnext.evidence import (
    Attribution,
    ExecutionCompleteness,
    RecordedLoad,
    WorkingSlot,
)
from models.progression_vnext.performance import MeasurementState, RangePosition, ReservePosition
from models.set_load import SetLoad
from test_vnext_history import AS_OF, CONTEXT, POSITION, PRESCRIPTION, UPCOMING, execution, omission


def recorded(event, index=0, **changes):
    sets = list(event.sets)
    sets[index] = replace(sets[index], **changes)
    return replace(event, sets=tuple(sets))


def analyze(*events, context=UPCOMING):
    return assess_history(select_history(context, events))


def codes(restrictions):
    return {entry.code for entry in restrictions}


def window_ids(slot):
    return [
        tuple(
            item.assessment.evidence.observation.source.execution.session_id
            for item in day.observations
        )
        for day in slot.comparison_window
    ]


@pytest.mark.parametrize(
    "reps,rir,failure,attained,position",
    [
        (7, 3, False, False, RangePosition.BELOW),
        (7, 2, True, False, RangePosition.BELOW),
        (7, 1, True, False, RangePosition.BELOW),
        (8, 1, True, False, RangePosition.WITHIN),
        (8, 2, False, True, RangePosition.WITHIN),
        (9, 1, False, False, RangePosition.WITHIN),
        (0, 0, True, False, RangePosition.BELOW),
        (12, 0, False, False, RangePosition.AT_CEILING),
        (14, 3, False, True, RangePosition.ABOVE),
    ],
)
def test_actual_quantities_and_minimum_predicate(reps, rir, failure, attained, position):
    result = analyze(recorded(execution(1), repetitions=reps, rir=rir))
    current = result.slots[0].latest
    assert current.quantity == reps and current.range_position is position
    assert current.assessment.minimum_failure is failure
    assert current.minimum_attained is attained
    assert current.assessment.estimated_capacity == reps + rir
    assert current.assessment.rir_delta == rir - 2
    assert current.reserve_position is (
        ReservePosition.ABOVE
        if rir > 2
        else ReservePosition.AT_TARGET
        if rir == 2
        else ReservePosition.BELOW
    )
    assert current.assessment.at_ceiling is (reps >= 12)
    assert (
        current.assessment.trend,
        current.assessment.regression,
        current.assessment.plateau,
    ) == (Trend.UNKNOWN, Regression.UNKNOWN, Plateau.UNKNOWN)


@pytest.mark.parametrize(
    "reps,rir,needed",
    [(7, 2, None), (7, 3, 3), (10, 2, 3), (10, 3, 1)],
)
def test_local_quantity_requirements_preserve_distinct_repetition_paths(reps, rir, needed):
    slot = analyze(recorded(execution(1), repetitions=reps, rir=rir)).slots[0]
    assert slot.latest.quantity_history_required == needed
    assert bool(slot.latest.assessment.eligible_paths) is (needed is not None)
    if needed is None:
        assert "below_minimum_requires_additional_reserve" in codes(slot.restrictions)
    assert window_ids(slot) == [(1,)]


@pytest.mark.parametrize("raw", [None, -1, True, "bad", 1.5, float("nan"), float("inf")])
@pytest.mark.parametrize("field", ["repetitions", "rir"])
def test_invalid_or_missing_measurement_does_not_remove_the_independent_slot(raw, field):
    events = (execution(1, 2), recorded(execution(2), **{field: raw}))
    result = analyze(*events)
    bad, good = result.slots
    measurement = bad.latest
    missing_or_invalid = MeasurementState.MISSING if raw is None else MeasurementState.INVALID
    assert (
        measurement.quantity_state if field == "repetitions" else measurement.reserve_state
    ) is missing_or_invalid
    assert repr(getattr(measurement.assessment.evidence.observation, field)) == repr(raw)
    assert measurement.assessment.estimated_capacity is None
    assert measurement.assessment.minimum_failure is None
    assert measurement.assessment.eligible_paths == frozenset()
    assert not bad.comparison_window and bad.comparison_stop.scope is RestrictionScope.SET
    assert window_ids(good) == [(1,), (2,)]
    assert good.latest.assessment.eligible_paths == {ProgressionPath.REPS}
    assert not result.exercise_restrictions and not result.analytically_complete
    assert {item.working_slot for item in result.common_load_restrictions if item.working_slot} == {
        1
    }
    if field == "rir" and raw is None:
        assert result.latest.evidence.completeness is ExecutionCompleteness.COMPLETE


@pytest.mark.parametrize(
    "rir,expected", [(3, "working"), (4, "light"), (5, "light"), (6, "low_effort")]
)
def test_inferred_purpose_at_reserve_boundaries(rir, expected):
    sample = recorded(execution(1), index=1, rir=rir, is_warmup=None)
    current = analyze(sample).latest_measurements[1]
    assert current.assessment.evidence.interpretation.kind == expected
    assert bool(current.assessment.eligible_paths) is (rir == 3)


@pytest.mark.parametrize("rir", [4, 5, 6])
def test_explicit_working_purpose_and_high_rir_requirements(rir):
    sample = recorded(execution(1), rir=rir)
    slot = analyze(sample).slots[0]
    assert slot.latest.assessment.evidence.interpretation.source == "explicit"
    assert slot.latest.assessment.evidence.interpretation.kind == "working"
    assert slot.latest.assessment.estimated_capacity == 10 + rir
    assert slot.potential_high_rir_support is (False if rir == 6 else None)
    assert ("high_rir_verification_required" in codes(slot.restrictions)) is (rir == 6)
    assert bool(slot.latest.assessment.eligible_paths) is (rir <= 5)


def test_high_rir_corroboration_counts_distinct_compatible_dates_without_authorization():
    first = recorded(execution(1, 9), rir=5)
    second = recorded(execution(2, 4, start=time(8)), rir=4)
    same_date = recorded(execution(3, 4, start=time(11)), rir=5)
    high = recorded(execution(4), rir=6)
    slot = analyze(first, second, same_date, high).slots[0]
    assert [ref.set_id for ref in slot.high_rir_corroboration.sets] == [11, 21, 31]
    assert slot.potential_high_rir_support
    assert slot.latest.assessment.eligible_paths == frozenset()
    assert "high_rir_verification_required" in codes(slot.restrictions)
    no_independent_dates = analyze(second, same_date, high).slots[0]
    assert not no_independent_dates.potential_high_rir_support
    assert [ref.set_id for ref in no_independent_dates.high_rir_corroboration.sets] == [21, 31]
    changed = recorded(second, load=SetLoad("external", 55))
    assert not analyze(first, changed, high).slots[0].high_rir_corroboration.sets
    low_effort = recorded(same_date, rir=6)
    assert not analyze(first, second, low_effort, high).slots[0].potential_high_rir_support


def test_explicit_and_inferred_warmups_stay_out_of_working_slots_and_comparisons():
    sample = execution(1)
    first, second = sample.sets
    explicit = replace(first, rir=0, is_warmup=True)
    inferred = replace(
        first,
        source=replace(first.source, set_id=13, recorded_ordinal=2),
        load=SetLoad("external", 40),
        rir=4,
        is_warmup=None,
    )
    working = tuple(
        replace(item, source=replace(item.source, set_id=15 + i, recorded_ordinal=3 + i))
        for i, item in enumerate((first, second))
    )
    result = analyze(replace(sample, sets=(explicit, inferred, *working)))
    assert [
        item.assessment.evidence.interpretation.kind for item in result.latest_measurements
    ] == ["warmup", "warmup", "working", "working"]
    assert [
        item.assessment.evidence.interpretation.source for item in result.latest_measurements[:2]
    ] == ["explicit", "sequence"]
    assert [
        slot.latest.assessment.evidence.observation.source.recorded_ordinal for slot in result.slots
    ] == [3, 4]
    assert [window_ids(slot) for slot in result.slots] == [[(1,)], [(1,)]]


@pytest.mark.parametrize(
    "seconds,raw_reps,expected,state",
    [
        (0, None, True, MeasurementState.VALID),
        (29, None, True, MeasurementState.VALID),
        (30, 0, False, MeasurementState.VALID),
        (60, "irrelevant", False, MeasurementState.VALID),
        (75, None, False, MeasurementState.VALID),
        (None, None, None, MeasurementState.MISSING),
        (None, 10, None, MeasurementState.INVALID),
        (-1, 0, None, MeasurementState.INVALID),
        (True, 0, None, MeasurementState.INVALID),
        (float("inf"), 0, None, MeasurementState.INVALID),
    ],
)
def test_timed_measurements_and_minimum_never_depend_on_rir(seconds, raw_reps, expected, state):
    prescription = Prescription(2, 30, 60, MeasurementUnit.SECONDS)
    sample = execution(1, context=replace(CONTEXT, prescription=prescription))
    measured = recorded(sample, repetitions=raw_reps, rir="ignored", duration_seconds=seconds)
    measured = recorded(measured, index=1, repetitions=None, rir=None, duration_seconds=45)
    result = analyze(measured, context=replace(UPCOMING, prescription=prescription))
    current = result.slots[0].latest
    assert current.reserve_state is MeasurementState.NOT_APPLICABLE
    assert current.assessment.rir_delta is None
    assert current.assessment.estimated_capacity is None
    assert current.quantity_state is state
    assert current.assessment.minimum_failure is expected
    assert current.assessment.duration_seconds == (
        seconds if state is MeasurementState.VALID else None
    )
    assert result.slots[1].latest.assessment.eligible_paths == {ProgressionPath.TIME}
    assert result.slots[1].latest.quantity_history_required == 3
    if seconds == 75:
        assert current.range_position is RangePosition.ABOVE


def test_unknown_target_reserve_does_not_impute_a_target():
    plan = replace(PRESCRIPTION, target_rir=None)
    raw = execution(1, context=replace(CONTEXT, prescription=plan))
    result = analyze(raw, context=replace(UPCOMING, prescription=plan))
    current = result.slots[0].latest
    assert current.reserve_state is MeasurementState.VALID
    assert current.reserve_position is ReservePosition.UNAVAILABLE
    assert current.assessment.estimated_capacity == 12
    assert current.assessment.minimum_failure is None and current.minimum_attained is None
    assert "target_reserve_missing" in codes(result.common_load_restrictions)
    assert not current.assessment.eligible_paths


def test_low_reserve_blocks_only_the_affected_local_candidate():
    result = analyze(execution(1, 5), recorded(execution(2), rir=0))
    assert result.analytically_complete
    assert not result.exercise_restrictions
    low, reliable = result.slots
    assert low.latest.assessment.rir_delta == -2
    assert not low.latest.assessment.eligible_paths
    assert window_ids(low) == window_ids(reliable) == [(1,), (2,)]
    assert reliable.latest.assessment.eligible_paths == {ProgressionPath.REPS}
    assert "reserve_below_target" in codes(result.common_load_restrictions)


def test_external_changes_interrupt_only_the_corresponding_slot_and_leave_measured_groups():
    first = execution(1, 8)
    changed = recorded(execution(2, 5), load=SetLoad("external", 62.5))
    latest = execution(3)
    result = analyze(first, changed, latest)
    assert [window_ids(slot) for slot in result.slots] == [[(3,)], [(1,), (2,), (3,)]]
    assert result.slots[0].comparison_stop.code == "load_setting_changed"
    assert len(result.measured_days) == 3
    assert result.measured_days[1].executions[0].slot(1).setting == ("external", 62.5, 0.0)
    assert len(result.history.confirmation_candidate_dates) == 1


@pytest.mark.parametrize(
    "load,setting,nominal,stop",
    [
        (SetLoad("external", 0), ("external", 0, 0), Decimal("0"), None),
        (SetLoad("bodyweight", 0, 80), ("bodyweight", 0, 0), Decimal("80"), None),
        (
            SetLoad("assisted_bodyweight", 0, 80, 20),
            ("assisted_bodyweight", 0, 20),
            Decimal("60"),
            None,
        ),
        (
            SetLoad("assisted_bodyweight", 0, 80, 80),
            ("assisted_bodyweight", 0, 80),
            Decimal("0"),
            None,
        ),
        (SetLoad("bodyweight", 0), ("bodyweight", 0, 0), None, "body_mass_missing"),
        (SetLoad("assisted_bodyweight", 0, 80, None), None, None, "load_setting_missing"),
        (RecordedLoad("legacy", 0), None, None, "load_setting_unverified"),
        (RecordedLoad("external", 60, assistance_kg=0), None, None, "load_setting_unverified"),
        (RecordedLoad("external"), None, None, "load_setting_missing"),
        (RecordedLoad("external", float("nan")), None, None, "load_setting_invalid"),
        (None, None, None, "load_setting_missing"),
    ],
)
def test_verified_load_components_and_nominal_load_are_distinct(load, setting, nominal, stop):
    result = analyze(recorded(execution(1), load=load, rir=3))
    slot = result.slots[0]
    assert slot.latest.setting == setting and slot.latest.nominal_load_kg == nominal
    assert (slot.comparison_stop.code if slot.comparison_stop else None) == stop
    assert repr(slot.latest.assessment.evidence.observation.load) == repr(load)
    if stop == "body_mass_missing":
        assert slot.latest.assessment.rir_delta == 1
        assert not slot.comparison_window and result.slots[1].comparison_window
    assert ("nonpositive_nominal_load" in codes(result.common_load_restrictions)) is (nominal == 0)


def test_same_nominal_load_neither_matches_different_settings_nor_conventions():
    earlier = recorded(execution(1, 5), load=SetLoad("assisted_bodyweight", 5, 80, 25))
    latest = recorded(execution(2), load=SetLoad("assisted_bodyweight", 0, 80, 20))
    result = analyze(earlier, latest)
    assert [day.executions[0].slot(1).nominal_load_kg for day in result.measured_days] == [60, 60]
    assert window_ids(result.slots[0]) == [(2,)]
    assert result.slots[0].comparison_stop.code == "load_setting_changed"
    bodyweight = recorded(execution(3), load=SetLoad("bodyweight", 0, 60))
    result = analyze(earlier, bodyweight)
    assert window_ids(result.slots[0]) == [(3,)]
    assert result.slots[0].comparison_stop.code == "load_setting_changed"


@pytest.mark.parametrize(
    "masses,expected",
    [
        ((79.2, 80), [(1,), (2,)]),
        ((79.1, 80), [(2,)]),
        ((79.1, 79.5, 80), [(2,), (3,)]),
        ((119, 120), [(1,), (2,)]),
        ((118.9, 120), [(2,)]),
    ],
)
def test_body_mass_tolerance_is_inclusive_capped_and_uses_full_spread(masses, expected):
    samples = tuple(
        recorded(execution(i, len(masses) - i), load=SetLoad("bodyweight", 0, mass))
        for i, mass in enumerate(masses, 1)
    )
    result = analyze(*samples)
    slot = result.slots[0]
    assert window_ids(slot) == expected
    if len(expected) < len(masses):
        assert slot.comparison_stop.code == "body_mass_spread_exceeded"
    assert [day.executions[0].slot(1).loading.body_mass_kg for day in result.measured_days] == list(
        masses
    )
    assert len(result.slots[1].comparison_window) == len(masses)


def test_each_slot_uses_its_own_latest_body_mass_and_preserves_distinct_snapshots():
    older = recorded(execution(1, 5), load=SetLoad("bodyweight", 0, 79.2))
    older = recorded(older, index=1, load=SetLoad("bodyweight", 0, 86.9))
    latest = recorded(execution(2), load=SetLoad("bodyweight", 0, 80))
    latest = recorded(latest, index=1, load=SetLoad("bodyweight", 0, 88))
    result = analyze(older, latest)
    assert [window_ids(slot) for slot in result.slots] == [[(1,), (2,)], [(2,)]]
    assert [item.loading.body_mass_kg for item in result.latest_measurements] == [80, 88]


def test_same_day_measured_evidence_cannot_hide_a_weaker_or_changed_observation():
    first = execution(1, 4)
    morning = recorded(execution(2, start=time(8)), repetitions=7, rir=1)
    evening = recorded(execution(3, start=time(18)), rir=3)
    result = analyze(evening, first, morning)
    assert window_ids(result.slots[0]) == [(1,), (2, 3)]
    group = result.slots[0].comparison_window[-1]
    assert len(group.observations) == 2 and group.observations[0].assessment.minimum_failure
    altered = recorded(morning, load=SetLoad("external", 40))
    result = analyze(first, altered, evening)
    assert window_ids(result.slots[0]) == []
    assert result.slots[0].comparison_stop.code == "load_setting_changed"
    assert "load_setting_changed" in codes(result.common_load_restrictions)
    assert window_ids(result.slots[1]) == [(1,), (2, 3)]


@pytest.mark.parametrize("other_time", [None, time(18)])
def test_unknown_or_tied_times_do_not_choose_a_latest_observation(other_time):
    first = execution(1, 4)
    left = execution(2, start=other_time)
    right = execution(3, start=time(18))
    result = analyze(left, right, first)
    assert result.latest is None and result.analytically_complete is None
    assert len(result.measured_days[-1].executions) == 2
    assert all(not slot.comparison_window and slot.latest is None for slot in result.slots)
    assert codes(result.exercise_restrictions) == {"observation_order_unresolved"}


@pytest.mark.parametrize(
    "interruption,code",
    [
        (omission(2, 5), "omission"),
        (execution(2, 5, context=replace(CONTEXT, phase=HistoricalPhase.DELOAD)), "deload"),
        (
            execution(
                2, 5, context=replace(CONTEXT, prescription=replace(PRESCRIPTION, target_max=15))
            ),
            "prescription_changed",
        ),
        (
            execution(
                2,
                5,
                context=replace(
                    CONTEXT,
                    position=replace(POSITION, exercise_position=2, preceding_exercise_ids=(35,)),
                ),
            ),
            "order_changed",
        ),
        (execution(2, 5, context=replace(CONTEXT, phase=HistoricalPhase.UNKNOWN)), "unknown_phase"),
    ],
)
def test_independent_windows_stop_at_whole_exercise_barriers(interruption, code):
    result = analyze(execution(1, 10), interruption, execution(3))
    for slot in result.slots:
        assert window_ids(slot) == [(3,)]
        assert slot.comparison_stop.code == code
        assert slot.comparison_stop.scope is RestrictionScope.EXERCISE
    assert result.measured_days[1].barriers[0].evidence.executions[0].session_id == 2
    if code == "deload":
        measured = result.measured_days[1].executions[0].slot(1)
        assert measured.quantity == 10 and measured.reserve_state is MeasurementState.VALID
        assert measured.assessment.rir_delta is None
        assert measured.assessment.estimated_capacity is None
        assert measured.assessment.minimum_failure is None


def test_relevant_ambiguous_occurrence_and_same_day_omission_cannot_be_bypassed():
    earlier = execution(1, 2)
    # Two distinct occurrences in one session, neither with a confirmed position.
    left = replace(execution(2, 1, occurrence=20), attribution=Attribution.UNKNOWN)
    right = replace(execution(2, 1, occurrence=21), attribution=Attribution.UNKNOWN)
    latest = execution(3)
    result = analyze(earlier, left, right, latest)
    assert window_ids(result.slots[0]) == [(3,)]
    assert "ambiguous_occurrence" in codes(result.measured_days[1].barriers)
    skipped = replace(omission(4), source=replace(omission(4).source, start_time=time(10)))
    result = analyze(earlier, skipped, execution(3, start=time(14)))
    assert result.latest.evidence.event.source.session_id == 3
    assert "omission" in codes(result.exercise_restrictions)
    assert not result.slots[0].comparison_window


def test_window_age_adjacent_gaps_and_upcoming_continuation_use_separate_limits():
    events = (execution(1, 57), execution(2, 56), execution(3, 35), execution(4, 14), execution(5))
    result = analyze(*events)
    assert window_ids(result.slots[0]) == [(2,), (3,), (4,), (5,)]
    assert result.slots[0].comparison_stop.code == "expired"
    assert window_ids(analyze(execution(1, 22), execution(2)).slots[0]) == [(2,)]
    inclusive = analyze(
        execution(1), context=replace(UPCOMING, scheduled_date=AS_OF + timedelta(days=21))
    )
    stale = analyze(
        execution(1), context=replace(UPCOMING, scheduled_date=AS_OF + timedelta(days=22))
    )
    assert "continuation_gap_exceeded" not in codes(inclusive.exercise_restrictions)
    assert "continuation_gap_exceeded" in codes(stale.exercise_restrictions)
    assert window_ids(stale.slots[0]) == [(1,)]
    events = tuple(execution(i, 7 - i) for i in range(1, 8))
    assert window_ids(analyze(*events, execution(8, -1)).slots[0]) == [(3,), (4,), (5,), (6,), (7,)]


def test_same_day_group_is_kept_whole_at_analytical_limit():
    double = (execution(1, 4, start=time(8)), execution(2, 4, start=time(16)))
    newer = tuple(execution(i, 6 - i) for i in range(3, 7))
    result = analyze(*double, *newer)
    assert window_ids(result.slots[0]) == [(3,), (4,), (5,), (6,)]
    assert result.slots[0].comparison_stop.code == "analytical_window_limit"


def partial(event):
    first = replace(event.sets[0], slot_hint=WorkingSlot(Attribution.CONFIRMED, 1))
    return replace(event, sets=(first,))


def test_provisional_source_keeps_older_identity_and_never_acts_as_new_evidence():
    earlier = recorded(execution(1, 10), index=1, rir=3, repetitions=11)
    raw_partial = partial(execution(2))
    result = analyze(earlier, raw_partial)
    reliable, missing = result.slots
    source = missing.provisional_source
    assert source.assessment.evidence.observation == earlier.sets[1]
    assert (
        source.assessment.evidence.observation.source.execution.performed_on
        == AS_OF - timedelta(days=10)
    )
    assert source.quantity == 11
    assert source.quantity_history_required is None
    assert not source.assessment.eligible_paths and "provisional_source_only" in codes(
        source.assessment.restrictions
    )
    assert missing.latest is None and not missing.comparison_window
    assert window_ids(reliable) == [(1,), (2,)]
    assert len(result.latest_measurements) == 1
    assert result.latest.evidence.event == raw_partial
    assert not result.analytically_complete


@pytest.mark.parametrize(
    "middle",
    [
        omission(2, 10),
        execution(
            2, 10, context=replace(CONTEXT, prescription=replace(PRESCRIPTION, target_min=7))
        ),
        recorded(execution(2, 10), index=1, rir=float("nan")),
        recorded(execution(2, 10), index=1, load=RecordedLoad("legacy", 60)),
    ],
)
def test_provisional_search_does_not_skip_incompatible_or_invalid_sources(middle):
    result = analyze(execution(1, 15), middle, partial(execution(3)))
    assert result.slots[1].provisional_source is None
    assert result.slots[1].latest is None
    assert len(result.measured_days) == 3


def test_provisional_search_can_cross_only_proven_missing_slots_and_in_window_gaps():
    earlier = execution(1, 21)
    assert analyze(earlier, partial(execution(2))).slots[1].provisional_source is not None
    assert analyze(execution(1, 22), partial(execution(2))).slots[1].provisional_source is None
    within = analyze(
        execution(1, 56),
        partial(execution(2, 40)),
        partial(execution(3, 20)),
        partial(execution(4)),
    )
    expired = analyze(
        execution(1, 57),
        partial(execution(2, 40)),
        partial(execution(3, 20)),
        partial(execution(4)),
    )
    assert within.slots[1].provisional_source is not None
    assert expired.slots[1].provisional_source is None


def test_missing_middle_with_ambiguous_identity_and_empty_occurrence_get_no_fallback():
    plan = replace(PRESCRIPTION, set_count=3)
    ctx = replace(CONTEXT, prescription=plan)
    target = replace(UPCOMING, prescription=plan)
    earlier = execution(1, 5, context=ctx)
    end = replace(
        earlier.sets[-1], source=replace(earlier.sets[-1].source, set_id=13, recorded_ordinal=3)
    )
    earlier = replace(earlier, sets=(*earlier.sets, end))
    latest = execution(2, context=ctx)
    last = replace(latest.sets[-1], source=replace(latest.sets[-1].source, recorded_ordinal=3))
    uncertain = replace(latest, sets=(latest.sets[0], last))
    for raw in (uncertain, replace(latest, sets=())):
        result = analyze(earlier, raw, context=target)
        assert all(slot.latest is None and slot.provisional_source is None for slot in result.slots)
        assert not result.analytically_complete


def test_explicit_extra_slot_and_ambiguous_extra_have_different_common_load_coverage():
    raw = execution(1)
    extra = replace(
        raw.sets[-1], source=replace(raw.sets[-1].source, set_id=13, recorded_ordinal=3)
    )
    ambiguous = analyze(replace(raw, sets=(*raw.sets, extra)))
    known = analyze(
        replace(
            raw, sets=(*raw.sets, replace(extra, slot_hint=WorkingSlot(Attribution.CONFIRMED, 3)))
        )
    )
    assert not ambiguous.analytically_complete
    assert "common_load_requires_complete_coverage" in codes(ambiguous.common_load_restrictions)
    assert known.analytically_complete and not known.common_load_restrictions


def test_omission_and_empty_history_never_become_performed_sets():
    empty = analyze()
    assert empty.latest is None and empty.latest_day is None
    assert empty.analytically_complete is None
    for omitted in (analyze(omission(2)), analyze(execution(1, 7), omission(2))):
        assert omitted.latest.evidence.event.source.session_id == 2
        assert omitted.latest.sets == () and omitted.latest_measurements == ()
        assert not omitted.analytically_complete
        assert all(
            slot.latest is None and slot.provisional_source is None for slot in omitted.slots
        )


def test_result_is_deterministic_with_invalid_raw_values_and_immutable_collections():
    events = (execution(1, 5), recorded(execution(2), rir=float("nan")))
    result = analyze(*events)
    assert result == analyze(*reversed(events))
    with pytest.raises(FrozenInstanceError):
        result.slots[0].latest.quantity = 14
    with pytest.raises(ValueError, match="tuple"):
        replace(result.slots[1], comparison_window=list(result.slots[1].comparison_window))
    with pytest.raises(ValueError, match="tuple"):
        replace(result, slots=list(result.slots))
