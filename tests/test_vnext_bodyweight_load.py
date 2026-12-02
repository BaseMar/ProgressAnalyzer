from dataclasses import FrozenInstanceError, replace
from datetime import time, timedelta
from fractions import Fraction

import pytest

from models.progression_vnext.context import (
    EquipmentCapabilities,
    HistoricalPhase,
    LoadProgrammingIntent,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
)
from models.progression_vnext.evidence import Attribution, RecordedLoad, SetSource, WorkingSlot
from models.progression_vnext.proposal import ProposalScope
from models.progression_vnext.recommendation import Action
from models.set_load import SetLoad
from test_vnext_history import AS_OF, CONTEXT, UPCOMING, omission
from test_vnext_history_assessment import severe_events
from test_vnext_ordinary_proposals import codes, logged, propose, quantities, reducing, set_ids
from test_vnext_performance import partial, recorded

EQUIPMENT = EquipmentCapabilities(weight_increment_kg=2.5, assistance_increment_kg=5)


def body(added=5, mass=80):
    return SetLoad("bodyweight", added, mass)


def assisted(assistance=20, mass=80, added=0):
    return SetLoad("assisted_bodyweight", added, mass, assistance)


def at_ceiling(session, age, first, second=None, *, rir=2, start=None):
    return logged(
        session,
        age,
        quantities=(12, 12),
        reserves=(rir, 2),
        loads=(first, first if second is None else second),
        start=start,
    )


def at_two_dates(first, recent=None):
    return at_ceiling(1, 4, first), at_ceiling(2, 0, recent if recent is not None else first)


def offer(*events, equipment=EQUIPMENT, context=UPCOMING):
    return propose(*events, equipment=equipment, context=context)


@pytest.mark.parametrize(
    "load,action,added,assistance,original,proposed",
    [
        (body(), Action.INCREASE_WEIGHT, 7.5, 0, 85, Fraction(175, 2)),
        (assisted(), Action.REDUCE_ASSISTANCE, 0, 15, 60, 65),
        (assisted(added=5), Action.REDUCE_ASSISTANCE, 5, 15, 65, 70),
    ],
)
def test_complete_setting_steps_are_conditional_at_the_recorded_mass(
    load, action, added, assistance, original, proposed
):
    first, latest = at_two_dates(load)
    result = offer(first, latest)
    assert offer(latest).change is None
    assert result.change.action is action and result.change.affected_slots == (1, 2)
    assert not result.repetition_candidates
    assert quantities(result) == (8, 8)
    assert result.load_confirmation_dates == (AS_OF - timedelta(days=4), AS_OF)
    assert set_ids(result.load_confirmation) == [11, 12, 21, 22]
    for number, target in enumerate(result.change.targets, 1):
        assert target.loading == SetLoad(load.load_type, added, assistance_kg=assistance)
        assert target.loading.body_mass_kg is None and target.target_rir == 2
        evidence = target.conditional_loading
        assert evidence.original_loading is load
        assert evidence.reference_source == latest.sets[number - 1].source
        assert evidence.reference_body_mass_kg == 80
        assert evidence.original_nominal_kg == original and evidence.proposed_nominal_kg == proposed
        assert evidence.nominal_difference_kg == proposed - original
        assert evidence.relative_nominal_change == Fraction(proposed - original, original)
        assert set_ids(target.evidence) == [10 + number, 20 + number]
        assert result.slots[number - 1].actual.loading.body_mass_kg == 80


