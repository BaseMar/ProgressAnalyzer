from dataclasses import FrozenInstanceError, replace
from datetime import time, timedelta
from fractions import Fraction

import pytest

from metrics.vnext_history import select_history
from metrics.vnext_history_assessment import analyze_set_history
from metrics.vnext_performance import assess_history
from models.progression_vnext.assessment import Plateau, Regression, RestrictionScope, Trend
from models.progression_vnext.context import (
    HistoricalPhase,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
)
from models.progression_vnext.history_assessment import (
    EstablishmentStatus,
    ManualSettingChange,
    SevereStatus,
)
from models.set_load import SetLoad
from test_vnext_history import AS_OF, CONTEXT, PRESCRIPTION, UPCOMING, execution, omission
from test_vnext_performance import partial, recorded

TIMED = Prescription(2, 45, 80, MeasurementUnit.SECONDS)


def reps(n, age, quantity, rir=2, **kwargs):
    return recorded(execution(n, age, **kwargs), repetitions=quantity, rir=rir)


def capacities(*values):
    return tuple(reps(n, 5 * (len(values) - n), value - 2, 2) for n, value in enumerate(values, 1))


def seconds(*values, ages=None):
    ages = ages or tuple(5 * i for i in reversed(range(len(values))))
    context = replace(CONTEXT, prescription=TIMED)
    return tuple(
        recorded(
            recorded(
                execution(n, age, context=context),
                repetitions=None,
                rir=None,
                duration_seconds=value,
            ),
            index=1,
            repetitions=None,
            rir=None,
            duration_seconds=50,
        )
        for n, (value, age) in enumerate(zip(values, ages, strict=True), 1)
    )


def assess(*events, context=UPCOMING, changes=()):
    return analyze_set_history(
        assess_history(select_history(context, events)), manual_setting_changes=frozenset(changes)
    )


def timed(*events):
    return assess(*events, context=replace(UPCOMING, prescription=TIMED))


def codes(restrictions):
    return {entry.code for entry in restrictions}


def set_ids(refs):
    return [source.set_id for source in refs.sets]


def manual(older, newer):
    return ManualSettingChange(older.sets[0].source, newer.sets[0].source)


@pytest.mark.parametrize("values", [(), (12,), (12, 10)])
def test_undersized_windows_leave_regression_and_trend_unknown(values):
    result = assess(*capacities(*values))
    slot = result.slots[0]
    assert slot.regression.status is Regression.UNKNOWN
    assert slot.regression.trials == () and slot.trend.status is Trend.UNKNOWN
    assert slot.severe.status is SevereStatus.UNKNOWN
    assert "confirmed_regression_no_increase" not in codes(result.restrictions)


@pytest.mark.parametrize(
    "values,baseline,drop,relative,expected",
    [
        ((12, 13, 11), Fraction(25, 2), Fraction(3, 2), Fraction(3, 25), Regression.NONE),
        ((12, 12, 10), 12, 2, Fraction(1, 6), Regression.TEMPORARY),
        ((16, 16, 12), 16, 4, Fraction(1, 4), Regression.SEVERE),
        ((17, 17, 13), 17, 4, Fraction(4, 17), Regression.TEMPORARY),
        ((8, 8, 5), 8, 3, Fraction(3, 8), Regression.TEMPORARY),
    ],
)
def test_exact_repetition_regression_thresholds(values, baseline, drop, relative, expected):
    outcome = assess(*capacities(*values))
    slot = outcome.slots[0]
    trial = slot.regression.trials[0]
    assert slot.regression.status is expected
    assert (
        trial.single.baseline_median,
        trial.single.absolute_drop,
        trial.single.relative_drop,
    ) == (baseline, drop, relative)
    assert trial.single.observed == values[-1]
    assert set_ids(trial.single.baseline) == [11, 21] and trial.single.latest.set_id == 31
    assert ("confirmed_regression_no_increase" in codes(outcome.restrictions)) is (
        expected is not Regression.NONE
    )
    assert ("unresolved_severe_regression" in codes(outcome.restrictions)) is (
        expected is Regression.SEVERE
    )


