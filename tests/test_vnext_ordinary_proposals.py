from dataclasses import FrozenInstanceError, replace
from datetime import time, timedelta

import pytest

from metrics.vnext_history import select_history
from metrics.vnext_history_assessment import analyze_set_history
from metrics.vnext_ordinary_proposals import propose_ordinary_progression
from metrics.vnext_performance import assess_history
from models.progression_vnext.context import (
    EquipmentCapabilities,
    HistoricalPhase,
    LoadProgrammingIntent,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
)
from models.progression_vnext.evidence import Attribution, SetSource, WorkingSlot
from models.progression_vnext.proposal import ProposalScope
from models.progression_vnext.recommendation import Action, TargetStatus
from models.set_load import SetLoad
from test_vnext_history import AS_OF, CONTEXT, POSITION, PRESCRIPTION, UPCOMING, execution, omission
from test_vnext_history_assessment import severe_events
from test_vnext_performance import partial, recorded

EQUIPMENT = EquipmentCapabilities(weight_increment_kg=2.5)
MIXED = replace(EQUIPMENT, programming_intent=LoadProgrammingIntent.INCIDENTAL)


def logged(
    session, age=0, *, quantities=(10, 12), reserves=(3, 2), loads=None, context=None, start=None
):
    context = context or replace(
        CONTEXT, prescription=replace(PRESCRIPTION, set_count=len(quantities))
    )
    loads = loads if loads is not None else (60,) * len(quantities)
    sample = execution(session, age, context=context, start=start)
    sets = tuple(
        replace(
            sample.sets[0],
            source=SetSource(sample.source, session * 10 + slot, slot),
            repetitions=qty,
            rir=rir,
            load=SetLoad("external", load) if isinstance(load, (int, float)) else load,
        )
        for slot, (qty, rir, load) in enumerate(zip(quantities, reserves, loads, strict=True), 1)
    )
    return replace(sample, sets=sets)


def repeated(*quantities, reserves=None, age_step=4):
    reserves = reserves or (2,) * len(quantities)
    return tuple(
        logged(i, (len(quantities) - i) * age_step, quantities=(qty, 12), reserves=(rir, 2))
        for i, (qty, rir) in enumerate(zip(quantities, reserves, strict=True), 1)
    )


def ceilings(*, loads=(60, 60), reserves=None):
    n = len(loads)
    return tuple(
        logged(i, age, quantities=(12,) * n, reserves=reserves or (2,) * n, loads=loads)
        for i, age in ((1, 4), (2, 0))
    )


def propose(*events, context=UPCOMING, equipment=EQUIPMENT):
    selection = select_history(replace(context, equipment=equipment), events)
    return propose_ordinary_progression(analyze_set_history(assess_history(selection)))


def codes(result, slot=None):
    return {entry.reason for entry in result.limits if slot is None or entry.working_slot == slot}


def set_ids(refs):
    return [source.set_id for source in refs.sets]


def quantities(result):
    return tuple(item.quantity if item is not None else None for item in result.proposed_targets)


def weights(result):
    return tuple(
        item.loading.external_weight_kg if item is not None else None
        for item in result.proposed_targets
    )


def test_one_additional_reserve_record_offers_only_one_rep_at_same_setting():
    result = propose(
        logged(1, quantities=(10, 10), reserves=(3, 3)), equipment=EquipmentCapabilities()
    )
    assert result.change.action is Action.INCREASE_REPS
    assert result.change.affected_slots == (1,)
    assert quantities(result) == (11, 10) and weights(result) == (60, 60)
    assert result.proposed_targets[0].target_rir == 2
    assert result.slots[0].actual.quantity == result.slots[0].baseline.quantity == 10
    assert set_ids(result.change.evidence) == [11]
    assert [item.change.affected_slots for item in result.repetition_candidates] == [(1,), (2,)]