@pytest.mark.parametrize(
    "load,equipment,accepted,reason",
    [
        (body(), EquipmentCapabilities(8.5), True, None),
        (body(), EquipmentCapabilities(8.5001), False, "nominal_load_change_cap_exceeded"),
        (body(0), EQUIPMENT, False, "unweighted_transition_requires_manual_confirmation"),
        (
            body(),
            EquipmentCapabilities(assistance_increment_kg=5),
            False,
            "added_weight_step_missing",
        ),
        (
            body(),
            replace(EQUIPMENT, available_weights_kg=frozenset((7.5,))),
            False,
            "current_added_weight_unavailable",
        ),
        (
            body(),
            replace(EQUIPMENT, available_weights_kg=frozenset((5, 10))),
            False,
            "proposed_added_weight_unavailable",
        ),
        (body(), replace(EQUIPMENT, available_weights_kg=frozenset((5, 7.5))), True, None),
        (assisted(), EquipmentCapabilities(assistance_increment_kg=6), True, None),
        (
            assisted(),
            EquipmentCapabilities(assistance_increment_kg=6.01),
            False,
            "nominal_load_change_cap_exceeded",
        ),
        (assisted(40), EQUIPMENT, False, "nominal_load_change_cap_exceeded"),
        (
            assisted(),
            EquipmentCapabilities(weight_increment_kg=5),
            False,
            "assistance_step_missing",
        ),
        (
            assisted(),
            replace(EQUIPMENT, available_assistance_kg=frozenset((15,))),
            False,
            "current_assistance_unavailable",
        ),
        (
            assisted(),
            replace(EQUIPMENT, available_assistance_kg=frozenset((20, 10))),
            False,
            "proposed_assistance_unavailable",
        ),
        (assisted(), replace(EQUIPMENT, available_assistance_kg=frozenset((20, 15))), True, None),
        (assisted(5), EQUIPMENT, False, "zero_assistance_requires_manual_confirmation"),
        (assisted(4), EQUIPMENT, False, "proposed_assistance_negative"),
        (assisted(None), EQUIPMENT, False, "assistance_setting_unknown"),
        (assisted(80), EQUIPMENT, False, "current_nominal_load_nonpositive"),
        (
            body(1e17, 1e17),
            EquipmentCapabilities(weight_increment_kg=1),
            False,
            "added_weight_step_unrepresentable",
        ),
    ],
)
def test_setting_equipment_cap_and_transition_limits(load, equipment, accepted, reason):
    result = offer(*at_two_dates(load), equipment=equipment)
    assert (result.change is not None) is accepted
    if not accepted:
        assert reason in codes(result)
        assert all(
            target is None or (target.loading == load and target.conditional_loading is None)
            for target in result.proposed_targets
        )


@pytest.mark.parametrize("value", (-1, 0, float("inf"), float("nan"), True))
def test_assistance_capability_rejects_invalid_steps(value):
    with pytest.raises(ValueError):
        EquipmentCapabilities(assistance_increment_kg=value)


@pytest.mark.parametrize("loading", [body, assisted])
def test_complete_confirmation_retains_independent_slot_reference_masses(loading):
    earlier = at_ceiling(1, 4, loading(mass=79.2), loading(mass=119))
    latest = at_ceiling(2, 0, loading(mass=80), loading(mass=120))
    result = offer(earlier, latest)
    assert result.change is not None
    assert [t.conditional_loading.reference_body_mass_kg for t in result.change.targets] == [
        80,
        120,
    ]
    assert [t.conditional_loading.reference_source.set_id for t in result.change.targets] == [
        21,
        22,
    ]
    assert [item.load.body_mass_kg for item in earlier.sets] == [79.2, 119]
    assert [item.load.body_mass_kg for item in latest.sets] == [80, 120]


@pytest.mark.parametrize(
    "older,recent,allowed",
    [(79.2, 80, True), (79.1, 80, False), (119, 120, True), (118.99, 120, False)],
)
def test_body_mass_tolerance_is_inclusive_and_capped(older, recent, allowed):
    result = offer(*at_two_dates(body(mass=older), body(mass=recent)))
    assert (result.change is not None) is allowed
    if not allowed:
        assert "body_mass_spread_exceeded" in codes(result)