def test_zero_baseline_never_fabricates_relative_evidence():
    result = assess(*(reps(i, 3 - i, 0, 0) for i in range(1, 4))).slots[0].regression
    assert result.status is Regression.NONE
    assert result.trials[0].single.baseline_median == 0
    assert result.trials[0].single.relative_drop is None


def test_single_regression_uses_all_four_predecessors():
    result = assess(*capacities(8, 8, 16, 16, 11)).slots[0].regression
    assert result.status is Regression.NONE
    assert result.trials[0].single.baseline_median == 12
    assert set_ids(result.trials[0].single.baseline) == [11, 21, 31, 41]


@pytest.mark.parametrize(
    "values,median,expected",
    [
        ((11, 12, 14, 9, 9), 12, Regression.PERSISTENT),
        ((12, 12, 10, 10), 12, Regression.PERSISTENT),
        ((12, 12, 10, 8), 12, Regression.SEVERE),
    ],
)
def test_persistence_freezes_every_eligible_predecessor(values, median, expected):
    outcome = assess(*capacities(*values))
    finding = outcome.slots[0].regression
    first, last = finding.trials[0].shared
    assert finding.status is expected
    assert first.baseline_median == last.baseline_median == median
    assert first.baseline == last.baseline
    assert set_ids(first.baseline) == [i * 10 + 1 for i in range(1, len(values) - 1)]
    assert [first.observed, last.observed] == list(values[-2:])
    assert last.relative_drop == Fraction(median - values[-1], median)
    assert ("unresolved_severe_regression" in codes(outcome.restrictions)) is (
        expected is Regression.SEVERE
    )


def test_shared_baseline_can_establish_severity_hidden_by_single_comparison():
    # Including the first decline moves the single median from 16 to 14.
    finding = assess(*capacities(14, 18, 12, 12)).slots[0].regression
    trial = finding.trials[0]
    assert trial.single.baseline_median == 14 and not trial.single.severe
    assert trial.applicable_latest.baseline_median == 16 and trial.applicable_latest.severe
    assert finding.status is Regression.SEVERE


def test_invalid_reserve_does_not_confirm_or_bridge_regression_and_leaves_other_slot():
    older, middle, latest = capacities(12, 12, 9)
    broken = recorded(middle, rir=float("nan"))
    result = assess(older, broken, latest)
    assert result.slots[0].regression.status is Regression.UNKNOWN
    assert result.slots[1].regression.status is Regression.NONE
    assert (
        result.slots[0].window[0].observations[0].assessment.evidence.observation.source.set_id
        == 31
    )


def test_same_day_is_one_confirmation_and_disagreeing_regression_is_exposed():
    first, second = reps(1, 12, 10), reps(2, 6, 10)
    morning, evening = reps(3, 0, 5, start=time(9)), reps(4, 0, 10, start=time(18))
    result = assess(first, second, morning, evening)
    slot = result.slots[0]
    assert len(slot.window) == 3 and len(slot.window[-1].observations) == 2
    assert slot.regression.same_day_disagreement and slot.regression.status is Regression.UNKNOWN
    assert {trial.status for trial in slot.regression.trials} == {
        Regression.SEVERE,
        Regression.NONE,
    }
    assert all(not trial.shared for trial in slot.regression.trials)
    assert slot.severe.status is SevereStatus.BASELINE_REVIEW
    assert set_ids(slot.severe.limitations[0].evidence) == [11, 21, 31, 41]
    assert "severe_history_needs_baseline_review" in codes(result.restrictions)
    evening_regressed = reps(4, 0, 8, start=time(18))
    morning_regressed = reps(3, 0, 8, start=time(9))
    assert (
        assess(first, second, morning_regressed, evening_regressed).slots[0].regression.status
        is Regression.TEMPORARY
    )


@pytest.mark.parametrize("clock", [None, time(18)])
def test_unknown_or_tied_same_day_times_cannot_confirm_latest(clock):
    result = assess(
        reps(1, 10, 10), reps(2, 5, 10), reps(3, 0, 5, start=clock), reps(4, 0, 10, start=time(18))
    )
    assert result.slots[0].assessment is None
    assert result.slots[0].regression.status is Regression.UNKNOWN
    assert "observation_order_unresolved" in codes(result.restrictions)


