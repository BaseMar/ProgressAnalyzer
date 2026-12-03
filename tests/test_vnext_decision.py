from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from fractions import Fraction

import pytest

from metrics.vnext_decision import _resolve_proposals, resolve_exercise
from metrics.vnext_history import select_history
from metrics.vnext_history_assessment import analyze_set_history
from metrics.vnext_manual_preview import ManualTargetSelection, apply_manual_preview
from metrics.vnext_ordinary_proposals import propose_ordinary_progression
from metrics.vnext_performance import assess_history
from metrics.vnext_phase_proposals import propose_phase_progression
from models.progression_vnext.context import (
    EquipmentCapabilities,
    HistoricalPhase,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
)
from models.progression_vnext.evidence import Attribution, EvidenceRefs
from models.progression_vnext.phase_proposal import (
    DeloadReserveOverride,
    PhaseProposalKind,
    ReductionDimension,
)
from models.progression_vnext.recommendation import Action, Confidence, ReserveBand, TargetStatus
from models.set_load import SetLoad
from test_vnext_bodyweight_load import assisted, at_two_dates, body
from test_vnext_history import AS_OF, CONTEXT, POSITION, PRESCRIPTION, UPCOMING, omission
from test_vnext_ordinary_proposals import MIXED, ceilings, logged, reducing, set_ids
from test_vnext_performance import partial, recorded
from test_vnext_phase_proposals import deload, sample, target
from test_vnext_timed_proposals import PLAN as TIMED
from test_vnext_timed_proposals import history as timed_history

EQUIPMENT = EquipmentCapabilities(2.5, 5)


def analysis(*events, context=None):
    context = context or replace(UPCOMING, equipment=EQUIPMENT)
    return analyze_set_history(assess_history(select_history(context, events)))


def evaluate(*events, context=None, override=None):
    return resolve_exercise(analysis(*events, context=context), reserve_override=override)


def adapted(*, before=(12, 10, 8), old=None, current=None, rir=3, position=POSITION, loads=None):
    source = old or replace(PRESCRIPTION, set_count=len(before))
    plan = current or replace(source, target_min=6, target_max=8)
    event = logged(
        1,
        context=replace(CONTEXT, prescription=source),
        quantities=before,
        reserves=(rir,) * len(before),
        loads=loads,
    )
    context = replace(UPCOMING, prescription=plan, position=position, equipment=EQUIPMENT)
    return event, context


def quantities(result):
    return tuple(item.goal.minimum if item.goal is not None else None for item in result.targets)


def weights(result):
    return tuple(item.goal.weight if item.goal is not None else None for item in result.targets)


def test_one_recorded_reserve_attempt_preserves_exact_independent_slot_decisions():
    event = logged(1, quantities=(10, 11), reserves=(3, 2))
    result = evaluate(event)
    assert result.primary.action is Action.INCREASE_REPS
    assert result.primary.reason_code == "verified_additional_reserve"
    assert result.primary.confidence is Confidence.MEDIUM
    assert tuple(item.slot for item in result.targets) == (1, 2)
    assert tuple(item.decision.action for item in result.targets) == (
        Action.INCREASE_REPS,
        Action.MAINTAIN,
    )
    assert quantities(result) == (11, 11) and weights(result) == (60, 60)
    assert all(item.goal.minimum == item.goal.maximum for item in result.targets)
    assert result.targets[0].target_confidence is Confidence.MEDIUM
    assert result.targets[1].target_confidence is Confidence.HIGH
    assert result.target_confidence is Confidence.MEDIUM
    assert result.primary.evidence.sets == (event.sets[0].source,)
    assert result.targets[1].decision.evidence.sets == (event.sets[1].source,)
    assert "The recorded result was 10 reps." in result.targets[0].decision.explanation
    assert "Target 11 reps at 60 kg with RIR 2." in result.targets[0].decision.explanation


def test_complete_external_weight_change_has_separate_per_set_confirmation_evidence():
    events = ceilings()
    result = evaluate(*events)
    assert result.primary.action is Action.INCREASE_WEIGHT
    assert result.primary.confidence is result.target_confidence is Confidence.HIGH
    assert quantities(result) == (8, 8) and weights(result) == (62.5, 62.5)
    assert set_ids(result.primary.details.complete_load) == [11, 12, 21, 22]
    assert set_ids(result.targets[0].decision.details.complete_load) == [11, 21]
    assert set_ids(result.targets[1].decision.details.complete_load) == [12, 22]
    assert "2 independent recorded dates" in result.primary.explanation
    assert result == evaluate(*reversed(events))


