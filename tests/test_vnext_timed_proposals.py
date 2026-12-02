from dataclasses import FrozenInstanceError, replace
from datetime import time, timedelta
from fractions import Fraction

import pytest

from models.progression_vnext.context import (
    EquipmentCapabilities,
    HistoricalPhase,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
)
from models.progression_vnext.evidence import Attribution, SetSource, WorkingSlot
from models.progression_vnext.proposal import ProposalScope
from models.progression_vnext.recommendation import Action, TargetStatus
from test_vnext_bodyweight_load import assisted, body
from test_vnext_history import AS_OF, CONTEXT, UPCOMING, omission
from test_vnext_ordinary_proposals import (
    MIXED,
    codes,
    logged,
    propose,
    quantities,
    set_ids,
    weights,
)
from test_vnext_performance import partial, recorded

PLAN = Prescription(2, 30, 60, MeasurementUnit.SECONDS)
EQUIPMENT = EquipmentCapabilities(weight_increment_kg=2.5, assistance_increment_kg=5)


def observation(
    session,
    age=0,
    durations=(40, 60),
    *,
    plan=PLAN,
    phase=HistoricalPhase.NORMAL,
    loads=None,
    start=None,
):
    source = logged(
        session,
        age,
        quantities=(None,) * len(durations),
        reserves=(None,) * len(durations),
        loads=loads,
        start=start,
        context=replace(CONTEXT, prescription=plan, phase=phase),
    )
    return replace(
        source,
        sets=tuple(
            replace(item, duration_seconds=duration)
            for item, duration in zip(source.sets, durations, strict=True)
        ),
    )


def history(*rows, ages=None, **options):
    if ages is None:
        ages = tuple(range(4 * (len(rows) - 1), -1, -4))
    return tuple(
        observation(session, age, row, **options)
        for session, (age, row) in enumerate(zip(ages, rows, strict=True), 1)
    )


def offer(*events, plan=PLAN, equipment=EQUIPMENT, **context):
    return propose(
        *events, context=replace(UPCOMING, prescription=plan, **context), equipment=equipment
    )


@pytest.mark.parametrize(
    ("duration", "increment"),
    [(0, 0), (4, 0), (5, 1), (20, 4), (24, 4), (25, 5), (30, 5), (58, 2), (60, 0), (65, 0)],
)
def test_duration_increment_uses_exact_floor_and_remaining_time(duration, increment):
    plan = replace(PLAN, target_min=1)
    rows = [(duration, 50)] * (1 if duration == 0 else 3)
    result = offer(*history(*rows, plan=plan, loads=(60, 70)), plan=plan)
    assert result.slots[0].actual.quantity == duration
    assert result.slots[0].baseline.quantity == min(duration, 60)
    assert result.slots[0].baseline.status is (
        TargetStatus.PROVISIONAL if duration < 1 else TargetStatus.ESTABLISHED
    )
    if increment:
        candidate = next(
            item for item in result.timed_candidates if item.change.affected_slots == (1,)
        )
        assert candidate.increment_seconds == increment
        assert candidate.change.targets[0].quantity == duration + increment
        assert candidate.change.targets[0].target_rir is None
        assert candidate.change.targets[0].loading.external_weight_kg == 60
    else:
        assert all(item.change.affected_slots != (1,) for item in result.timed_candidates)
        assert codes(result, 1) & {"duration_increment_zero", "duration_ceiling_reached"}


@pytest.mark.parametrize(
    ("durations", "allowed"),
    [
        ((20,), False),
        ((20, 20), False),
        ((20, 20, 20), True),
        ((20, 22, 24), True),
        ((21, 20, 22), False),
    ],
)
def test_duration_progression_requires_three_nondecreasing_current_records(durations, allowed):
    # Keep an established working baseline for the multi-record below-floor cases.
    prefix = (10, 30) if len(durations) > 1 else ()
    result = offer(*history(*[(item, 60) for item in (*prefix, *durations)]))
    assert result.scope is ProposalScope.ORDINARY
    assert result.slots[0].actual.assessment.estimated_capacity is None
    assert result.slots[0].baseline.quantity == durations[-1]
    assert result.slots[0].baseline.status is TargetStatus.PROVISIONAL
    assert (result.change is not None) is allowed
    if allowed:
        assert result.change.action is Action.INCREASE_TIME
        assert result.change.affected_slots == (1,)
        assert result.change.reason == "controlled_below_minimum_duration_attempt"
        assert quantities(result) == (durations[-1] + 4, 60)
        assert result.proposed_targets[0].status is TargetStatus.PROVISIONAL
    else:
        assert quantities(result) == (durations[-1], 60)
    assert all(item.target_rir is None for item in result.proposed_targets)
    assert not result.repetition_candidates