def test_repetition_ranking_uses_greatest_reliably_supported_reserve():
    result = propose(logged(1, quantities=(10, 10), reserves=(3, 5)))
    assert result.change.affected_slots == (2,)
    assert [item.reliable_additional_reserve for item in result.repetition_candidates] == [3, 1]
    assert quantities(result) == (10, 11)


@pytest.mark.parametrize(
    "observations,reserves,expected",
    [
        ((10, 10), None, False),
        ((10, 10, 10), None, True),
        ((8, 9, 10), None, True),
        ((10, 9, 10), None, False),
        ((9, 9, 10), (1, 2, 2), False),
        ((9, 9, 10), (None, 2, 2), False),
        ((11, 9, 9, 10), None, True),
    ],
)
def test_exact_reserve_needs_latest_three_contiguous_nondecreasing_records(
    observations, reserves, expected
):
    result = propose(*repeated(*observations, reserves=reserves))
    assert (result.change is not None) is expected
    if expected:
        assert result.change.reason == "consecutive_target_reserve"
        assert quantities(result) == (observations[-1] + 1, 12)
        assert len(result.change.evidence.executions) == 3


def test_same_day_weaker_quantity_is_not_hidden_for_repetition_progression():
    morning = logged(1, quantities=(9, 12), start=time(9))
    evening = logged(2, quantities=(10, 12), start=time(17))
    result = propose(morning, evening)
    assert result.change is None
    assert quantities(result) == (10, 12)
    assert "same_day_repetition_support_disagrees" in codes(result, 1)


@pytest.mark.parametrize("recorded_quantity", (12, 14))
def test_ceiling_and_above_ceiling_leave_raw_quantity_and_cap_prospective_maintenance(
    recorded_quantity,
):
    result = propose(logged(1, quantities=(recorded_quantity, 12)))
    assert result.change is None
    assert quantities(result) == (12, 12)
    assert result.slots[0].actual.quantity == recorded_quantity
    assert "repetition_ceiling_reached" in codes(result, 1)


@pytest.mark.parametrize(
    "values,reserves,quantity,changes",
    [
        ((6, 6, 6), (3, 3, 3), 7, True),
        ((5, 6, 6), (3, 3, 3), 7, True),
        ((6, 6), (3, 3), 6, False),
        ((6, 6, 6), (3, 3, 2), 6, False),
        ((7, 6, 6), (3, 3, 3), 6, False),
    ],
)
def test_below_minimum_uses_stable_or_improving_support_and_never_clamps_floor(
    values, reserves, quantity, changes
):
    result = propose(*repeated(*values, reserves=reserves))
    assert (result.change is not None) is changes
    assert quantities(result) == (quantity, 12)
    assert result.slots[0].actual.quantity == 6
    assert result.proposed_targets[0].status is TargetStatus.PROVISIONAL
    if changes:
        assert result.change.reason == "controlled_below_minimum_attempt"


def test_missing_reserve_is_local_and_keeps_a_provisional_recorded_quantity():
    result = propose(logged(1, quantities=(10, 10), reserves=(None, 3)))
    assert result.change.affected_slots == (2,)
    assert quantities(result) == (10, 11)
    assert result.proposed_targets[0].status is TargetStatus.PROVISIONAL
    assert "repetition_requires_target_reserve" in codes(result, 1)


def test_a_local_persistent_plateau_does_not_remove_the_independent_candidate():
    events = tuple(
        logged(i, (5 - i) * 6, quantities=(10, 6 + i), reserves=(3, 3)) for i in range(1, 6)
    )
    result = propose(*events)
    assert result.change.affected_slots == (2,)
    assert "persistent_set_plateau" in codes(result, 1)
    assert "persistent_exercise_plateau" not in codes(result)
    assert quantities(result) == (10, 12)