@pytest.mark.parametrize(
    "quantity,rir,failure,attained",
    [
        (7, 3, False, False),
        (7, 2, True, False),
        (7, 1, True, False),
        (8, 1, True, False),
        (8, 2, False, True),
        (9, 1, False, False),
    ],
)
def test_minimum_failure_uses_measured_predicate_and_attainment(quantity, rir, failure, attained):
    result = assess(reps(1, 5, quantity, rir), reps(2, 0, quantity, rir))
    slot = result.slots[0]
    assert slot.regression.repeated_minimum_failures is failure
    assert slot.establishment.status is (
        EstablishmentStatus.REPEATED_FAILURE
        if failure
        else EstablishmentStatus.ESTABLISHED
        if attained
        else EstablishmentStatus.NO_BASELINE
    )
    assert ("manual_baseline_review" in codes(slot.restrictions)) is failure
    if failure:
        assert set_ids(slot.regression.minimum_failure_evidence) == [11, 21]


def test_persistent_regression_and_repeated_failure_are_independent():
    failed = assess(reps(1, 15, 10), reps(2, 10, 10), reps(3, 5, 7, 2), reps(4, 0, 7, 2))
    met = assess(*capacities(12, 12, 10, 10))
    assert (
        failed.slots[0].regression.status is met.slots[0].regression.status is Regression.PERSISTENT
    )
    assert failed.slots[0].regression.repeated_minimum_failures is True
    assert met.slots[0].regression.repeated_minimum_failures is False
    assert failed.slots[0].establishment.status is EstablishmentStatus.ESTABLISHED
    assert "manual_baseline_review" not in codes(failed.slots[0].restrictions)
    assert "confirmed_regression_no_increase" in codes(failed.restrictions)


def test_recorded_setting_changes_need_explicit_intent_for_establishment_sequence():
    first, second = reps(1, 7, 7), reps(2, 0, 7, weight=55)
    assert assess(first).slots[0].establishment.status is EstablishmentStatus.ONE_FAILURE
    unknown = assess(first, second).slots[0]
    assert unknown.establishment.status is EstablishmentStatus.UNRESOLVED
    assert unknown.establishment.limitation.code == "establishment_setting_change_unverified"
    proven = assess(first, second, changes=(manual(first, second),)).slots[0]
    assert proven.establishment.status is EstablishmentStatus.REPEATED_FAILURE
    assert set_ids(proven.establishment.failures) == [11, 21]
    assert proven.regression.status is Regression.UNKNOWN
    third = reps(3, 0, 8, weight=55)
    later_first = reps(1, 10, 7)
    later_second = reps(2, 5, 7, weight=55)
    established = assess(
        later_first, later_second, third, changes=(manual(later_first, later_second),)
    ).slots[0]
    assert established.establishment.status is EstablishmentStatus.ESTABLISHED
    assert set_ids(established.establishment.baseline) == [31]


@pytest.mark.parametrize(
    "middle",
    [
        omission(2, 5),
        reps(2, 5, 7, None),
        reps(2, 5, 7, context=replace(CONTEXT, prescription=replace(PRESCRIPTION, target_min=7))),
    ],
)
def test_establishment_cannot_bridge_missing_or_incompatible_history(middle):
    result = assess(reps(1, 10, 7), middle, reps(3, 0, 7))
    assert result.slots[0].establishment.status is EstablishmentStatus.UNRESOLVED
    assert set_ids(result.slots[0].establishment.failures) == [31]
    assert "manual_baseline_review" not in codes(result.slots[0].restrictions)