def test_missing_mass_in_one_slot_cannot_authorize_load_or_block_other_rep_evidence():
    earlier = at_ceiling(1, 4, body())
    latest = at_ceiling(2, 0, body(mass=None), body())
    result = offer(earlier, latest)
    assert result.change is None and result.load_confirmation_dates == ()
    assert "body_mass_missing" in codes(result)
    indoors = recorded(latest, index=1, repetitions=10, rir=3)
    rep = offer(earlier, indoors)
    assert rep.change.action is Action.INCREASE_REPS
    assert rep.change.affected_slots == (2,)


def test_unknown_capability_does_not_block_an_independent_rep_proposal():
    result = offer(logged(1, loads=(assisted(), assisted())), equipment=EquipmentCapabilities())
    assert result.change.action is Action.INCREASE_REPS
    assert result.change.targets[0].loading == assisted()
    assert result.change.targets[0].conditional_loading is None


def test_equal_nominal_totals_do_not_match_different_recorded_settings():
    first, latest = at_two_dates(assisted(25, added=5), assisted(20))
    result = offer(first, latest)
    assert result.change is None and result.load_confirmation_dates == ()
    assert "working_load_vector_changed" in codes(result)


@pytest.mark.parametrize(
    "prior,allowed", [(79.2, True), (79.1, False), (119, True), (118.9, False)]
)
def test_high_rir_requires_the_full_confirmation_and_witness_mass_spread(prior, allowed):
    latest_mass = 80 if prior < 100 else 120
    first = at_ceiling(1, 8, assisted(mass=prior))
    middle = at_ceiling(2, 4, assisted(mass=latest_mass - 0.5))
    high = at_ceiling(3, 0, assisted(mass=latest_mass), rir=6)
    assert offer(middle, high).change is None
    result = offer(first, middle, high)
    assert (result.change is not None) is allowed
    if allowed:
        assert result.change.action is Action.REDUCE_ASSISTANCE
        assert set_ids(result.change.corroboration) == [11, 21]
        assert set_ids(result.load_confirmation) == [21, 22, 31, 32]
    else:
        assert {"high_rir_load_corroboration_missing", "body_mass_spread_exceeded"} <= codes(result)


@pytest.mark.parametrize("kind", ["setting", "ceiling", "reserve", "inferred", "same_day"])
def test_high_rir_witnesses_must_support_the_same_setting_step(kind):
    first = at_ceiling(1, 8, assisted())
    middle = at_ceiling(2, 4, assisted())
    high = at_ceiling(3, 0, assisted(), rir=6)
    if kind == "setting":
        first = at_ceiling(1, 8, assisted(25, added=5))
    elif kind == "ceiling":
        first = recorded(first, repetitions=11)
    elif kind == "reserve":
        first = recorded(first, rir=1)
    elif kind == "inferred":
        first = recorded(first, rir=6, is_warmup=None)
    else:
        first = at_ceiling(1, 4, assisted(), start=time(9))
        middle = at_ceiling(2, 4, assisted(), start=time(17))
    result = offer(first, middle, high)
    assert result.change is None and "high_rir_load_corroboration_missing" in codes(result)


@pytest.mark.parametrize(
    "kind",
    [
        "same_day",
        "weaker",
        "ambiguous",
        "omission",
        "partial",
        "independent_partials",
        "gap",
        "expired",
    ],
)
def test_complete_confirmations_do_not_cross_actual_execution_interruptions(kind):
    first = at_ceiling(1, 4, body())
    latest = at_ceiling(3, 0, body())
    if kind == "same_day":
        events = (at_ceiling(1, 0, body(), start=time(9)), at_ceiling(3, 0, body(), start=time(17)))
    elif kind == "weaker":
        morning = recorded(at_ceiling(2, 0, body(), start=time(9)), repetitions=11)
        events = (first, morning, at_ceiling(3, 0, body(), start=time(17)))
    elif kind == "ambiguous":
        events = (first, latest, at_ceiling(4, 0, body()))
    elif kind == "omission":
        events = (first, omission(2, 2), latest)
    elif kind == "partial":
        events = (first, partial(at_ceiling(2, 2, body())), latest)
    elif kind == "independent_partials":
        second = replace(first.sets[1], slot_hint=WorkingSlot(Attribution.CONFIRMED, 2))
        events = (replace(first, sets=(second,)), partial(latest))
    else:
        events = (at_ceiling(1, 57 if kind == "expired" else 22, body()), latest)
    result = offer(*events)
    assert result.change is None and result.load_confirmation_dates == ()