def test_a_relevant_historical_regression_restricts_exercise_increases():
    result = propose(
        *repeated(11, 11, 9, reserves=(2, 2, 2))[:-1],
        logged(3, quantities=(9, 10), reserves=(2, 4)),
    )
    assert result.change is None
    assert "confirmed_regression_no_increase" in codes(result)
    assert quantities(result) == (9, 10) and weights(result) == (60, 60)


@pytest.mark.parametrize(
    "prior,allowed",
    [
        ((), False),
        (((10, 3),), False),
        (((10, 3), (10, 3)), True),
        (((10, 2), (10, 2)), False),
        (((9, 5), (9, 5)), False),
        (((11, 2), (11, 2)), True),
        (((10, None), (10, 3)), False),
    ],
)
def test_high_rir_requires_two_earlier_reliable_witnesses_for_the_same_rep(prior, allowed):
    observations = (*prior, (10, 6))
    result = propose(
        *repeated(*(qty for qty, _ in observations), reserves=tuple(rir for _, rir in observations))
    )
    assert (result.change is not None) is allowed
    if allowed:
        assert set_ids(result.change.corroboration) == [11, 21]
        assert quantities(result) == (11, 12)
    else:
        assert "high_rir_repetition_corroboration_missing" in codes(result, 1)


def test_retaining_rir_five_and_rejecting_inferred_high_rir():
    allowed = propose(logged(1, reserves=(5, 2)))
    assert allowed.change.action is Action.INCREASE_REPS
    result = propose(recorded(logged(1, reserves=(6, 2)), is_warmup=None))
    assert result.change is None
    assert result.slots[0].baseline is None


def test_high_rir_cannot_outrank_stronger_verified_additional_reserve():
    earlier = tuple(
        logged(i, age, quantities=(10, 10), reserves=(3, 4)) for i, age in ((1, 8), (2, 4))
    )
    result = propose(*earlier, logged(3, quantities=(10, 10), reserves=(6, 4)))
    assert result.change.affected_slots == (2,)
    lower = result.repetition_candidates[1]
    assert lower.reliable_additional_reserve == 1
    assert set_ids(lower.change.corroboration) == [11, 21]


def test_high_rir_witness_dates_cannot_be_duplicated_or_taken_from_another_setting():
    doubled = (
        logged(1, 4, start=time(9)),
        logged(2, 4, start=time(17)),
        logged(3, reserves=(6, 2)),
    )
    changed_load = (logged(1, 8, loads=(55, 60)), logged(2, 4), logged(3, reserves=(6, 2)))
    for history in (doubled, changed_load):
        result = propose(*history)
        assert result.change is None and "high_rir_repetition_corroboration_missing" in codes(
            result
        )


def test_older_missing_slot_is_provisional_and_never_enters_a_change_or_complete_confirmation():
    older = logged(1, 4, quantities=(12, 12), reserves=(3, 3))
    recent = partial(logged(2, quantities=(10, 12), reserves=(3, 3)))
    result = propose(older, recent)
    assert result.change.affected_slots == (1,)
    assert result.slots[1].actual is None
    target = result.proposed_targets[1]
    assert (target.quantity, target.status, target.reason) == (
        12,
        TargetStatus.PROVISIONAL,
        "prior_compatible_missing_slot_source",
    )
    assert set_ids(target.evidence) == [12]
    assert result.load_confirmation.sets == ()


@pytest.mark.parametrize("older_age", (4, 57))
def test_unattributed_or_expired_missing_slot_sources_remain_unresolved(older_age):
    older = logged(1, older_age, quantities=(12, 12))
    newer = logged(2)
    if older_age == 57:
        newer = partial(newer)
    else:
        newer = replace(newer, sets=newer.sets[:1])
    result = propose(older, newer)
    assert result.slots[1].actual is None and result.proposed_targets[1] is None