@pytest.mark.parametrize(
    ("load", "action", "weight", "assistance"),
    [
        (body(), Action.INCREASE_WEIGHT, 7.5, 0),
        (assisted(), Action.REDUCE_ASSISTANCE, 0, 15),
    ],
)
def test_conditional_loading_respects_load_convention_and_confidence_ceiling(
    load, action, weight, assistance
):
    result = evaluate(*at_two_dates(load))
    assert result.primary.action is action and result.target_confidence is Confidence.MEDIUM
    for item in result.targets:
        assert item.goal.weight == weight
        assert item.goal.assistance_kg == assistance
        assert item.goal.load_type == load.load_type
        assert item.reference_body_mass_kg == 80
        assert item.target_confidence is Confidence.MEDIUM
        assert "recorded reference mass of 80 kg" in item.decision.explanation
    assert any(notice.code == "body_mass_conditional" for notice in result.notices)


@pytest.mark.parametrize(
    ("plan", "values", "supported"),
    [
        (Prescription(3, 6, 8, target_rir=2), (12, 10, 8), (8, 8, 8)),
        (Prescription(3, 10, 15, target_rir=2), (12, 10, 8), (12, 10, None)),
        (Prescription(3, 11, 15, target_rir=2), (10, 9, 8), (None, None, None)),
        (Prescription(4, 8, 12, target_rir=2), (12, 10, 8), (12, 10, 8, None)),
        (Prescription(3, 8, 12, target_rir=2), (8, 9, 10, 12), (8, 9, 10)),
        (Prescription(3, 8, 12, target_rir=3), (12, 10, 8), (12, 10, 8)),
        (Prescription(3, 8, 12, target_rir=4), (12, 10, 8), (None, None, None)),
        (Prescription(3, 8, 12, target_rir=1), (12, 10, 8), (12, 10, 8)),
    ],
)
def test_adaptation_keeps_only_demonstrated_quantities_and_corresponding_slots(
    plan, values, supported
):
    event, context = adapted(before=values, current=plan)
    result = evaluate(event, context=context)
    assert quantities(result) == supported
    assert result.primary.action is (
        Action.ESTABLISH_BASELINE if any(supported) else Action.MANUAL_REVIEW
    )
    assert result.target_confidence is Confidence.LOW
    for item, amount in zip(result.targets, supported, strict=True):
        if amount is None:
            assert item.goal is None and item.status is TargetStatus.MANUAL
        else:
            assert item.goal.weight == 60 and item.goal.maximum == amount
            assert (
                item.status is TargetStatus.PROVISIONAL and item.target_confidence is Confidence.LOW
            )
            assert item.reserve == ReserveBand(plan.target_rir)
            assert item.decision.evidence.sets == (event.sets[item.slot - 1].source,)


@pytest.mark.parametrize(
    ("history_key", "supported"), [(POSITION.history_key, True), ("uncertain", False)]
)
def test_material_order_change_requires_verified_correspondence(history_key, supported):
    new_position = replace(
        POSITION,
        version_id=13,
        plan_exercise_id=14,
        history_key=history_key,
        exercise_position=2,
        preceding_exercise_ids=(13,),
    )
    event, context = adapted(current=replace(PRESCRIPTION, set_count=3), position=new_position)
    result = evaluate(event, context=context)
    assert (result.primary.action is Action.ESTABLISH_BASELINE) is supported
    assert (result.targets[0].goal is not None) is supported
    assert "order_changed" in {item.code for item in result.restrictions}


def test_administrative_snapshot_changes_keep_direct_progression_eligible():
    event = logged(1, quantities=(10, 11), reserves=(3, 2))
    administrative = replace(
        POSITION, version_id=15, day_id=17, plan_exercise_id=18, workout_position=2
    )
    result = evaluate(
        event, context=replace(UPCOMING, position=administrative, equipment=EQUIPMENT)
    )
    assert result.primary.action is Action.INCREASE_REPS


def test_timed_adaptation_preserves_seconds_and_no_reserve():
    original = TIMED
    changed = replace(original, target_min=25, target_max=40)
    events = timed_history((45, 37), plan=original)
    result = evaluate(*events, context=replace(UPCOMING, prescription=changed))
    assert result.primary.action is Action.ESTABLISH_BASELINE
    assert quantities(result) == (40, 37)
    assert all(item.goal.unit == "seconds" and item.reserve is None for item in result.targets)