@pytest.mark.parametrize("bad_duration", [None, -1, True, 40.5, "40", float("nan")])
def test_invalid_or_missing_duration_leaves_only_the_affected_slot_unresolved(bad_duration):
    events = history((35, 38), (36, 39), (bad_duration, 40))
    result = offer(*events)
    assert result.slots[0].actual.quantity is None
    assert result.slots[0].actual.quantity_state.value == (
        "missing" if bad_duration is None else "invalid"
    )
    assert result.change.affected_slots == (2,)
    assert quantities(result) == (None, 45)


def test_timed_records_ignore_irrelevant_reps_and_rir_even_at_full_ceiling():
    events = history((60, 60), (60, 60))
    first = recorded(recorded(events[0], rir=99, repetitions="bad"), index=1, rir=True)
    result = offer(first, events[1])
    assert result.change.action is Action.INCREASE_WEIGHT
    assert result.change.corroboration.sets == ()
    assert quantities(result) == (30, 30)
    assert all(item.target_rir is None for item in result.proposed_targets)


@pytest.mark.parametrize(
    ("duration", "medians", "references"),
    [
        ((34, 36, 38), (34, 38), ([11], [31])),
        ((31, 34, 36, 38), (Fraction(65, 2), 37), ([11, 21], [31, 41])),
        ((30, 32, 34, 36, 40), (31, 38), ([11, 21], [41, 51])),
    ],
)
def test_ranking_medians_and_confirmation_evidence_have_separate_windows(
    duration, medians, references
):
    result = offer(*history(*[(value, 60) for value in duration]))
    (candidate,) = result.timed_candidates
    (comparison,) = candidate.comparisons
    assert (comparison.earlier.quantity, comparison.later.quantity) == medians
    assert (set_ids(comparison.earlier_evidence), set_ids(comparison.later_evidence)) == references
    assert candidate.relative_improvements == (Fraction(medians[1] - medians[0]) / medians[0],)
    assert set_ids(candidate.change.evidence) == [
        10 * (i + 1) + 1 for i in range(len(duration) - 3, len(duration))
    ]


@pytest.mark.parametrize(
    ("rows", "order"),
    [
        (((30, 48), (33, 50), (36, 55)), (1, 2)),
        (((40, 40), (40, 40), (40, 41)), (2, 1)),
        (((32, 32), (33, 33), (34, 34)), (1, 2)),
    ],
)
def test_duration_ranking_uses_relative_then_slot_order(rows, order):
    result = offer(*history(*rows))
    assert [candidate.change.affected_slots[0] for candidate in result.timed_candidates] == list(
        order
    )
    assert result.change.affected_slots == (order[0],)
    other = order[1] - 1
    assert result.proposed_targets[other].quantity == rows[-1][other]


def test_zero_earlier_median_is_undefined_and_cannot_settle_competing_improvements():
    plan = replace(PLAN, target_min=10)
    result = offer(*history((0, 30), (10, 31), (20, 32), plan=plan), plan=plan)
    assert [item.relative_improvements for item in result.timed_candidates] == [
        (None,),
        (Fraction(1, 15),),
    ]
    assert result.change is None
    assert "duration_ranking_unresolved" in codes(result)
    assert quantities(result) == (20, 32)