def test_two_actual_complete_external_executions_change_one_step_and_reset_affected_sets():
    first, last = ceilings()
    last = recorded(last, repetitions=14)
    result = propose(first, last)
    assert result.change.action is Action.INCREASE_WEIGHT
    assert result.change.affected_slots == (1, 2)
    assert weights(result) == (62.5, 62.5) and quantities(result) == (8, 8)
    assert set_ids(result.load_confirmation) == [11, 12, 21, 22]
    assert not result.repetition_candidates
    assert all(item.target_rir == 2 for item in result.proposed_targets)
    assert propose(last).change is None


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "invalid",
        "reserve",
        "range",
        "incomplete_intervention",
        "setting",
        "same_day",
        "same_day_weaker",
        "incompatible_intervention",
        "gap",
    ],
)
def test_actual_complete_load_confirmation_rejects_relevant_interruption(kind):
    first, latest = ceilings()
    history = (first, latest)
    if kind == "missing":
        history = (first, partial(latest))
    elif kind == "invalid":
        history = (first, recorded(latest, index=1, rir=True))
    elif kind == "reserve":
        history = (first, recorded(latest, index=1, rir=1))
    elif kind == "range":
        history = (recorded(first, index=1, repetitions=11), latest)
    elif kind == "incomplete_intervention":
        history = (first, partial(logged(3, 2, quantities=(12, 12))), latest)
    elif kind == "setting":
        history = (recorded(first, index=1, load=SetLoad("external", 57.5)), latest)
    elif kind == "same_day":
        observed = (
            logged(1, quantities=(12, 12), start=time(9)),
            logged(2, quantities=(12, 12), start=time(17)),
        )
        history = observed
    elif kind == "same_day_weaker":
        history = (
            first,
            logged(3, quantities=(12, 11), start=time(9)),
            logged(2, quantities=(12, 12), start=time(17)),
        )
    elif kind == "incompatible_intervention":
        changed = replace(CONTEXT, prescription=replace(PRESCRIPTION, target_max=13))
        history = (first, logged(3, 2, quantities=(12, 12), context=changed), latest)
    else:
        history = (logged(1, 22, quantities=(12, 12)), latest)
    result = propose(*history)
    assert result.change is None or result.change.action is not Action.INCREASE_WEIGHT
    assert result.load_confirmation.sets == ()
    assert "load_confirmation_dates_insufficient" in codes(result)
    if kind == "incompatible_intervention":
        assert "prescription_changed" in codes(result)
        assert "severe_history_needs_baseline_review" not in codes(result)


def test_complete_confirmation_dates_preserve_all_three_slot_records_and_group_same_day():
    context = replace(UPCOMING, prescription=replace(PRESCRIPTION, set_count=3))
    earlier = logged(1, 4, quantities=(12, 12, 12), reserves=(2, 2, 2))
    morning = logged(2, quantities=(12, 12, 12), reserves=(2, 2, 2), start=time(9))
    evening = logged(3, quantities=(12, 12, 12), reserves=(2, 2, 2), start=time(17))
    result = propose(earlier, morning, evening, context=context)
    assert result.change.action is Action.INCREASE_WEIGHT
    assert quantities(result) == (8, 8, 8)
    assert weights(result) == (62.5, 62.5, 62.5)
    assert result.load_confirmation_dates == (AS_OF - timedelta(days=4), AS_OF)
    assert set_ids(result.load_confirmation) == [11, 12, 13, 21, 22, 23, 31, 32, 33]


def test_complete_load_confirmation_does_not_combine_independent_partial_dates():
    first, last = ceilings()
    missing_first = replace(
        first, sets=(replace(first.sets[1], slot_hint=WorkingSlot(Attribution.CONFIRMED, 2)),)
    )
    missing_second = partial(last)
    result = propose(missing_first, missing_second)
    assert result.change is None and result.load_confirmation.sets == ()