@pytest.mark.parametrize(
    ("events", "action", "reason"),
    [
        ((), Action.INSUFFICIENT_DATA, "no_history"),
        ((logged(1, 1), omission(2)), Action.ESTABLISH_BASELINE, "omission"),
        ((logged(1, 57),), Action.ESTABLISH_BASELINE, "expired"),
        ((logged(1, 22),), Action.ESTABLISH_BASELINE, "continuation_gap_exceeded"),
        (
            (logged(1, context=replace(CONTEXT, phase=HistoricalPhase.UNKNOWN)),),
            Action.INSUFFICIENT_DATA,
            "unknown_phase",
        ),
        (
            (logged(1, context=replace(CONTEXT, prescription=None)),),
            Action.INSUFFICIENT_DATA,
            "unknown_prescription",
        ),
        (
            (
                logged(
                    1,
                    context=replace(
                        CONTEXT, position=replace(POSITION, preceding_exercise_ids=None)
                    ),
                ),
            ),
            Action.INSUFFICIENT_DATA,
            "order_unknown",
        ),
        (
            (replace(logged(1), attribution=Attribution.AMBIGUOUS),),
            Action.MANUAL_REVIEW,
            "ambiguous_occurrence",
        ),
        ((logged(1), logged(1, quantities=(9, 10))), Action.MANUAL_REVIEW, "duplicate_conflict"),
    ],
)
def test_baseline_and_validation_failures_are_distinct(events, action, reason):
    result = evaluate(*events)
    assert result.primary.action is action and result.primary.reason_code == reason
    assert quantities(result) == (None, None) and result.target_confidence is Confidence.LOW
    assert result.manual_preview is None


def test_different_recorded_unit_requires_review_instead_of_conversion():
    result = evaluate(logged(1), context=replace(UPCOMING, prescription=TIMED))
    assert result.primary.action is Action.MANUAL_REVIEW
    assert result.primary.reason_code == "unit_changed"
    assert all(item.goal is None and item.reserve is None for item in result.targets)


@pytest.mark.parametrize(
    ("missing", "reason"),
    [(None, "quantity_missing"), (-1, "quantity_invalid"), (True, "quantity_invalid")],
)
def test_bad_quantity_withholds_only_the_affected_slot(missing, reason):
    event = logged(1, quantities=(missing, 10), reserves=(2, 3))
    result = evaluate(event)
    assert result.primary.action is Action.INCREASE_REPS
    assert quantities(result) == (None, 11)
    assert result.targets[0].decision.reason_code == reason
    assert result.target_confidence is Confidence.LOW


def test_unresolved_reserve_yields_provisional_target_and_independent_notice():
    result = evaluate(logged(1, quantities=(10, 10), reserves=(None, 3)))
    assert result.primary.action is Action.INCREASE_REPS
    assert result.targets[0].status is TargetStatus.PROVISIONAL
    assert result.targets[0].target_confidence is Confidence.LOW
    assert any(
        item.code == "reserve_missing" and set_ids(item.evidence) == [11] for item in result.notices
    )


@pytest.mark.parametrize("phase", [HistoricalPhase.NORMAL, HistoricalPhase.UNKNOWN])
def test_missing_target_reserve_notice_keeps_original_text_without_verified_deload(phase):
    prescription = replace(PRESCRIPTION, target_rir=None)
    event = logged(1, context=replace(CONTEXT, phase=phase, prescription=prescription))
    result = evaluate(event, context=replace(UPCOMING, prescription=prescription))

    notices = tuple(item for item in result.notices if item.code == "target_reserve_missing")
    assert len(notices) == 2
    for ordinal, (notice, recorded_set) in enumerate(zip(notices, event.sets, strict=True), 1):
        assert (
            notice.explanation
            == f"Set {ordinal}. The prescription does not establish a target reserve."
        )
        assert notice.evidence == EvidenceRefs((event.source,), (recorded_set.source,))


def test_older_missing_slot_source_is_explicit_and_never_used_as_a_confirmation():
    earlier = logged(1, 3, quantities=(10, 11))
    recent = partial(logged(2, quantities=(10, 10), reserves=(3, 3)))
    result = evaluate(earlier, recent)
    assert result.primary.action is Action.INCREASE_REPS
    assert set_ids(result.primary.evidence) == [21]
    recovered_slot = result.targets[1]
    assert recovered_slot.decision.action is Action.ESTABLISH_BASELINE
    assert recovered_slot.status is TargetStatus.PROVISIONAL and recovered_slot.goal.minimum == 11
    assert set_ids(recovered_slot.decision.details.provisional_source) == [12]
    assert earlier.source.performed_on.isoformat() in recovered_slot.decision.explanation


def test_repeated_establishment_failure_stays_local_and_does_not_authorize_reduction():
    events = (
        logged(1, 4, quantities=(7, 10), reserves=(1, 2)),
        logged(2, quantities=(7, 10), reserves=(1, 3)),
    )
    result = evaluate(*events)
    assert result.primary.action is Action.INCREASE_REPS
    assert result.targets[0].decision.reason_code == "manual_baseline_review"
    assert quantities(result) == (None, 11)