def test_earlier_same_day_ranking_disagreement_cannot_choose_a_favorable_witness():
    plan = replace(PLAN, target_min=15)
    events = (
        observation(1, 12, (10, 23), start=time(9), plan=plan),
        observation(2, 12, (18, 23), start=time(17), plan=plan),
        *tuple(
            observation(i, age, row, plan=plan)
            for i, age, row in (
                (3, 8, (20, 25)),
                (4, 4, (22, 35)),
                (5, 0, (25, 37)),
            )
        ),
    )
    result = offer(*events, plan=plan)
    assert result.change is None
    assert "duration_ranking_unresolved" in codes(result)
    first, second = result.timed_candidates
    assert (
        min(first.relative_improvements)
        < second.relative_improvements[0]
        < max(first.relative_improvements)
    )
    assert set_ids(first.change.evidence) == [31, 41, 51]
    assert set_ids(first.comparisons[0].earlier_evidence) == [11, 31]
    assert set_ids(first.comparisons[1].earlier_evidence) == [21, 31]


def test_unequal_latest_day_duration_cannot_hide_a_weaker_result():
    older = history((30, 60), (32, 60), ages=(8, 4))
    morning = observation(3, durations=(33, 60), start=time(9))
    evening = observation(4, durations=(38, 60), start=time(17))
    result = offer(*older, morning, evening)
    assert result.change is None
    assert quantities(result) == (38, 60)
    assert "same_day_duration_support_disagrees" in codes(result, 1)


def test_earlier_compatible_missing_slot_is_provisional_with_original_identity():
    first, second, latest = history((35, 38), (36, 39), (37, 40))
    result = offer(first, second, partial(latest))
    assert result.change.affected_slots == (1,)
    assert result.slots[1].actual is None
    target = result.proposed_targets[1]
    assert target.status is TargetStatus.PROVISIONAL and target.quantity == 39
    assert target.reason == "prior_compatible_missing_slot_source"
    assert target.evidence.sets == (second.sets[1].source,)
    assert all(item.change.affected_slots != (2,) for item in result.timed_candidates)


def test_repeated_timed_failures_without_an_established_baseline_require_review():
    result = offer(*history((20, 40), (20, 40), (20, 40)))
    assert result.change.affected_slots == (2,)
    assert result.slots[0].actual.quantity == 20
    assert result.proposed_targets[0] is None
    assert "manual_baseline_review" in codes(result, 1)


@pytest.mark.parametrize(
    ("load", "equipment", "action", "target_setting", "nominal"),
    [
        (50, EquipmentCapabilities(5), Action.INCREASE_WEIGHT, (55, 0), None),
        (body(), EQUIPMENT, Action.INCREASE_WEIGHT, (7.5, 0), (85, Fraction(175, 2))),
        (assisted(30), EQUIPMENT, Action.REDUCE_ASSISTANCE, (0, 25), (50, 55)),
        (assisted(20, added=5), EQUIPMENT, Action.REDUCE_ASSISTANCE, (5, 15), (65, 70)),
    ],
)
def test_two_complete_ceiling_executions_change_the_common_setting_only(
    load, equipment, action, target_setting, nominal
):
    events = history((60, 63), (61, 60), loads=(load, load))
    one = offer(events[-1], equipment=equipment)
    assert one.change is None and "load_confirmation_dates_insufficient" in codes(one)
    result = offer(*events, equipment=equipment)
    assert result.change.action is action
    assert result.change.affected_slots == (1, 2)
    assert quantities(result) == (30, 30)
    assert set_ids(result.load_confirmation) == [11, 12, 21, 22]
    assert len(result.load_confirmation_dates) == 2
    assert not result.timed_candidates
    for number, item in enumerate(result.change.targets):
        assert item.target_rir is None
        assert (item.loading.external_weight_kg, item.loading.assistance_kg) == target_setting
        if nominal is None:
            assert item.conditional_loading is None
        else:
            condition = item.conditional_loading
            assert (condition.original_nominal_kg, condition.proposed_nominal_kg) == nominal
            assert condition.reference_source == events[-1].sets[number].source
            assert condition.reference_body_mass_kg == 80
            assert item.loading.body_mass_kg is None