@pytest.mark.parametrize("known_extra", (False, True))
def test_complete_confirmations_allow_only_unambiguously_attributed_extras(known_extra):
    first, latest = ceilings()
    extra = replace(
        latest.sets[1],
        source=SetSource(latest.source, 23, 3),
        slot_hint=WorkingSlot(Attribution.CONFIRMED, 3) if known_extra else WorkingSlot(),
    )
    result = propose(first, replace(latest, sets=(*latest.sets, extra)))
    assert (
        result.change is not None and result.change.action is Action.INCREASE_WEIGHT
    ) is known_extra


@pytest.mark.parametrize(
    "weight,equipment,expected,reason",
    [
        (50, EquipmentCapabilities(5), 55, None),
        (50, EquipmentCapabilities(5.1), None, "external_weight_change_cap_exceeded"),
        (20, EQUIPMENT, None, "external_weight_change_cap_exceeded"),
        (60, EquipmentCapabilities(), None, "external_weight_step_missing"),
        (
            60,
            replace(EQUIPMENT, available_weights_kg=frozenset((60, 65))),
            None,
            "proposed_external_weight_unavailable",
        ),
        (
            60,
            replace(EQUIPMENT, available_weights_kg=frozenset((62.5,))),
            None,
            "current_external_weight_unavailable",
        ),
        (0, EQUIPMENT, None, "external_weight_nonpositive"),
        (2.1, EquipmentCapabilities(0.21), 2.31, None),
    ],
)
def test_external_weight_step_and_inclusive_cap_use_exact_equipment_values(
    weight, equipment, expected, reason
):
    result = propose(*ceilings(loads=(weight, weight)), equipment=equipment)
    if expected is not None:
        assert result.change.action is Action.INCREASE_WEIGHT and weights(result) == (
            expected,
            expected,
        )
    else:
        assert result.change is None and reason in codes(result)


@pytest.mark.parametrize("increment", (-1, 0, float("inf"), float("nan"), True))
def test_equipment_contract_rejects_invalid_increments(increment):
    with pytest.raises(ValueError):
        EquipmentCapabilities(increment)


def test_one_high_reserve_load_confirmation_needs_two_prior_supported_complete_dates():
    earliest = logged(3, 12, quantities=(12, 12), reserves=(3, 2))
    middle = logged(1, 6, quantities=(12, 12), reserves=(3, 2))
    high = logged(2, quantities=(12, 12), reserves=(6, 2))
    allowed = propose(earliest, middle, high)
    assert allowed.change.action is Action.INCREASE_WEIGHT
    assert set_ids(allowed.change.corroboration) == [31, 11]
    assert set_ids(allowed.load_confirmation) == [11, 12, 21, 22]
    for blocked in (
        (middle, high),
        (recorded(earliest, repetitions=11), middle, high),
        (recorded(earliest, load=SetLoad("external", 62.5)), middle, high),
    ):
        result = propose(*blocked)
        assert result.change is None and "high_rir_load_corroboration_missing" in codes(result)


def test_consecutive_high_rir_load_dates_can_share_independent_prior_confirmation_sources():
    events = tuple(
        logged(i, (4 - i) * 4, quantities=(12, 12), reserves=(rir, 2))
        for i, rir in enumerate((3, 3, 6, 7), 1)
    )
    result = propose(*events)
    assert result.change.action is Action.INCREASE_WEIGHT
    assert set_ids(result.change.corroboration) == [11, 21]
    assert set_ids(result.load_confirmation) == [31, 32, 41, 42]