@pytest.mark.parametrize("known", [True, False])
def test_unambiguous_extra_slot_does_not_change_required_confirmation_coverage(known):
    first, recent = at_two_dates(assisted())
    extra = replace(
        recent.sets[1],
        source=SetSource(recent.source, 23, 3),
        slot_hint=WorkingSlot(Attribution.CONFIRMED, 3) if known else WorkingSlot(),
    )
    result = offer(first, replace(recent, sets=(*recent.sets, extra)))
    assert (result.change is not None) is known
    if known:
        assert 23 not in set_ids(result.load_confirmation)


@pytest.mark.parametrize(
    "first,second,expected",
    [
        (body(), body(10), "unequal_bodyweight_settings"),
        (assisted(), assisted(30), "unequal_bodyweight_settings"),
        (body(), assisted(), "mixed_load_conventions"),
        (body(), 60, "mixed_load_conventions"),
    ],
)
def test_mixed_settings_do_not_equalize_even_with_incidental_intent(first, second, expected):
    early = at_ceiling(1, 4, first, second)
    recent = at_ceiling(2, 0, first, second)
    result = offer(
        early,
        recent,
        equipment=replace(EQUIPMENT, programming_intent=LoadProgrammingIntent.INCIDENTAL),
    )
    assert result.change is None and expected in codes(result)
    rep = offer(recorded(recent, repetitions=10, rir=3))
    assert rep.change.action is Action.INCREASE_REPS
    assert rep.change.affected_slots == (1,)


def test_unresolved_legacy_load_cannot_infer_a_convention():
    legacy = RecordedLoad("legacy", 80)
    result = offer(*at_two_dates(legacy))
    assert result.change is None and result.load_confirmation_dates == ()
    assert all(target is None for target in result.proposed_targets)


@pytest.mark.parametrize(
    "load,equipment,action,added,assistance,nominal_before,nominal_after",
    [
        (body(10), EQUIPMENT, Action.REDUCE_WEIGHT, 7.5, 0, 90, Fraction(175, 2)),
        (body(10), EquipmentCapabilities(9), Action.REDUCE_WEIGHT, 1, 0, 90, 81),
        (
            body(2.5),
            replace(EQUIPMENT, available_weights_kg=frozenset((2.5, 0, 60))),
            Action.REDUCE_WEIGHT,
            0,
            0,
            Fraction(165, 2),
            80,
        ),
        (assisted(), EQUIPMENT, Action.INCREASE_ASSISTANCE, 0, 25, 60, 55),
        (
            assisted(),
            EquipmentCapabilities(assistance_increment_kg=6),
            Action.INCREASE_ASSISTANCE,
            0,
            26,
            60,
            54,
        ),
        (assisted(added=5), EQUIPMENT, Action.INCREASE_ASSISTANCE, 5, 25, 65, 60),
    ],
)
def test_regression_reductions_only_reset_affected_slots(
    load, equipment, action, added, assistance, nominal_before, nominal_after
):
    result = offer(*reducing(weights=(load, 60)), equipment=equipment)
    assert result.change.action is action and result.change.affected_slots == (1,)
    assert quantities(result) == (8, 10) and not result.repetition_candidates
    changed = result.change.targets[0]
    assert changed.loading == SetLoad(load.load_type, added, assistance_kg=assistance)
    evidence = changed.conditional_loading
    assert (
        evidence.original_nominal_kg == nominal_before
        and evidence.proposed_nominal_kg == nominal_after
    )
    assert evidence.relative_nominal_change == Fraction(
        nominal_after - nominal_before, nominal_before
    )
    assert evidence.reference_source.set_id == 41
    assert set_ids(changed.evidence) == [11, 21, 31, 41]
    assert result.proposed_targets[1].loading == SetLoad("external", 60)