@pytest.mark.parametrize(
    ("loads", "equipment", "reason"),
    [
        ((50, 50), EquipmentCapabilities(5.01), "external_weight_change_cap_exceeded"),
        (
            (50, 50),
            EquipmentCapabilities(5, available_weights_kg=frozenset({50})),
            "proposed_external_weight_unavailable",
        ),
        ((60, 55), MIXED, "unequal_timed_working_loads"),
        ((body(), body(10)), EQUIPMENT, "unequal_timed_working_loads"),
        ((body(), 60), EQUIPMENT, "mixed_load_conventions"),
        ((assisted(5),) * 2, EQUIPMENT, "zero_assistance_requires_manual_confirmation"),
        ((assisted(40),) * 2, EQUIPMENT, "nominal_load_change_cap_exceeded"),
        ((assisted(),) * 2, EquipmentCapabilities(2.5), "assistance_step_missing"),
        ((body(mass=None),) * 2, EQUIPMENT, "body_mass_missing"),
        ((assisted(None),) * 2, EQUIPMENT, "assistance_setting_unknown"),
    ],
)
def test_timed_load_capability_and_transition_limits(loads, equipment, reason):
    result = offer(*history((60, 60), (60, 60), loads=loads), equipment=equipment)
    assert result.change is None
    assert reason in codes(result)


def test_unequal_settings_and_unavailable_equipment_keep_independent_duration_usable():
    result = offer(
        *history((40, 60), (40, 60), (40, 60), loads=(60, 55)),
        equipment=EquipmentCapabilities(),
    )
    assert result.change.action is Action.INCREASE_TIME
    assert result.change.affected_slots == (1,)
    assert quantities(result) == (45, 60) and weights(result) == (60, 55)


@pytest.mark.parametrize(
    ("mode", "spread", "expected"),
    [
        ("ceiling", 0.8, True),
        ("ceiling", 0.9, False),
        ("duration", 0.8, True),
        ("duration", 0.9, False),
    ],
)
def test_timed_confirmation_checks_the_full_mass_spread(mode, spread, expected):
    n = 2 if mode == "ceiling" else 3
    duration = 60 if mode == "ceiling" else 40
    masses = (80 - spread, 79.5, 80) if n == 3 else (80 - spread, 80)
    events = tuple(
        observation(
            i, (n - i) * 4, (duration, duration), loads=(body(mass=kg), body(mass=kg + 0.5))
        )
        for i, kg in enumerate(masses, 1)
    )
    # Keep both slots on the same compatibility boundary without combining their snapshots.
    result = offer(*events)
    assert (result.change is not None) is expected
    if expected and mode == "ceiling":
        assert tuple(
            item.conditional_loading.reference_body_mass_kg for item in result.change.targets
        ) == (80, 80.5)
        assert all(item.loading.body_mass_kg is None for item in result.change.targets)
    if expected and mode == "duration":
        assert result.change.action is Action.INCREASE_TIME
    if not expected:
        assert quantities(result) == (duration, duration)


@pytest.mark.parametrize(
    ("middle", "reason"),
    [
        ("partial", "load_requires_complete_execution"),
        ("weak", "timed_load_requires_ceiling"),
        ("setting", "working_load_vector_changed"),
        ("change", "prescription_changed"),
        ("omitted", "omission"),
    ],
)
def test_complete_timed_load_cannot_bridge_a_relevant_interruption(middle, reason):
    first, intervening, last = history((60, 60), (60, 60), (60, 60))
    if middle == "partial":
        intervening = partial(intervening)
    elif middle == "weak":
        intervening = recorded(intervening, duration_seconds=59)
    elif middle == "setting":
        intervening = observation(2, 4, (60, 60), loads=(55, 55))
    elif middle == "change":
        intervening = observation(2, 4, (60, 60), plan=replace(PLAN, target_min=35))
    else:
        intervening = omission(2, 4, context=intervening.context)
    result = offer(first, intervening, last)
    assert result.change is None
    if middle == "change":
        assert any(
            barrier.code == reason
            for day in result.history.performance.measured_days
            for barrier in day.barriers
        )
    else:
        assert reason in codes(result)
    assert not result.load_confirmation_dates