def test_timed_ranking_keeps_designated_comparisons_and_qualification_separate():
    events = timed_history((30, 48), (32, 49), (34, 50), (36, 51), (40, 52))
    result = evaluate(*events, context=replace(UPCOMING, prescription=TIMED))
    assert result.primary.action is Action.INCREASE_TIME
    assert quantities(result) == (45, 52)
    assert set_ids(result.primary.evidence) == [31, 41, 51]
    (comparison,) = result.primary.details.timed_ranking
    assert set_ids(comparison.earlier_evidence) == [11, 21]
    assert set_ids(comparison.later_evidence) == [41, 51]
    assert result.targets[1].decision.details.timed_ranking == ()
    assert "medians of 31 and 38 seconds" in result.primary.explanation
    assert all(item.reserve is None and item.goal.unit == "seconds" for item in result.targets)


def test_ambiguous_timed_ranking_remains_supported_maintenance():
    plan = replace(TIMED, target_min=10)
    events = timed_history((0, 30), (10, 31), (20, 32), plan=plan)
    result = evaluate(*events, context=replace(UPCOMING, prescription=plan))
    assert result.primary.action is Action.MAINTAIN
    assert result.primary.reason_code == "duration_ranking_unresolved"
    assert quantities(result) == (20, 32)


def test_high_rir_step_preserves_earlier_only_corroborating_sources():
    events = tuple(
        logged(number, age, quantities=(10, 12), reserves=(rir, 2))
        for number, age, rir in ((1, 8, 3), (2, 4, 3), (3, 0, 6))
    )
    result = evaluate(*events)
    assert result.primary.action is Action.INCREASE_REPS
    assert set_ids(result.primary.evidence) == [31]
    assert set_ids(result.primary.details.corroboration) == [11, 21]
    assert set_ids(result.targets[0].decision.details.corroboration) == [11, 21]
    assert "2 independent dates corroborate" in result.primary.explanation


def test_qualified_regression_reduction_carries_exact_failure_and_baseline_evidence():
    result = evaluate(*reducing())
    assert result.primary.action is Action.REDUCE_WEIGHT
    assert tuple(item.decision.action for item in result.targets) == (
        Action.REDUCE_WEIGHT,
        Action.MAINTAIN,
    )
    assert weights(result) == (57.5, 60)
    details = result.targets[0].decision.details
    assert set_ids(details.minimum_failures) == [31, 41]
    assert all(set_ids(drop.baseline) == [11, 21] for drop in details.regression)
    assert "Minimum failures were recorded on 2 independent dates." in result.primary.explanation


def test_incompatible_reduction_actions_require_manual_review():
    result = evaluate(*reducing(weights=(body(), assisted()), both=True))
    assert result.primary.action is Action.MANUAL_REVIEW
    assert result.primary.reason_code == "mixed_reduction_actions_require_manual_review"
    assert quantities(result) == (None, None)


@pytest.mark.parametrize("persistent", [False, True])
def test_unqualified_regression_blocks_all_difficulty_increases(persistent):
    events = reducing()
    result = evaluate(
        *(events if persistent else events[:-1]),
        context=replace(UPCOMING, equipment=EquipmentCapabilities()),
    )
    assert result.primary.action is Action.MAINTAIN
    assert result.primary.reason_code == (
        "persistent_regression_without_reduction" if persistent else "temporary_regression_maintain"
    )
    assert weights(result) == (60, 60)


def test_temporary_timed_regression_blocks_an_independent_increase():
    events = timed_history((50, 37), (50, 38), (44, 39))
    result = evaluate(*events, context=replace(UPCOMING, prescription=TIMED, equipment=EQUIPMENT))
    assert result.primary.action is Action.MAINTAIN
    assert result.primary.reason_code == "temporary_regression_maintain"
    assert quantities(result) == (44, 39)


@pytest.mark.parametrize("plateau_scope", ["local", "exercise", "possible"])
def test_plateau_scope_and_secondary_notice_follow_actual_comparison_evidence(plateau_scope):
    rows = {
        "local": ((40, 37), (40, 39), (40, 42), (40, 44), (40, 46)),
        "exercise": ((40, 40),) * 5,
        "possible": ((40, 37), (40, 39), (40, 42), (40, 44)),
    }[plateau_scope]
    ages = (24, 18, 12, 6, 0) if len(rows) == 5 else (18, 12, 6, 0)
    events = timed_history(*rows, ages=ages)
    result = evaluate(*events, context=replace(UPCOMING, prescription=TIMED))
    if plateau_scope == "exercise":
        assert result.primary.action is Action.MAINTAIN
        assert result.primary.reason_code == "persistent_exercise_plateau"
        assert result.primary.details.plateau.executions
    else:
        assert result.primary.action is Action.INCREASE_TIME
        expected = (
            "possible_set_plateau" if plateau_scope == "possible" else "persistent_set_plateau"
        )
        notice = next(item for item in result.notices if item.code == expected)
        assert notice.evidence.sets and all(
            ref.recorded_ordinal == 1 for ref in notice.evidence.sets
        )
        assert (
            all(ref.recorded_ordinal == 2 for ref in result.primary.evidence.sets)
            or plateau_scope == "possible"
        )