@pytest.mark.parametrize(
    "load,equipment,reason",
    [
        (body(10), EquipmentCapabilities(9.1), "nominal_load_change_cap_exceeded"),
        (body(2), EQUIPMENT, "proposed_added_weight_negative"),
        (
            body(2.5),
            replace(EQUIPMENT, available_weights_kg=frozenset((2.5, 60))),
            "proposed_added_weight_unavailable",
        ),
        (
            assisted(),
            EquipmentCapabilities(assistance_increment_kg=6.1),
            "nominal_load_change_cap_exceeded",
        ),
        (
            assisted(),
            EquipmentCapabilities(assistance_increment_kg=60),
            "proposed_nominal_load_nonpositive",
        ),
        (
            assisted(),
            replace(EQUIPMENT, available_assistance_kg=frozenset((20,))),
            "proposed_assistance_unavailable",
        ),
    ],
)
def test_invalid_or_unavailable_easier_settings_remain_unresolved(load, equipment, reason):
    result = offer(*reducing(weights=(load, 60)), equipment=equipment)
    assert result.change is None and reason in codes(result, 1)
    assert quantities(result) == (7, 10)
    assert result.proposed_targets[0].loading == load


@pytest.mark.parametrize(
    "qty,rir,reason",
    [
        ((10, 10, 7), (2, 2, 2), "confirmed_regression_no_increase"),
        ((10, 10, 8, 8), (2, 2, 2, 2), "repeated_minimum_failure_not_confirmed"),
        ((7, 7, 6, 6), (3, 3, 2, 2), "bodyweight_reduction_baseline_not_established"),
        ((14, 14, 8, 7), (2, 2, 2, 2), "unresolved_severe_regression"),
    ],
)
def test_regression_prerequisites_are_shared_by_assistance_and_weighted_bodyweight(
    qty, rir, reason
):
    for load in (body(), assisted()):
        history = tuple(
            logged(i, (len(qty) - i) * 4, quantities=(q, 10), reserves=(r, 4), loads=(load, 60))
            for i, (q, r) in enumerate(zip(qty, rir, strict=True), 1)
        )
        result = offer(*history)
        assert result.change is None and reason in codes(result)
        if reason == "unresolved_severe_regression":
            assert result.scope is ProposalScope.BASELINE_REVIEW and quantities(result) == (
                None,
                None,
            )


def test_regression_reduction_does_not_bridge_mass_drift_or_missing_mass():
    for masses in ((79.1, 79.5, 79.7, 80), (80, 80, None, 80)):
        history = tuple(
            logged(
                i,
                (4 - i) * 4,
                quantities=(qty, 12),
                reserves=(2, 2),
                loads=(assisted(mass=mass), 60),
            )
            for i, (mass, qty) in enumerate(zip(masses, (10, 10, 7, 7), strict=True), 1)
        )
        result = offer(*history)
        assert result.change is None
        assert result.history.slots[0].regression.status.value != "persistent"


def test_multiple_qualified_assisted_reductions_keep_individual_masses():
    loads = (assisted(20, 80), assisted(25, 90))
    result = offer(*reducing(weights=loads, both=True))
    assert result.change.action is Action.INCREASE_ASSISTANCE
    assert result.change.affected_slots == (1, 2)
    assert [target.loading.assistance_kg for target in result.change.targets] == [25, 30]
    assert [
        target.conditional_loading.reference_body_mass_kg for target in result.change.targets
    ] == [80, 90]