@pytest.mark.parametrize(
    "loads,equipment,reason,affected,goal",
    [
        ((60, 55, 50), MIXED, None, 2, (60, 57.5, 50)),
        ((60, 58, 50), MIXED, "equalization_first_slot_anchor_exceeded", 3, (60, 58, 52.5)),
        (
            (60, 55, 50),
            replace(MIXED, available_weights_kg=frozenset((60, 55, 50, 52.5))),
            "proposed_external_weight_unavailable",
            3,
            (60, 55, 52.5),
        ),
        ((60, 50, 55), MIXED, "ascending_working_loads", None, (60, 50, 55)),
        ((60, 55, 65), MIXED, "ascending_working_loads", None, (60, 55, 65)),
        ((60, 55, 50), EQUIPMENT, "incidental_mixed_load_intent_unverified", None, (60, 55, 50)),
        (
            (60, 55, 50),
            replace(MIXED, programming_intent=LoadProgrammingIntent.DELIBERATE_MIXED),
            "incidental_mixed_load_intent_unverified",
            None,
            (60, 55, 50),
        ),
        (
            (60, 55, 50),
            replace(MIXED, weight_increment_kg=None),
            "external_weight_step_missing",
            None,
            (60, 55, 50),
        ),
    ],
)
def test_mixed_load_equalization_respects_intent_order_anchor_and_equipment(
    loads, equipment, reason, affected, goal
):
    context = replace(UPCOMING, prescription=replace(PRESCRIPTION, set_count=3))
    result = propose(*ceilings(loads=loads), context=context, equipment=equipment)
    assert weights(result) == goal
    if reason is not None:
        assert reason in codes(result)
    if affected is None:
        assert result.change is None
        assert quantities(result) == (12, 12, 12)
    else:
        assert result.change.action is Action.EQUALIZE_WEIGHT
        assert result.change.affected_slots == (affected,)
        assert quantities(result) == tuple(8 if i == affected else 12 for i in (1, 2, 3))


@pytest.mark.parametrize(
    "second_load", [SetLoad("bodyweight", 5, 80), SetLoad("assisted_bodyweight", 0, 80, 20)]
)
def test_unequal_bodyweight_and_assistance_settings_leave_ordinary_rep_path_available(second_load):
    load = SetLoad(second_load.load_type, 10, 80, second_load.assistance_kg)
    history = ceilings(loads=(load, second_load))
    result = propose(*history, equipment=MIXED)
    assert result.change is None and "unequal_bodyweight_settings" in codes(result)
    same = propose(logged(1, loads=(load, second_load)))
    assert same.change.action is Action.INCREASE_REPS
    assert same.proposed_targets[0].loading == load


def test_body_mass_gap_does_not_authorize_a_setting_change_or_erase_independent_reserve():
    body = SetLoad("bodyweight", 5)
    result = propose(logged(1, loads=(body, body)))
    assert result.change.action is Action.INCREASE_REPS
    assert result.proposed_targets[0].loading == body
    assert result.load_confirmation_dates == ()
    exact = propose(logged(1, loads=(body, body), reserves=(2, 2)))
    assert exact.change is None and "repetition_confirmation_dates_insufficient" in codes(exact)


def test_unknown_setting_does_not_fabricate_maintenance_or_block_independent_slot():
    result = propose(logged(1, quantities=(10, 10), reserves=(3, 3), loads=(None, 60)))
    assert result.change.affected_slots == (2,)
    assert quantities(result) == (None, 11)
    assert result.slots[0].actual.quantity == 10
    assert "recorded_target_unsupported" in codes(result, 1)


def reducing(*, weights=(60, 60), both=False):
    return tuple(
        logged(
            i,
            (4 - i) * 4,
            quantities=(qty, qty if both else 10),
            reserves=(2, 2 if both else 4),
            loads=weights,
        )
        for i, qty in enumerate((10, 10, 7, 7), 1)
    )


@pytest.mark.parametrize("both", (False, True))
def test_qualified_nonsevere_persistent_failure_reduces_only_affected_slots_one_step(both):
    result = propose(*reducing(weights=(50, 50), both=both), equipment=EquipmentCapabilities(5))
    assert result.change.action is Action.REDUCE_WEIGHT
    assert result.change.affected_slots == ((1, 2) if both else (1,))
    assert weights(result) == ((45, 45) if both else (45, 50))
    assert quantities(result) == ((8, 8) if both else (8, 10))
    assert set_ids(result.change.targets[0].evidence) == [11, 21, 31, 41]
    assert not result.repetition_candidates