@pytest.mark.parametrize(
    "observations,expected,improved",
    [
        ([(10, 2), (10, 2), (11, 2)], Trend.IMPROVING, None),
        ([(10, 2), (10, 2), (10, 2)], Trend.STABLE, None),
        ([(10, 2), (11, 2), (10, 2)], Trend.AMBIGUOUS, None),
        ([(10, 3), (10, 3), (11, 2), (11, 2)], Trend.AMBIGUOUS, None),
        ([(10, 2), (10, 2), (9, 3), (11, 1)], Trend.AMBIGUOUS, None),
        ([(10, 2), (10, 2), (9, 4), (9, 4)], Trend.IMPROVING, True),
        ([(10, 2), (10, 2), (10, 2), (9, 4)], Trend.AMBIGUOUS, None),
        ([(10, 2), (10, 2), (9, 4)], Trend.AMBIGUOUS, None),
        ([(10, 1), (10, 1), (12, 0), (12, 0)], Trend.AMBIGUOUS, None),
        ([(10, 2), (10, 2), (10, 3), (10, 3)], Trend.IMPROVING, True),
        ([(10, 2), (10, 2), (11, 2), (11, 2)], Trend.IMPROVING, True),
        ([(10, 2), (11, 2), (11, 2), (11, 2)], Trend.IMPROVING, False),
        ([(11, 2), (11, 2), (10, 2), (10, 2)], Trend.DECLINING, False),
    ],
)
def test_trend_exposes_distinct_measurements_and_c08_gates(observations, expected, improved):
    result = assess(
        *(
            reps(i, (len(observations) - i) * 7, qty, rir)
            for i, (qty, rir) in enumerate(observations, 1)
        )
    )
    trend = result.slots[0].trend
    assert trend.status is expected and trend.plateau_improvement is improved
    compare = trend.comparisons[0]
    assert len(compare.earlier_evidence.sets) == 2
    assert len(compare.later_evidence.sets) == (2 if len(observations) >= 4 else 1)
    assert compare.earlier.reserve is not None and compare.earlier.capacity is not None
    if expected is Trend.AMBIGUOUS:
        assert result.slots[0].plateau is Plateau.UNKNOWN


@pytest.mark.parametrize(
    "days,possible_span,persistent_span,expected",
    [
        ((0, 4, 9, 13), 13, 13, Plateau.UNKNOWN),
        ((0, 4, 9, 14), 14, 14, Plateau.POSSIBLE),
        ((0, 5, 10, 15, 20), 15, 20, Plateau.POSSIBLE),
        ((0, 4, 9, 14, 21), 17, 21, Plateau.PERSISTENT),
        ((0, 7, 9, 12, 15), 8, 15, Plateau.UNKNOWN),
        ((0, 7, 9, 12, 20), 13, 20, Plateau.UNKNOWN),
    ],
)
def test_plateau_uses_designated_latest_windows_and_exact_spans(
    days, possible_span, persistent_span, expected
):
    result = assess(*(reps(i, days[-1] - day, 10) for i, day in enumerate(days, 1)))
    slot = result.slots[0]
    assert slot.plateau is expected
    assert (
        slot.possible_window.span_days == possible_span
        and slot.persistent_window.span_days == persistent_span
    )
    assert len(slot.possible_window.evidence.sets) == 4
    assert slot.persistent_window.observed_dates == len(days)
    if expected is Plateau.PERSISTENT:
        assert result.plateau is Plateau.PERSISTENT
        assert "persistent_exercise_plateau" in codes(result.restrictions)
        assert len(result.plateau_evidence.sets) == 10


def test_regression_excludes_plateau_even_with_enough_dates():
    ages = (24, 18, 12, 6, 0)
    result = assess(
        *(reps(i, age, qty) for i, (age, qty) in enumerate(zip(ages, (10, 10, 10, 8, 8)), 1))
    )
    slot = result.slots[0]
    assert slot.regression.status is Regression.PERSISTENT and slot.plateau is Plateau.NONE
    assert slot.persistent_window.plateau_established is False
    assert "confirmed_regression_no_increase" in codes(result.restrictions)