@pytest.mark.parametrize(
    ("load", "plan", "amount", "weight", "dimension"),
    [
        (60, PRESCRIPTION, 10, 40, ReductionDimension.WEIGHT),
        (body(), PRESCRIPTION, 7, 5, ReductionDimension.REPS),
        (assisted(), PRESCRIPTION, 7, 0, ReductionDimension.REPS),
        (60, TIMED, 31, 60, ReductionDimension.TIME),
    ],
)
def test_complete_deload_uses_dimensions_and_exact_source_evidence(
    load, plan, amount, weight, dimension
):
    ordinary = sample(
        1, 34, plan=plan, quantities=(45, 45) if plan is TIMED else (10, 10), loads=(load, load)
    )
    result = evaluate(ordinary, context=target(plan=plan))
    assert result.primary.action is Action.DELOAD
    assert quantities(result) == (amount, amount) and weights(result) == (weight, weight)
    assert result.phase_evidence.source == ordinary.source
    assert result.phase_evidence.source_context == ordinary.context
    assert result.phase_evidence.source_cycle.cycle == 1
    assert result.manual_preview is None
    assert all(item.reduction_dimension is dimension for item in result.targets)
    assert all(isinstance(item.relative_reduction, Fraction) for item in result.targets)
    assert all(
        item.reserve == (None if plan is TIMED else ReserveBand(3, 4)) for item in result.targets
    )


def test_unavailable_deload_exposes_phase_limit_without_ordinary_setup():
    result = evaluate(sample(1, 34), context=target(equipment=EquipmentCapabilities()))
    assert result.primary.action is Action.MANUAL_REVIEW
    assert result.primary.reason_code == "deload_weight_step_missing"
    assert (
        result.primary.confidence is Confidence.HIGH and result.target_confidence is Confidence.LOW
    )
    assert all(item.reserve is None and item.goal is None for item in result.targets)
    assert result.manual_preview is None


def test_critical_source_ambiguity_overrides_a_configured_deload():
    old = sample(1, 34)
    result = evaluate(
        old,
        replace(old, sets=tuple(replace(item, repetitions=9) for item in old.sets)),
        context=target(),
    )
    assert result.primary.action is Action.MANUAL_REVIEW
    assert result.primary.reason_code in ("duplicate_conflict", "ordinary_source_order_unresolved")
    assert quantities(result) == (None, None)


@pytest.mark.parametrize("context", [target(), target(42, ScheduledPhase.NORMAL)])
def test_severe_history_blocks_phase_targets_with_high_decision_confidence(context):
    ordinary = (
        sample(1, 23, quantities=(12, 12), rir=4),
        sample(2, 27, quantities=(12, 12), rir=4),
        sample(3, 32, quantities=(8, 8)),
    )
    result = evaluate(*ordinary, deload(4, 36), context=context)
    assert result.primary.action is Action.MANUAL_REVIEW
    assert result.primary.reason_code == "unresolved_severe_regression"
    assert result.primary.confidence is Confidence.HIGH
    assert result.primary.details.regression
    assert quantities(result) == (None, None) and result.target_confidence is Confidence.LOW
    assert result.manual_preview is None


def test_first_return_has_provisional_targets_then_uses_fresh_ordinary_performance():
    ordinary, reduced = sample(1, 34), deload(2, 39)
    context = target(43, ScheduledPhase.NORMAL)
    planned = evaluate(ordinary, reduced, context=context)
    assert planned.primary.action is Action.ESTABLISH_BASELINE
    assert quantities(planned) == (10, 10) and weights(planned) == (60, 60)
    assert planned.target_confidence is Confidence.LOW
    assert not planned.phase_evidence.fresh_baseline.executions
    fresh = sample(3, 42, rir=3)
    returned = evaluate(ordinary, reduced, fresh, context=context)
    assert returned.phase_evidence.fresh_baseline.executions == (fresh.source,)
    assert returned.primary.action is Action.INCREASE_REPS
    assert set_ids(returned.primary.evidence) == [31]