@pytest.mark.parametrize(
    "observations,reserves,reason",
    [
        ((10, 10, 7), (2, 2, 2), "confirmed_regression_no_increase"),
        ((10, 10, 8, 8), (2, 2, 2, 2), "repeated_minimum_failure_not_confirmed"),
        ((7, 7, 6, 6), (3, 3, 2, 2), "external_reduction_baseline_not_established"),
        ((7, 7), (2, 2), "manual_baseline_review"),
        ((14, 14, 8, 7), (2, 2, 2, 2), "unresolved_severe_regression"),
    ],
)
def test_reduction_cannot_be_inferred_from_weak_or_higher_priority_evidence(
    observations, reserves, reason
):
    result = propose(*repeated(*observations, reserves=reserves))
    assert result.change is None
    assert reason in codes(result)
    if reason == "unresolved_severe_regression":
        assert result.scope is ProposalScope.BASELINE_REVIEW and quantities(result) == (None, None)


@pytest.mark.parametrize(
    "weight,equipment,reason",
    [
        (50, EquipmentCapabilities(5.1), "external_weight_change_cap_exceeded"),
        (
            50,
            EquipmentCapabilities(5, available_weights_kg=frozenset((50,))),
            "proposed_external_weight_unavailable",
        ),
        (50, EquipmentCapabilities(), "external_weight_step_missing"),
        (50, EquipmentCapabilities(50), "proposed_external_weight_nonpositive"),
        (0, EQUIPMENT, "external_weight_nonpositive"),
    ],
)
def test_unsupported_reduction_step_never_creates_a_load_target(weight, equipment, reason):
    result = propose(*reducing(weights=(weight, weight)), equipment=equipment)
    assert result.change is None and reason in codes(result, 1)
    assert weights(result) == (weight, weight)


def test_severe_history_baseline_review_cannot_authorize_increases_or_reductions():
    as_of = AS_OF + timedelta(days=49)
    target = replace(UPCOMING, as_of=as_of, scheduled_date=as_of)
    stable = tuple(
        logged(i, -days, quantities=(8, 10), reserves=(2, 4))
        for i, days in enumerate((9, 29, 49), 4)
    )
    result = propose(*severe_events(), *stable, context=target)
    assert result.scope is ProposalScope.BASELINE_REVIEW
    assert "severe_history_needs_baseline_review" in codes(result)
    assert result.change is None and quantities(result) == (None, None)


@pytest.mark.parametrize(
    "event,target,expected,code",
    [
        (
            logged(1, context=replace(CONTEXT, phase=HistoricalPhase.UNKNOWN)),
            UPCOMING,
            ProposalScope.BASELINE_REVIEW,
            "unknown_phase",
        ),
        (
            logged(1),
            replace(UPCOMING, prescription=replace(PRESCRIPTION, target_max=11)),
            ProposalScope.ADAPTATION_DEFERRED,
            "prescription_changed",
        ),
        (
            logged(
                1,
                context=replace(
                    CONTEXT,
                    position=replace(POSITION, exercise_position=2, preceding_exercise_ids=(22,)),
                ),
            ),
            UPCOMING,
            ProposalScope.ADAPTATION_DEFERRED,
            "order_changed",
        ),
        (omission(2), UPCOMING, ProposalScope.BASELINE_REVIEW, "omission"),
        (logged(1, 22), UPCOMING, ProposalScope.BASELINE_REVIEW, "continuation_gap_exceeded"),
        (logged(1, 57), UPCOMING, ProposalScope.BASELINE_REVIEW, "expired"),
        (
            logged(1),
            replace(UPCOMING, phase=ScheduledPhase.DELOAD),
            ProposalScope.DELOAD_DEFERRED,
            "deload_deferred",
        ),
        (
            logged(1),
            replace(UPCOMING, phase=ScheduledPhase.NOT_STARTED),
            ProposalScope.PHASE_DEFERRED,
            "phase_deferred",
        ),
        (
            logged(1),
            replace(UPCOMING, prescription=Prescription(2, 20, 40, MeasurementUnit.SECONDS)),
            ProposalScope.ADAPTATION_DEFERRED,
            "unit_changed",
        ),
    ],
)
def test_scope_and_phase_defer_before_any_ordinary_numbers(event, target, expected, code):
    result = propose(event, context=target)
    assert result.scope is expected
    assert result.change is None and quantities(result) == (None, None)
    assert code in codes(result)