def test_local_plateau_preserves_independent_coverage_and_excludes_reliable_ceiling():
    dates = (24, 18, 12, 6, 0)
    values = tuple(reps(i, age, 10) for i, age in enumerate(dates, 1))
    unknown = assess(*values[:-1], recorded(values[-1], index=1, rir=None))
    assert (
        unknown.slots[0].plateau is Plateau.PERSISTENT
        and unknown.slots[1].plateau is Plateau.UNKNOWN
    )
    assert unknown.plateau is Plateau.UNKNOWN
    local = next(
        item for item in unknown.slots[0].restrictions if item.code == "persistent_set_plateau"
    )
    assert local.scope is RestrictionScope.SET and local.working_slot == 1
    assert "persistent_set_plateau" not in codes(unknown.slots[1].restrictions)
    assert "persistent_exercise_plateau" not in codes(unknown.restrictions)
    ceiling = tuple(recorded(event, index=1, repetitions=12) for event in values)
    single = assess(*ceiling)
    assert single.slots[1].ceiling_only and single.plateau is Plateau.PERSISTENT
    assert set_ids(single.plateau_evidence) == [11, 21, 31, 41, 51]
    all_ceiling = assess(*(recorded(event, repetitions=12) for event in ceiling))
    assert all(slot.ceiling_only and slot.plateau is Plateau.NONE for slot in all_ceiling.slots)
    assert all_ceiling.plateau is Plateau.NONE


@pytest.mark.parametrize(
    "values,status,absolute,relative",
    [
        ((50, 50, 45), Regression.TEMPORARY, 5, Fraction(1, 10)),
        ((51, 51, 46), Regression.NONE, 5, Fraction(5, 51)),
        ((30, 30, 26), Regression.NONE, 4, Fraction(2, 15)),
        ((40, 40, 30), Regression.SEVERE, 10, Fraction(1, 4)),
        ((41, 41, 31), Regression.TEMPORARY, 10, Fraction(10, 41)),
        ((32, 32, 24), Regression.TEMPORARY, 8, Fraction(1, 4)),
    ],
)
def test_timed_thresholds_require_both_inclusive_dimensions(values, status, absolute, relative):
    result = timed(*seconds(*values)).slots[0]
    compared = result.regression.trials[0].single
    assert result.regression.status is status
    assert compared.absolute_drop == absolute and compared.relative_drop == relative
    assert result.assessment.estimated_capacity is None and result.assessment.rir_delta is None


def test_timed_shared_median_and_repeated_failure_preserve_seconds():
    result = timed(*seconds(48, 50, 56, 44, 44)).slots[0]
    assert result.regression.status is Regression.PERSISTENT
    assert result.regression.repeated_minimum_failures is True
    assert {item.baseline_median for item in result.regression.trials[0].shared} == {50}
    assert set_ids(result.regression.minimum_failure_evidence) == [41, 51]


@pytest.mark.parametrize("end,expected", [(51, Plateau.POSSIBLE), (52, Plateau.NONE)])
def test_timed_plateau_distinguishes_direction_from_exact_two_second_gain(end, expected):
    slot = timed(*seconds(50, 50, end, end, ages=(14, 10, 5, 0))).slots[0]
    first = slot.trend.comparisons[0]
    assert first.earlier.quantity == 50 and first.later.quantity == end
    assert first.earlier.reserve is None and first.later.capacity is None
    assert slot.trend.status is Trend.IMPROVING and slot.plateau is expected
    assert slot.trend.plateau_improvement is (end == 52)


def severe_events():
    return (reps(1, 16, 14), reps(2, 12, 14), reps(3, 8, 8, 2))


def test_frozen_severe_condition_survives_degraded_baseline_and_deload():
    events = severe_events()
    result = assess(*events, reps(4, 6, 7), reps(5, 3, 8), reps(6, 0, 8))
    assert result.slots[0].regression.status is not Regression.SEVERE
    assert result.slots[0].severe.status is SevereStatus.UNRESOLVED
    assert result.slots[0].severe.unresolved[0].baseline_median == 16
    lighter = reps(6, 0, 14, weight=40, context=replace(CONTEXT, phase=HistoricalPhase.DELOAD))
    outcome = assess(*events, lighter, context=replace(UPCOMING, phase=ScheduledPhase.DELOAD))
    assert outcome.slots[0].regression.status is Regression.UNKNOWN
    assert outcome.slots[0].severe.status is SevereStatus.UNRESOLVED
    assert "unresolved_severe_regression" in codes(outcome.restrictions)