def test_incompatible_reduction_actions_require_manual_review_instead_of_combining():
    result = offer(*reducing(weights=(body(), assisted()), both=True))
    assert result.change is None and "mixed_reduction_actions_require_manual_review" in codes(
        result
    )
    assert quantities(result) == (7, 7)
    assert not result.repetition_candidates


def test_external_and_bodyweight_reductions_can_share_the_same_weight_action():
    result = offer(*reducing(weights=(60, body(10)), both=True))
    assert result.change.action is Action.REDUCE_WEIGHT
    assert result.change.affected_slots == (1, 2)
    assert result.change.targets[0].conditional_loading is None
    assert result.change.targets[1].conditional_loading.reference_body_mass_kg == 80


def test_c21_expired_severe_review_suppresses_conditional_targets():
    original = severe_events()
    past = tuple(recorded(recorded(event, load=body()), index=1, load=body()) for event in original)
    as_of = AS_OF + timedelta(days=49)
    context = replace(UPCOMING, as_of=as_of, scheduled_date=as_of)
    recent = tuple(
        logged(i, -days, quantities=(8, 10), reserves=(2, 4), loads=(body(), body()))
        for i, days in enumerate((9, 29, 49), 4)
    )
    result = offer(*past, *recent, context=context)
    assert result.scope is ProposalScope.BASELINE_REVIEW
    assert "severe_history_needs_baseline_review" in codes(result)
    assert result.change is None and quantities(result) == (None, None)


def test_setting_changes_are_deferred_for_changed_unit_deload_and_return():
    history = at_two_dates(body())
    deload = replace(UPCOMING, phase=ScheduledPhase.DELOAD)
    timed = replace(UPCOMING, prescription=Prescription(2, 20, 40, MeasurementUnit.SECONDS))
    for context, scope in (
        (deload, ProposalScope.DELOAD_DEFERRED),
        (timed, ProposalScope.ADAPTATION_DEFERRED),
    ):
        result = offer(*history, context=context)
        assert result.scope is scope and result.change is None
    known_deload = logged(
        3, loads=(body(), body()), context=replace(CONTEXT, phase=HistoricalPhase.DELOAD)
    )
    result = offer(history[0], known_deload)
    assert result.scope is ProposalScope.RETURN_DEFERRED and result.change is None


def test_confirmed_setting_proposals_are_deterministic_and_evidence_is_immutable():
    first, recent = at_two_dates(assisted())
    result = offer(first, recent)
    assert result == offer(recent, first)
    with pytest.raises(FrozenInstanceError):
        result.change.targets[0].conditional_loading.original_nominal_kg = 0
    with pytest.raises(ValueError, match="tuple"):
        replace(result.change, targets=list(result.change.targets))


def test_complete_same_day_observations_keep_every_source_but_only_one_confirmation_date():
    first = at_ceiling(1, 4, body(mass=79.4))
    morning = at_ceiling(2, 0, body(mass=79.6), start=time(9))
    evening = at_ceiling(3, 0, body(), start=time(17))
    result = offer(first, morning, evening)
    assert result.change.action is Action.INCREASE_WEIGHT
    assert result.load_confirmation_dates == (AS_OF - timedelta(days=4), AS_OF)
    assert set_ids(result.load_confirmation) == [11, 12, 21, 22, 31, 32]
    assert result.change.targets[0].conditional_loading.reference_source.set_id == 31


def test_stale_scheduled_continuation_blocks_confirmed_assistance_changes():
    upcoming = replace(UPCOMING, scheduled_date=AS_OF + timedelta(days=22))
    result = offer(*at_two_dates(assisted()), context=upcoming)
    assert result.scope is ProposalScope.BASELINE_REVIEW
    assert "continuation_gap_exceeded" in codes(result)
    assert result.change is None and quantities(result) == (None, None)