def test_unverified_phase_has_no_automatic_target():
    result = evaluate(sample(1, 34), context=target(block=None))
    assert result.primary.action is Action.MANUAL_REVIEW
    assert result.primary.reason_code == "upcoming_phase_context_unverified"


def test_mismatched_analysis_or_incomplete_common_load_proposal_is_rejected():
    current = analysis(*ceilings())
    ordinary = propose_ordinary_progression(current)
    phase = propose_phase_progression(current)
    other = analysis(logged(1))
    mismatch = _resolve_proposals(current, propose_ordinary_progression(other), phase)
    assert mismatch.primary.reason_code == "proposal_context_mismatch"
    assert quantities(mismatch) == (None, None)
    incomplete = _resolve_proposals(
        current, replace(ordinary, load_confirmation=EvidenceRefs()), phase
    )
    assert incomplete.primary.reason_code == "incomplete_common_load_evidence"
    assert quantities(incomplete) == (12, 12) and weights(incomplete) == (60, 60)


def test_malformed_numeric_and_missing_set_evidence_cannot_authorize_progression():
    current = analysis(logged(1, quantities=(10, 11), reserves=(3, 2)))
    ordinary = propose_ordinary_progression(current)
    phase = propose_phase_progression(current)
    for changes in ({"quantity": -1}, {"evidence": EvidenceRefs()}, {"working_slot": 4}):
        altered = replace(
            ordinary.change, targets=(replace(ordinary.change.targets[0], **changes),)
        )
        result = _resolve_proposals(current, replace(ordinary, change=altered), phase)
        assert result.primary.action is Action.MANUAL_REVIEW
        assert result.primary.reason_code == "invalid_proposal_target"
        assert quantities(result) == (10, 11)


def test_manual_preview_is_immutable_and_preserves_every_other_target_and_source():
    event, context = adapted(current=replace(PRESCRIPTION, set_count=4))
    result = evaluate(event, context=context)
    scope = result.manual_preview
    assert tuple(item.number for item in scope.slots) == (4,)
    selected = ManualTargetSelection(11, 4, MeasurementUnit.REPS, 9, SetLoad("external", 50))
    preview = apply_manual_preview(result, scope, (selected,))
    assert preview.primary is result.primary
    assert all(new is old for new, old in zip(preview.targets[:3], result.targets[:3], strict=True))
    chosen = preview.targets[3]
    assert chosen.status is TargetStatus.MANUAL and chosen.target_confidence is Confidence.LOW
    assert chosen.goal.weight == 50 and chosen.goal.minimum == 9
    assert chosen.decision.evidence == result.targets[3].decision.evidence
    assert not chosen.decision.evidence.sets
    assert quantities(result) == (12, 10, 8, None)
    with pytest.raises(FrozenInstanceError):
        chosen.goal = None


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"slot": 1}, "not eligible"),
        ({"slot": 5}, "not eligible"),
        ({"actual_exercise_id": 12}, "exercise or unit"),
        ({"unit": MeasurementUnit.SECONDS}, "exercise or unit"),
        ({"quantity": 13}, "within"),
        ({"loading": body(mass=None)}, "unsupported"),
        ({"loading": SetLoad("external", 52.5)}, "unsupported"),
    ],
)
def test_manual_preview_rejects_mismatches_and_unsupported_settings(changes, message):
    event, context = adapted(current=replace(PRESCRIPTION, set_count=4))
    equipment = replace(EQUIPMENT, available_weights_kg=frozenset((50, 60)))
    result = evaluate(event, context=replace(context, equipment=equipment))
    selection = ManualTargetSelection(11, 4, MeasurementUnit.REPS, 9, SetLoad("external", 50))
    with pytest.raises(ValueError, match=message):
        apply_manual_preview(result, result.manual_preview, (replace(selection, **changes),))


@pytest.mark.parametrize(
    "change", ["quantity", "content", "identity", "exercise", "equipment", "phase", "order"]
)
def test_manual_preview_invalidates_after_current_evidence_or_context_changes(change):
    event, context = adapted(current=replace(PRESCRIPTION, set_count=4))
    original = evaluate(event, context=context)
    if change == "quantity":
        context = replace(context, prescription=replace(context.prescription, target_max=11))
    elif change == "content":
        event = recorded(event, repetitions=11)
    elif change == "identity":
        event = logged(9, quantities=(12, 10, 8), reserves=(3, 3, 3))
    elif change == "exercise":
        context = replace(context, actual_exercise_id=14)
    elif change == "equipment":
        context = replace(context, equipment=replace(EQUIPMENT, weight_increment_kg=5))
    elif change == "phase":
        context = replace(context, phase=ScheduledPhase.DELOAD)
    else:
        context = replace(context, position=replace(POSITION, preceding_exercise_ids=(13,)))
    current = evaluate(event, context=context)
    selection = ManualTargetSelection(11, 4, MeasurementUnit.REPS, 9, SetLoad("external", 50))
    with pytest.raises(ValueError, match="stale or unavailable"):
        apply_manual_preview(current, original.manual_preview, (selection,))