def test_same_setting_actual_recovery_must_meet_minimum_and_clear_frozen_threshold():
    events = severe_events()
    unresolved = assess(*events, reps(4, 0, 10))
    assert unresolved.slots[0].severe.status is SevereStatus.UNRESOLVED
    recovered = assess(*events, reps(4, 0, 11))
    slot = recovered.slots[0]
    assert slot.severe.status is SevereStatus.RECOVERED
    assert set_ids(slot.severe.recovery) == [41]
    assert slot.severe.resolved[0].latest.set_id == 31
    assert "unresolved_severe_regression" not in codes(recovered.restrictions)
    with_deload = reps(5, 4, 16, weight=45, context=replace(CONTEXT, phase=HistoricalPhase.DELOAD))
    assert (
        assess(*events, with_deload, reps(4, 0, 11)).slots[0].severe.status
        is SevereStatus.RECOVERED
    )


def test_only_genuine_recovery_at_an_explicitly_changed_setting_clears_severe():
    events = severe_events()
    unproven = reps(4, 0, 10, weight=55)
    assert assess(*events, unproven).slots[0].severe.status is SevereStatus.UNRESOLVED
    seen = assess(*events, unproven, changes=(manual(events[-1], unproven),))
    assert seen.slots[0].severe.status is SevereStatus.RECOVERED
    failed = reps(4, 4, 7, weight=55)
    intent = manual(events[-1], failed)
    assert (
        assess(*events, failed, changes=(intent,)).slots[0].severe.status is SevereStatus.UNRESOLVED
    )
    success = reps(5, 0, 8, weight=55)
    assert (
        assess(*events, failed, success, changes=(intent,)).slots[0].severe.status
        is SevereStatus.RECOVERED
    )
    # Caller evidence for a set that was never performed is inert.
    assert (
        assess(*events, changes=(manual(events[-1], unproven),)).slots[0].severe.status
        is SevereStatus.UNRESOLVED
    )


def test_expired_evidence_is_review_limitation_and_never_part_of_a_new_comparison():
    events = severe_events()
    assert assess(*events).slots[0].severe.status is SevereStatus.UNRESOLVED
    as_of = AS_OF + timedelta(days=60)
    upcoming = replace(UPCOMING, as_of=as_of, scheduled_date=as_of)
    fresh = replace(execution(4), sets=(), source=replace(execution(4).source, performed_on=as_of))
    result = assess(*events, fresh, context=upcoming)
    slot = result.slots[0]
    assert slot.regression.status is Regression.UNKNOWN
    assert slot.severe.status is SevereStatus.BASELINE_REVIEW
    assert not slot.severe.unresolved and not slot.severe.resolved and not slot.severe.recovery.sets
    assert "severe_history_outside_comparable_context" in codes(slot.severe.limitations)
    assert "severe_history_needs_baseline_review" in codes(result.restrictions)


@pytest.mark.parametrize("days_elapsed,expired_ids", [(45, {1, 2}), (49, {1, 2, 3})])
def test_stable_lower_baseline_does_not_clear_expired_severe_coverage(days_elapsed, expired_ids):
    history = severe_events()
    initial = assess(*history).slots[0].severe
    assert initial.status is SevereStatus.UNRESOLVED
    assert initial.unresolved[0].baseline_median == 16

    as_of = AS_OF + timedelta(days=days_elapsed)
    target = replace(UPCOMING, as_of=as_of, scheduled_date=as_of)
    stable = tuple(
        reps(session, -(days_elapsed - age), 8) for session, age in enumerate((40, 20, 0), 4)
    )
    result = assess(*history, *stable, context=target)
    slot = result.slots[0]
    assert slot.establishment.status is EstablishmentStatus.ESTABLISHED
    assert slot.regression.status is Regression.NONE and slot.trend.status is Trend.STABLE
    assert expired_ids.isdisjoint(
        source.session_id
        for trial in slot.regression.trials
        for source in trial.single.baseline.executions
    )
    assert result.performance.slots[0].provisional_source is None
    assert not slot.severe.unresolved and not slot.severe.resolved and not slot.severe.recovery.sets
    assert "severe_history_outside_comparable_context" in codes(slot.severe.limitations)
    assert slot.severe.status is SevereStatus.BASELINE_REVIEW
    review = next(
        entry
        for entry in result.restrictions
        if entry.code == "severe_history_needs_baseline_review"
    )
    assert review.scope is RestrictionScope.EXERCISE
    assert {source.session_id for source in review.evidence.executions} == expired_ids
    assert "unresolved_severe_regression" not in codes(result.restrictions)