def test_return_without_verified_block_context_requires_review_even_after_recorded_work():
    earlier = logged(1, 13)
    deload = logged(2, 5, loads=(40, 40), context=replace(CONTEXT, phase=HistoricalPhase.DELOAD))
    assert propose(earlier, deload).scope is ProposalScope.RETURN_DEFERRED
    assert propose(earlier, deload, partial(logged(3))).scope is ProposalScope.RETURN_DEFERRED
    returned = propose(earlier, deload, logged(3))
    assert returned.scope is ProposalScope.RETURN_DEFERRED and returned.change is None
    assert "upcoming_phase_context_unverified" in codes(returned)


def test_proposals_are_deterministic_and_nested_collections_are_immutable():
    events = ceilings()
    result = propose(*events)
    assert result == propose(*reversed(events))
    with pytest.raises(FrozenInstanceError):
        result.change.targets[0].quantity = 9
    with pytest.raises(ValueError, match="tuple"):
        replace(result.change, targets=list(result.change.targets))


def test_load_high_rir_witnesses_need_independent_dates():
    morning = logged(1, 4, quantities=(12, 12), reserves=(3, 2), start=time(9))
    evening = logged(2, 4, quantities=(12, 12), reserves=(3, 2), start=time(17))
    high = logged(3, quantities=(12, 12), reserves=(6, 2))
    result = propose(morning, evening, high)
    assert result.change is None
    assert "high_rir_load_corroboration_missing" in codes(result, 1)


def test_multiple_failed_slots_are_reduced_only_where_their_own_step_is_supported():
    equipment = EquipmentCapabilities(5, available_weights_kg=frozenset((45, 50, 60)))
    result = propose(*reducing(weights=(50, 60), both=True), equipment=equipment)
    assert result.change.action is Action.REDUCE_WEIGHT
    assert result.change.affected_slots == (1,)
    assert weights(result) == (45, 60) and quantities(result) == (8, 7)
    assert "proposed_external_weight_unavailable" in codes(result, 2)


@pytest.mark.parametrize(
    "loading,equipment,reason",
    [
        (SetLoad("bodyweight", 5, 80), EquipmentCapabilities(), "added_weight_step_missing"),
        (SetLoad("assisted_bodyweight", 0, 80, 20), EQUIPMENT, "assistance_step_missing"),
    ],
)
def test_non_external_persistent_regression_keeps_its_setting_without_applicable_step(
    loading, equipment, reason
):
    result = propose(*reducing(weights=(loading, 60)), equipment=equipment)
    assert result.change is None
    assert reason in codes(result, 1)
    assert "confirmed_regression_no_increase" in codes(result)
    assert result.proposed_targets[0].loading == loading


def test_proven_unconfigured_ordinary_history_supports_quantity_proposals():
    source = logged(1, context=replace(CONTEXT, phase=HistoricalPhase.ORDINARY_UNCONFIGURED))
    result = propose(source, context=replace(UPCOMING, phase=ScheduledPhase.UNCONFIGURED))
    assert result.context.phase is ScheduledPhase.UNCONFIGURED
    assert result.policy.repetitions.max_reps_added == 1
    assert result.scope is ProposalScope.ORDINARY
    assert result.change.affected_slots == (1,)