@pytest.mark.parametrize(
    ("morning_duration", "distinct_time", "older", "allowed"),
    [
        (60, True, False, False),
        (59, True, True, False),
        (60, False, True, False),
        (60, True, True, True),
    ],
)
def test_same_day_timed_load_preserves_all_observations_and_counts_only_one_date(
    morning_duration, distinct_time, older, allowed
):
    morning = observation(2, durations=(morning_duration, 60), start=time(9))
    evening = observation(3, durations=(60, 60), start=time(17 if distinct_time else 9))
    events = (observation(1, 4, (60, 60)), morning, evening) if older else (morning, evening)
    result = offer(*events)
    assert (result.change is not None) is allowed
    if allowed:
        assert len(result.load_confirmation_dates) == 2
        assert set_ids(result.load_confirmation) == [11, 12, 21, 22, 31, 32]
    if not distinct_time:
        assert "observation_order_unresolved" in codes(result)


@pytest.mark.parametrize("known_extra", (False, True))
def test_complete_timed_load_allows_only_unambiguously_attributed_extra_sets(known_extra):
    first, last = history((60, 60), (60, 60))
    extra = replace(
        last.sets[0],
        source=SetSource(last.source, 23, 3),
        slot_hint=WorkingSlot(Attribution.CONFIRMED, 3) if known_extra else WorkingSlot(),
    )
    result = offer(first, replace(last, sets=(*last.sets, extra)))
    assert (result.change is not None) is known_extra


@pytest.mark.parametrize(
    ("load", "equipment", "action", "setting"),
    [
        (50, EquipmentCapabilities(5), Action.REDUCE_WEIGHT, (45, 0)),
        (body(10), EQUIPMENT, Action.REDUCE_WEIGHT, (7.5, 0)),
        (assisted(30), EQUIPMENT, Action.INCREASE_ASSISTANCE, (0, 35)),
    ],
)
def test_timed_persistent_reduction_changes_only_affected_slots(load, equipment, action, setting):
    plan = replace(PLAN, target_min=45)
    events = history((55, 49), (55, 50), (43, 51), (43, 52), loads=(load, load), plan=plan)
    result = offer(*events, equipment=equipment, plan=plan)
    assert result.change.action is action and result.change.affected_slots == (1,)
    assert quantities(result) == (45, 52)
    assert result.proposed_targets[1].loading == events[-1].sets[1].load
    (target,) = result.change.targets
    assert (target.loading.external_weight_kg, target.loading.assistance_kg) == setting
    assert set_ids(target.evidence) == [11, 21, 31, 41]
    assert not result.timed_candidates and target.target_rir is None


@pytest.mark.parametrize(
    ("values", "equipment", "limitation"),
    [
        ((55, 55, 43), EQUIPMENT, "confirmed_regression_no_increase"),
        ((55, 55, 48, 48), EQUIPMENT, "repeated_minimum_failure_not_confirmed"),
        ((55, 55, 43, 43), EquipmentCapabilities(), "external_weight_step_missing"),
        ((55, 55, 43, 43), EquipmentCapabilities(5.1), "external_weight_change_cap_exceeded"),
        (
            (55, 55, 43, 43),
            EquipmentCapabilities(5, available_weights_kg=frozenset({50})),
            "proposed_external_weight_unavailable",
        ),
        ((60, 60, 43, 43), EQUIPMENT, "unresolved_severe_regression"),
    ],
)
def test_timed_reduction_respects_regression_priority_and_verified_easier_setting(
    values, equipment, limitation
):
    plan = replace(PLAN, target_min=45)
    result = offer(
        *history(*[(value, 50) for value in values], loads=(50, 50), plan=plan),
        equipment=equipment,
        plan=plan,
    )
    assert result.change is None
    assert limitation in codes(result)
    if limitation == "unresolved_severe_regression":
        assert quantities(result) == (None, None)


def test_incompatible_timed_reduction_actions_require_manual_review():
    plan = replace(PLAN, target_min=45)
    events = history((55, 55), (55, 55), (43, 43), (43, 43), loads=(60, assisted()), plan=plan)
    result = offer(*events, plan=plan)
    assert result.change is None
    assert "mixed_reduction_actions_require_manual_review" in codes(result)
    assert quantities(result) == (43, 43)