@pytest.mark.parametrize("old_count", [1, 3])
def test_expired_flat_history_does_not_block_an_established_baseline(old_count):
    history = tuple(reps(session, age, 8) for session, age in enumerate((16, 12, 8), 1))
    as_of = AS_OF + timedelta(days=49)
    target = replace(UPCOMING, as_of=as_of, scheduled_date=as_of)
    stable = tuple(reps(session, -offset, 8) for session, offset in enumerate((9, 29, 49), 4))
    result = assess(*history[-old_count:], *stable, context=target)
    slot = result.slots[0]
    assert slot.establishment.status is EstablishmentStatus.ESTABLISHED
    assert slot.regression.status is Regression.NONE
    assert slot.severe.status is SevereStatus.NOT_ESTABLISHED
    assert "severe_history_needs_baseline_review" not in codes(result.restrictions)


def test_current_baseline_outside_severe_envelope_is_not_held_by_expired_history():
    as_of = AS_OF + timedelta(days=49)
    target = replace(UPCOMING, as_of=as_of, scheduled_date=as_of)
    stable = tuple(reps(session, -offset, 14) for session, offset in enumerate((9, 29, 49), 4))
    result = assess(*severe_events(), *stable, context=target)
    slot = result.slots[0]
    assert slot.regression.status is Regression.NONE
    assert slot.severe.status is SevereStatus.NOT_ESTABLISHED
    assert not slot.severe.resolved and not slot.severe.recovery.sets
    assert "severe_history_outside_comparable_context" in codes(slot.severe.limitations)
    assert "severe_history_needs_baseline_review" not in codes(result.restrictions)


def test_material_context_change_preserves_c21_limitation_without_claiming_recovery():
    target = replace(UPCOMING, prescription=replace(PRESCRIPTION, target_min=7))
    result = assess(*severe_events(), context=target)
    assert result.slots[0].regression.status is Regression.UNKNOWN
    assert result.slots[0].severe.status is SevereStatus.BASELINE_REVIEW
    assert not result.slots[0].severe.unresolved


def test_flat_prior_prescription_does_not_claim_severe_history_before_new_baseline():
    target = replace(UPCOMING, prescription=replace(PRESCRIPTION, target_min=7))
    history = tuple(reps(session, age, 8) for session, age in enumerate((16, 12, 8), 1))
    result = assess(*history, context=target)
    slot = result.slots[0]
    assert slot.regression.status is Regression.UNKNOWN
    assert slot.severe.status is SevereStatus.UNKNOWN
    assert "severe_history_outside_comparable_context" in codes(slot.severe.limitations)
    assert "severe_history_needs_baseline_review" not in codes(result.restrictions)


def test_body_mass_spread_and_gap_boundaries_are_inherited_from_independent_windows():
    samples = tuple(
        recorded(reps(i, age, qty), load=SetLoad("bodyweight", 0, mass))
        for i, (age, qty, mass) in enumerate(((12, 14, 79.1), (6, 14, 79.5), (0, 8, 80)), 1)
    )
    result = assess(*samples)
    assert result.slots[0].regression.status is Regression.UNKNOWN
    assert result.slots[1].regression.status is Regression.NONE
    bounded = assess(*(reps(i, age, 10) for i, age in enumerate((57, 56, 35, 14, 0), 1)))
    assert [day.performed_on for day in bounded.slots[0].window] == [
        AS_OF - timedelta(days=age) for age in (56, 35, 14, 0)
    ]
    assert (
        assess(reps(1, 23, 12), reps(2, 22, 12), reps(3, 0, 6)).slots[0].regression.status
        is Regression.UNKNOWN
    )
    past = replace(UPCOMING, scheduled_date=AS_OF + timedelta(days=22))
    assert "continuation_gap_exceeded" in codes(
        assess(*capacities(14, 14, 8), context=past).restrictions
    )