def test_severe_history_overrides_another_slots_genuine_reduction_candidate():
    base = reducing()
    events = tuple(
        recorded(event, index=1, repetitions=value, rir=rir)
        for event, value, rir in zip(base, (14, 14, 8, 8), (2, 2, 2, 2), strict=True)
    )
    result = evaluate(*events)
    assert result.primary.reason_code == "unresolved_severe_regression"
    assert result.primary.confidence is Confidence.HIGH
    assert not any(item.goal for item in result.targets)


@pytest.mark.parametrize("context", [target(81), target(84, ScheduledPhase.NORMAL)])
def test_expired_severe_review_overrides_otherwise_usable_phase_source(context):
    prior = (
        sample(1, 4, quantities=(12, 12), rir=4),
        sample(2, 8, quantities=(12, 12), rir=4),
        sample(3, 12, quantities=(8, 8)),
    )
    recent = tuple(sample(i, day, quantities=(8, 8)) for i, day in ((4, 43), (5, 62), (6, 75)))
    result = evaluate(*prior, *recent, context=context)
    assert result.primary.action is Action.MANUAL_REVIEW
    assert result.primary.reason_code == "severe_history_needs_baseline_review"
    assert not result.primary.details.regression
    assert quantities(result) == (None, None)


def test_not_started_phase_and_explicit_deload_reserve():
    result = evaluate(context=target(-1, ScheduledPhase.NOT_STARTED))
    assert result.primary.reason_code == "not_started"
    assert result.primary.action is Action.ESTABLISH_BASELINE
    assert result.manual_preview is None and quantities(result) == (None, None)
    plan = replace(PRESCRIPTION, target_rir=4)
    option = DeloadReserveOverride(ReserveBand(4, 5), "approved in-memory override")
    result = evaluate(sample(1, 34, plan=plan, rir=4), context=target(plan=plan), override=option)
    assert result.primary.action is Action.DELOAD
    assert result.phase_evidence.reserve_source == option.source
    assert all(item.reserve == option.band for item in result.targets)


@pytest.mark.parametrize("age", [22, 57])
def test_adaptation_cannot_restore_an_expired_or_stale_source(age):
    event, context = adapted(current=replace(PRESCRIPTION, set_count=4))
    historical = logged(9, age, quantities=(12, 10, 8), reserves=(3, 3, 3), context=event.context)
    result = evaluate(historical, context=context)
    assert result.primary.reason_code == ("expired" if age == 57 else "continuation_gap_exceeded")
    assert quantities(result) == (None, None, None, None)


def test_quantity_progression_does_not_depend_on_evidence_for_equipment_steps():
    event = logged(1, quantities=(10, 12), reserves=(3, 2))
    result = evaluate(event, context=replace(UPCOMING, equipment=EquipmentCapabilities()))
    assert result.primary.action is Action.INCREASE_REPS
    assert weights(result) == (60, 60) and quantities(result) == (11, 12)


def test_unsupported_equipment_remains_an_independent_notice_on_supported_ceiling_targets():
    result = evaluate(*ceilings(), context=replace(UPCOMING, equipment=EquipmentCapabilities()))
    assert result.primary.action is Action.MAINTAIN
    notice = next(item for item in result.notices if item.code == "external_weight_step_missing")
    assert set_ids(notice.evidence) == [11, 21]
    assert weights(result) == (60, 60)


def test_equalization_keeps_only_the_selected_lighter_slot_action():
    context = replace(UPCOMING, prescription=replace(PRESCRIPTION, set_count=3), equipment=MIXED)
    result = evaluate(*ceilings(loads=(60, 55, 50)), context=context)
    assert result.primary.action is Action.EQUALIZE_WEIGHT
    assert weights(result) == (60, 57.5, 50) and quantities(result) == (12, 8, 12)
    assert [item.decision.action for item in result.targets] == [
        Action.MAINTAIN,
        Action.EQUALIZE_WEIGHT,
        Action.MAINTAIN,
    ]


def test_timed_load_increase_keeps_exact_plan_minimum_and_no_reserve():
    result = evaluate(
        *timed_history((60, 60), (60, 60)),
        context=replace(
            UPCOMING,
            prescription=TIMED,
            equipment=EQUIPMENT,
        ),
    )
    assert result.primary.action is Action.INCREASE_WEIGHT
    assert quantities(result) == (30, 30)
    assert all(item.reserve is None and item.goal.unit == "seconds" for item in result.targets)