def test_expired_severe_timed_evidence_still_requires_baseline_review():
    plan = replace(PLAN, target_min=40)
    older = history((60, 50), (60, 50), (40, 50), ages=(16, 12, 8), plan=plan)
    more_recent = tuple(
        observation(i, age, (44, 49 + i - 4), plan=plan) for i, age in enumerate((-9, -29, -49), 4)
    )
    as_of = AS_OF + timedelta(days=49)
    result = offer(*older, *more_recent, plan=plan, as_of=as_of, scheduled_date=as_of)
    assert result.scope is ProposalScope.BASELINE_REVIEW
    assert "severe_history_needs_baseline_review" in codes(result)
    assert result.change is None and quantities(result) == (None, None)


def test_persistent_local_timed_plateau_does_not_block_independent_slot():
    result = offer(
        *history((40, 37), (40, 39), (40, 42), (40, 44), (40, 46), ages=(24, 18, 12, 6, 0))
    )
    assert "persistent_set_plateau" in codes(result, 1)
    assert result.change.action is Action.INCREASE_TIME
    assert result.change.affected_slots == (2,)
    assert quantities(result) == (40, 51)


@pytest.mark.parametrize(
    ("ages", "allowed"),
    [((42, 21, 0), True), ((43, 21, 0), False), ((56, 35, 14), True), ((57, 36, 15), False)],
)
def test_timed_history_respects_approved_age_and_gap_boundaries(ages, allowed):
    result = offer(*history((40, 60), (40, 60), (40, 60), ages=ages))
    assert (result.change is not None) is allowed


def test_timed_analytical_window_is_bounded_and_result_is_immutable_and_deterministic():
    events = history((43, 60), (31, 60), (33, 60), (35, 60), (37, 60), (39, 60))
    result = offer(*events)
    assert result == offer(*reversed(events))
    (candidate,) = result.timed_candidates
    (comparison,) = candidate.comparisons
    assert set_ids(comparison.earlier_evidence) == [21, 31]
    with pytest.raises(FrozenInstanceError):
        candidate.increment_seconds = 42
    with pytest.raises(ValueError, match="tuple"):
        replace(result, timed_candidates=list(result.timed_candidates))


def test_timed_scope_defers_configured_deload_unresolved_return_and_not_started():
    first, second = history((40, 60), (45, 60))
    deload = observation(3, durations=(25, 30), phase=HistoricalPhase.DELOAD)
    for result, scope in (
        (offer(first, second, phase=ScheduledPhase.DELOAD), ProposalScope.DELOAD_DEFERRED),
        (offer(first, deload), ProposalScope.RETURN_DEFERRED),
        (offer(first, second, phase=ScheduledPhase.NOT_STARTED), ProposalScope.PHASE_DEFERRED),
    ):
        assert result.scope is scope
        assert result.change is None and quantities(result) == (None, None)


@pytest.mark.parametrize("age", [56, 57])
def test_timed_missing_slot_provisional_source_cannot_cross_expiry_or_continuity_gap(age):
    earlier = observation(1, age, (40, 45))
    result = offer(earlier, partial(observation(2)))
    assert result.change is None
    assert result.slots[1].actual is None and result.proposed_targets[1] is None


def test_timed_progression_does_not_combine_slots_across_different_setting_changes():
    first, second = history((40, 40), (40, 40), ages=(8, 4))
    latest = observation(3, durations=(40, 40), loads=(60, 55))
    result = offer(first, second, latest)
    assert result.change.affected_slots == (1,)
    assert quantities(result) == (45, 40)
    assert "duration_confirmation_dates_insufficient" in codes(result, 2)


@pytest.mark.parametrize("gap", [21, 22])
def test_timed_latest_to_scheduled_gap_uses_the_upcoming_date(gap):
    result = offer(
        *history((40, 60), (40, 60), (40, 60)),
        scheduled_date=AS_OF + timedelta(days=gap),
    )
    assert (result.change is not None) is (gap == 21)
    if gap == 22:
        assert "continuation_gap_exceeded" in codes(result)