def test_provisional_older_source_never_becomes_a_confirmation():
    events = capacities(12, 12, 9)
    outcome = assess(*events[:-1], partial(events[-1]))
    independent, missing = outcome.slots
    assert outcome.performance.slots[1].provisional_source is not None
    assert missing.assessment is None and not missing.window
    assert missing.regression.status is Regression.UNKNOWN
    assert independent.regression.status is Regression.TEMPORARY


def test_analysis_is_deterministic_and_immutable():
    events = (*severe_events(), omission(4))
    result = assess(*events)
    assert result == assess(*reversed(events))
    with pytest.raises(FrozenInstanceError):
        result.slots[0].severe.status = SevereStatus.RECOVERED
    with pytest.raises(ValueError, match="tuple"):
        replace(result, slots=list(result.slots))
    assert "unresolved_severe_regression" in codes(result.restrictions)


def test_incompatible_same_day_setting_is_visible_and_interrupts_only_that_slot():
    past = (reps(1, 10, 10), reps(2, 5, 10))
    same_day = (
        recorded(reps(3, 0, 8, start=time(9)), load=SetLoad("external", 55)),
        reps(4, 0, 8, start=time(18)),
    )
    result = assess(*past, *same_day)
    assert result.slots[0].regression.status is Regression.UNKNOWN
    assert result.slots[1].regression.status is Regression.NONE
    assert len(result.performance.measured_days[-1].executions) == 2
    assert result.performance.slots[0].comparison_stop.code == "load_setting_changed"


def test_current_plateau_cannot_mask_unresolved_severe_in_the_same_slot():
    samples = (
        reps(1, 36, 14),
        reps(2, 30, 14),
        reps(3, 24, 8),
        *(reps(i, (7 - i) * 6, 8) for i in range(4, 8)),
    )
    result = assess(*samples)
    affected, independent = result.slots
    assert affected.regression.status is Regression.NONE
    assert affected.severe.status is SevereStatus.UNRESOLVED
    assert affected.plateau is Plateau.NONE and independent.plateau is Plateau.PERSISTENT
    assert "unresolved_severe_regression" in codes(result.restrictions)


def test_timed_severe_recovery_compares_duration_and_actual_minimum():
    # 60 s baseline, 40 s severe. 44 s is non-severe but still below 45 s.
    initial = seconds(60, 60, 40, 44)
    assert timed(*initial).slots[0].severe.status is SevereStatus.UNRESOLVED
    recovered = timed(*seconds(60, 60, 40, 46)).slots[0].severe
    assert recovered.status is SevereStatus.RECOVERED
    assert set_ids(recovered.recovery) == [41]


def test_shared_comparison_rechecks_first_decline_severity_from_the_current_window():
    history = (
        reps(1, 25, 8),
        reps(2, 20, 10),
        reps(3, 15, 14),
        reps(4, 10, 14),
        reps(5, 5, 10),
    )
    assert assess(*history).slots[0].regression.status is Regression.TEMPORARY
    failed_recovery = assess(*history, reps(6, 0, 13, 1))
    slot = failed_recovery.slots[0]
    assert slot.regression.status is Regression.PERSISTENT
    assert slot.regression.trials[0].shared[0].severe
    assert slot.severe.status is SevereStatus.UNRESOLVED
    assert slot.severe.unresolved[0].baseline_median == 16
    assert slot.severe.unresolved[0].latest.set_id == 51
    assert "unresolved_severe_regression" in codes(failed_recovery.restrictions)
    genuine_recovery = assess(*history, reps(6, 0, 12, 2))
    assert genuine_recovery.slots[0].severe.status is SevereStatus.RECOVERED
    assert "unresolved_severe_regression" not in codes(genuine_recovery.restrictions)