def test_timed_maintenance_keeps_below_plan_quantity_provisionally():
    result = evaluate(*timed_history((20, 40)), context=replace(UPCOMING, prescription=TIMED))
    assert quantities(result) == (20, 40)
    assert result.targets[0].status is TargetStatus.PROVISIONAL
    assert result.target_confidence is Confidence.LOW


def test_manual_preview_for_missing_setting_preserves_established_independent_target():
    event = logged(1, quantities=(10, 10), reserves=(2, 2), loads=(60, None))
    result = evaluate(event)
    assert result.targets[0].status is TargetStatus.ESTABLISHED
    assert result.targets[1].decision.reason_code == "load_setting_missing"
    selected = ManualTargetSelection(11, 2, MeasurementUnit.REPS, 8, SetLoad("external", 50))
    preview = apply_manual_preview(result, result.manual_preview, (selected,))
    assert preview.targets[0] is result.targets[0]
    assert preview.targets[1].status is TargetStatus.MANUAL
    assert evaluate(event) == result


def test_preview_fingerprint_is_stable_with_invalid_raw_float_and_reordered_history():
    event, context = adapted(current=replace(PRESCRIPTION, set_count=4))
    prior = logged(2, 8, quantities=(float("nan"), 9, 8), reserves=(3, 3, 3))
    first = evaluate(prior, event, context=context)
    repeated = evaluate(event, recorded(prior, repetitions=float("nan")), context=context)
    assert first.manual_preview is not None
    assert first.manual_preview == repeated.manual_preview
    # The record and slot identities stay the same when the earlier content is corrected.
    different = evaluate(event, recorded(prior, repetitions=9), context=context)
    assert different.manual_preview != first.manual_preview


def test_conflicting_phase_proposal_and_forged_target_direction_are_rejected():
    current = analysis(logged(1, quantities=(10, 11), reserves=(3, 2)))
    ordinary = propose_ordinary_progression(current)
    phase = propose_phase_progression(current)
    mismatch = _resolve_proposals(current, ordinary, replace(phase, kind=PhaseProposalKind.DELOAD))
    assert mismatch.primary.reason_code == "proposal_context_mismatch"
    forged = replace(ordinary.change, targets=(replace(ordinary.change.targets[0], quantity=9),))
    result = _resolve_proposals(current, replace(ordinary, change=forged), phase)
    assert result.primary.reason_code == "invalid_proposal_target"


def test_malformed_analysis_still_returns_every_required_unavailable_slot():
    current = analysis(logged(1))
    result = resolve_exercise(replace(current, slots=current.slots[:1]))
    assert result.primary.reason_code == "proposal_context_mismatch"
    assert [item.slot for item in result.targets] == [1, 2]
    assert all(
        item.goal is None and item.target_confidence is Confidence.LOW for item in result.targets
    )


def test_conflicting_reported_deload_reduction_cannot_be_rendered_as_fact():
    current = analysis(sample(1, 34), context=target())
    phase = propose_phase_progression(current)
    ordinary = propose_ordinary_progression(current)
    forged = replace(phase.targets[0], relative_reduction=Fraction(3, 10))
    result = _resolve_proposals(
        current, ordinary, replace(phase, targets=(forged, phase.targets[1]))
    )
    assert result.primary.reason_code == "invalid_proposal_target"
    assert quantities(result) == (None, None)


def test_severe_context_cannot_reuse_an_old_manual_preview_scope():
    event, context = adapted(current=replace(PRESCRIPTION, set_count=4))
    initial = evaluate(event, context=context)
    baseline = (
        logged(3, 16, quantities=(14, 10, 10, 10), reserves=(2, 2, 2, 2)),
        logged(4, 12, quantities=(14, 10, 10, 10), reserves=(2, 2, 2, 2)),
        logged(5, 8, quantities=(8, 10, 10, 10), reserves=(2, 2, 2, 2)),
    )
    latest = replace(
        context, as_of=AS_OF + timedelta(days=1), scheduled_date=AS_OF + timedelta(days=1)
    )
    blocked = evaluate(*baseline, context=latest)
    assert blocked.primary.reason_code == "unresolved_severe_regression"
    assert blocked.manual_preview is None
    selected = ManualTargetSelection(11, 4, MeasurementUnit.REPS, 8, SetLoad("external", 50))
    with pytest.raises(ValueError, match="stale or unavailable"):
        apply_manual_preview(blocked, initial.manual_preview, (selected,))
