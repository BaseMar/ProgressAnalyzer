from dataclasses import FrozenInstanceError, replace
from datetime import time, timedelta
from fractions import Fraction

import pytest

from metrics.vnext_decision import resolve_exercise
from metrics.vnext_history import select_history
from metrics.vnext_history_assessment import analyze_set_history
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
from models.progression_vnext.evidence import Attribution
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.history_assessment import ManualSettingChange
from models.progression_vnext.phase_proposal import (
    DeloadReserveOverride,
    PhaseProposalKind,
    ReductionDimension,
)
from models.progression_vnext.proposal import ProposalScope
from models.progression_vnext.recommendation import Action, ReserveBand, TargetStatus
from models.training_plan import ProgressionSettings
from test_vnext_bodyweight_load import assisted, body
from test_vnext_history import AS_OF, CONTEXT, POSITION, PRESCRIPTION, UPCOMING, omission
from test_vnext_ordinary_proposals import codes, logged, set_ids
from test_vnext_performance import partial
from test_vnext_timed_proposals import observation as timed_observation

ANCHOR = AS_OF - timedelta(days=42)
BLOCK = ProgressionSettings(ANCHOR, 6)
EQUIPMENT = EquipmentCapabilities(2.5)


def on(day):
    return ANCHOR + timedelta(days=day)


def target(
    day=38,
    phase=ScheduledPhase.DELOAD,
    *,
    plan=PRESCRIPTION,
    block=BLOCK,
    as_of=None,
    equipment=EQUIPMENT,
    position=POSITION,
):
    return replace(
        UPCOMING,
        as_of=on(day if as_of is None else as_of),
        scheduled_date=on(day),
        phase=phase,
        block=block,
        prescription=plan,
        equipment=equipment,
        position=position,
    )


def sample(
    session,
    day,
    *,
    scheduled=None,
    phase=HistoricalPhase.NORMAL,
    block=BLOCK,
    position=POSITION,
    plan=PRESCRIPTION,
    quantities=(10, 10),
    loads=None,
    rir=2,
    start=None,
):
    date = on(day)
    age = (AS_OF - date).days
    context = replace(
        CONTEXT,
        phase=phase,
        block=block,
        prescription=plan,
        position=position,
        scheduled_date=on(day if scheduled is None else scheduled),
    )
    if plan.unit is MeasurementUnit.SECONDS:
        event = timed_observation(
            session, age, quantities, plan=plan, phase=phase, loads=loads, start=start
        )
        return replace(event, context=context)
    return logged(
        session,
        age,
        context=context,
        quantities=quantities,
        reserves=(rir, rir),
        loads=loads,
        start=start,
    )


def history(*events, context=None, changes=frozenset()):
    return analyze_set_history(
        assess_history(select_history(context or target(), events)), manual_setting_changes=changes
    )


def offer(*events, context=None, override=None):
    return propose_phase_progression(history(*events, context=context), reserve_override=override)


def deload(session, day, **kwargs):
    return sample(session, day, phase=HistoricalPhase.DELOAD, loads=(40, 40), **kwargs)


def quantities(result):
    return tuple(slot.target.quantity for slot in result.targets)


def weights(result):
    return tuple(slot.target.loading.external_weight_kg for slot in result.targets)


@pytest.mark.parametrize(
    ("day", "phase", "block", "kind", "cycle"),
    [
        (-1, ScheduledPhase.NOT_STARTED, BLOCK, PhaseProposalKind.NONE, None),
        (0, ScheduledPhase.NORMAL, BLOCK, PhaseProposalKind.NONE, 1),
        (34, ScheduledPhase.NORMAL, BLOCK, PhaseProposalKind.NONE, 1),
        (35, ScheduledPhase.DELOAD, BLOCK, PhaseProposalKind.DELOAD, 1),
        (41, ScheduledPhase.DELOAD, BLOCK, PhaseProposalKind.DELOAD, 1),
        (42, ScheduledPhase.NORMAL, BLOCK, PhaseProposalKind.RETURN, 2),
        (77, ScheduledPhase.DELOAD, BLOCK, PhaseProposalKind.DELOAD, 2),
        (84, ScheduledPhase.NORMAL, BLOCK, PhaseProposalKind.RETURN, 3),
        (38, ScheduledPhase.UNCONFIGURED, None, PhaseProposalKind.NONE, None),
    ],
)
def test_saved_seven_day_intervals_control_phase_and_cycle(day, phase, block, kind, cycle):
    result = offer(context=target(day, phase, block=block))
    assert result.kind is kind
    assert (result.phase.cycle if result.phase else None) == cycle
    if phase is ScheduledPhase.NOT_STARTED:
        assert result.phase.phase == "not_started"
    if kind is PhaseProposalKind.RETURN:
        assert result.boundary.ordinary_from == on(day)
        assert result.boundary.reference_cycle.cycle == cycle - 1


@pytest.mark.parametrize(
    "context",
    [target(block=None), target(day=32), target(position=replace(POSITION, plan_created_at=None))],
)
def test_deload_needs_verified_upcoming_saved_context(context):
    result = offer(sample(1, 25), context=context)
    assert result.kind is PhaseProposalKind.DELOAD
    assert not result.targets and result.reserve is None
    assert "upcoming_phase_context_unverified" in codes(result)


def test_latest_ordinary_execution_in_applicable_cycle_defines_deload():
    before_first_cycle = sample(1, 26, loads=(100, 100))
    highest = sample(2, 65, loads=(80, 80))
    latest = sample(3, 73, quantities=(14, 7))
    result = offer(before_first_cycle, highest, latest, context=target(78))
    assert result.source.observation.evidence.event == latest
    assert result.source_cycle.cycle == 2
    assert result.source_age_days == result.source_continuation_gap_days == 5
    assert quantities(result) == (12, 7)
    assert weights(result) == (40, 40)
    assert result.reserve == ReserveBand(3, 4)
    assert all(slot.target.target_rir is None for slot in result.targets)
    assert [set_ids(slot.target.evidence) for slot in result.targets] == [[31], [32]]


@pytest.mark.parametrize(
    ("latest", "code"),
    [
        (partial(sample(2, 32)), "phase_source_incomplete"),
        (replace(sample(2, 32), attribution=Attribution.AMBIGUOUS), "ambiguous_occurrence"),
        (omission(2, 10, sample(2, 32).context), "latest_ordinary_source_omitted"),
        (sample(2, 32, phase=HistoricalPhase.UNKNOWN), "ordinary_source_phase_unverified"),
        (sample(2, 32, block=None), "ordinary_source_cycle_unverified"),
        (
            sample(2, 32, phase=HistoricalPhase.ORDINARY_UNCONFIGURED, block=None),
            "ordinary_source_cycle_unverified",
        ),
        (sample(2, 32, block=replace(BLOCK, block_weeks=7)), "ordinary_source_cycle_unverified"),
        (sample(2, 32, scheduled=-1), "ordinary_source_cycle_unverified"),
        (
            sample(2, 32, plan=replace(PRESCRIPTION, target_max=13)),
            "ordinary_source_adaptation_required",
        ),
        (
            sample(
                2, 32, position=replace(POSITION, exercise_position=2, preceding_exercise_ids=(13,))
            ),
            "ordinary_source_adaptation_required",
        ),
    ],
)
def test_latest_unusable_source_blocks_without_falling_back(latest, code):
    result = offer(sample(1, 26), latest)
    assert result.source.observation.evidence.event == latest
    assert not result.targets and result.reserve is None
    assert code in codes(result)
    assert all(item.action is Action.DELOAD for item in result.limits)


def test_cycle_keeps_compatible_version_lineage_and_excludes_recycled_plan_id():
    older = sample(1, 30, position=replace(POSITION, version_id=1, day_id=9, plan_exercise_id=7))
    recreated = sample(
        2,
        32,
        position=replace(POSITION, plan_created_at=POSITION.plan_created_at + timedelta(days=1)),
    )
    result = offer(older, recreated)
    assert result.source.observation.evidence.event == older
    assert result.source_cycle.cycle_start == on(0)
    assert weights(result) == (40, 40)
    assert "no_ordinary_source_in_cycle" in codes(offer(recreated))


def test_unrelated_absence_cannot_be_an_ordinary_omission():
    actual = sample(1, 30)
    other_position = replace(POSITION, plan_id=15, history_key="elsewhere")
    unrelated = omission(2, 10, sample(2, 32, position=other_position).context)
    assert offer(actual, unrelated).source.observation.evidence.event == actual


@pytest.mark.parametrize(
    ("day", "phase", "other_day", "action", "weight", "unverified_reason"),
    [
        pytest.param(
            38,
            ScheduledPhase.DELOAD,
            34,
            Action.DELOAD,
            40,
            "ordinary_source_cycle_unverified",
            id="deload",
        ),
        pytest.param(
            42,
            ScheduledPhase.NORMAL,
            34,
            Action.ESTABLISH_BASELINE,
            60,
            "ordinary_source_cycle_unverified",
            id="before-return-boundary",
        ),
        pytest.param(
            43,
            ScheduledPhase.NORMAL,
            42,
            Action.ESTABLISH_BASELINE,
            60,
            "ordinary_return_baseline_unestablished",
            id="after-return-boundary",
        ),
    ],
)
@pytest.mark.parametrize(
    ("version", "history_key"),
    [
        pytest.param(1, "different-workout", id="unrelated-v1"),
        pytest.param(2, "different-workout", id="unrelated-v2"),
        pytest.param(1, None, id="unknown-lineage-v1"),
    ],
)
def test_phase_evidence_distinguishes_unrelated_workouts_across_revisions(
    day, phase, other_day, action, weight, unverified_reason, version, history_key
):
    own_position = replace(POSITION, version_id=1, day_id=1, plan_exercise_id=1)
    own = sample(1, 30, position=own_position)
    other = sample(
        2,
        other_day,
        position=replace(
            own_position,
            version_id=version,
            day_id=2,
            workout_position=2,
            plan_exercise_id=2,
            exercise_position=2,
            history_key=history_key,
            preceding_exercise_ids=(22,),
        ),
    )
    upcoming = target(day, phase)
    control = resolve_exercise(history(own, context=upcoming))
    result = resolve_exercise(history(own, other, context=upcoming))

    assert control.primary.action is action
    assert control.phase_evidence.source == own.source
    assert [entry.goal.weight for entry in control.targets] == [weight, weight]
    if history_key is None:
        assert result.primary.action is Action.MANUAL_REVIEW
        assert result.primary.reason_code == unverified_reason
        assert result.primary.evidence.executions == (other.source,)
        assert all(entry.goal is None for entry in result.targets)
    else:
        assert result.primary == control.primary
        assert result.targets == control.targets
        assert result.phase_evidence == control.phase_evidence
        assert result.primary.evidence.executions == (own.source,)
        assert [set_ids(entry.decision.evidence) for entry in result.targets] == [[11], [12]]


def test_fresh_baseline_retains_same_lineage_when_workout_position_moves():
    own_position = replace(POSITION, version_id=1, day_id=9, workout_position=2, plan_exercise_id=7)
    own = sample(1, 42, position=own_position)

    result = offer(own, context=target(43, ScheduledPhase.NORMAL))

    assert result.fresh_baseline.executions == (own.source,)
    assert set_ids(result.fresh_baseline) == [11, 12]
    assert not result.requires_ordinary_return


@pytest.mark.parametrize(("start", "selected"), [(time(18), 2), (time(8), None), (None, None)])
def test_same_day_source_keeps_order_and_all_ambiguous_evidence(start, selected):
    morning = sample(1, 33, start=time(8))
    later = sample(2, 33, start=start, loads=(55, 55))
    result = offer(later, morning)
    assert result == offer(morning, later)
    if selected is None:
        assert result.source is None
        limit = next(
            item for item in result.limits if item.reason == "ordinary_source_order_unresolved"
        )
        assert {item.session_id for item in limit.evidence.executions} == {1, 2}
        assert not result.targets
    else:
        assert result.source.observation.evidence.event == later and result.targets


def test_recent_or_repeated_deloads_never_supply_deload_weight_or_refresh_ordinary_age():
    actual = sample(1, 30)
    first, second = deload(2, 35), deload(3, 36)
    original = offer(actual)
    repeated = offer(actual, first, second)
    assert repeated.source.observation.evidence.event == actual
    assert weights(repeated) == weights(original) == (40, 40)
    assert repeated.source_age_days == original.source_age_days == 8
    assert "no_ordinary_source_in_cycle" in codes(offer(first, second))
    future = sample(4, 39)
    assert offer(actual, future).source.observation.evidence.event == actual


@pytest.mark.parametrize(
    ("age", "reason"),
    [(56, "ordinary_source_continuation_gap_exceeded"), (57, "ordinary_source_expired")],
)
def test_exact_age_limit_is_distinct_from_continuation(age, reason):
    long_block = ProgressionSettings(ANCHOR, 8)
    actual = sample(1, 0, block=long_block)
    result = offer(actual, context=target(age, ScheduledPhase.NORMAL, block=long_block))
    assert result.source_age_days == age
    assert result.source_continuation_gap_days == age
    assert reason in codes(result)


@pytest.mark.parametrize(("gap", "supported"), [(21, True), (22, False)])
def test_scheduled_continuation_gap_inclusive_and_unaffected_by_deload(gap, supported):
    ordinary = sample(1, 42 - gap)
    result = offer(ordinary, deload(2, 40), context=target(42, ScheduledPhase.NORMAL, as_of=41))
    assert result.source_age_days == gap - 1
    assert result.source_continuation_gap_days == gap
    assert bool(result.targets) is supported
    if not supported:
        assert "ordinary_source_continuation_gap_exceeded" in codes(result)


@pytest.mark.parametrize(
    ("step", "current", "available", "expected", "reason"),
    [
        (2.5, 60, None, 40, None),
        (10, 100, None, 70, None),
        (20, 100, None, 60, None),
        (2.5, 60, frozenset({60, 42.5, 37.5}), 37.5, None),
        (2.5, 60, frozenset({60, 41}), None, "deload_weight_reduction_infeasible"),
        (2.5, 60, frozenset({40}), None, "phase_source_weight_unavailable"),
        (None, 60, None, None, "deload_weight_step_missing"),
        (3, 5, None, None, "deload_weight_reduction_infeasible"),
        (5, 0, None, None, "deload_weight_reduction_infeasible"),
    ],
)
def test_external_deload_exact_weight_grid_and_cap(step, current, available, expected, reason):
    equipment = EquipmentCapabilities(step, available_weights_kg=available)
    result = offer(sample(1, 33, loads=(current, current)), context=target(equipment=equipment))
    if reason:
        assert not result.targets and result.reserve is None and reason in codes(result)
    else:
        assert weights(result) == (expected, expected)
        assert quantities(result) == (10, 10)
        assert result.targets[0].reduction_dimension is ReductionDimension.WEIGHT
        assert (
            result.targets[0].relative_reduction
            == (Fraction(current) - Fraction(expected)) / current
        )


@pytest.mark.parametrize(
    ("unit", "quantity", "maximum", "load", "expected"),
    [
        (MeasurementUnit.REPS, 10, 12, body(mass=None), 7),
        (MeasurementUnit.REPS, 5, 12, assisted(mass=None, added=5), 3),
        (MeasurementUnit.REPS, 2, 12, body(), None),
        (MeasurementUnit.REPS, 20, 12, body(), 12),
        (MeasurementUnit.REPS, 21, 12, body(), None),
        (MeasurementUnit.SECONDS, 30, 60, 40, 21),
        (MeasurementUnit.SECONDS, 45, 60, 40, 31),
        (MeasurementUnit.SECONDS, 60, 60, assisted(mass=None), 42),
        (MeasurementUnit.SECONDS, 2, 60, body(), None),
    ],
)
def test_quantity_deload_preserves_settings_and_uses_actual_quantity(
    unit, quantity, maximum, load, expected
):
    reps = unit is MeasurementUnit.REPS
    plan = Prescription(2, 8 if reps else 30, maximum, unit, 2 if reps else None)
    event = sample(1, 33, plan=plan, quantities=(quantity, quantity), loads=(load, load))
    result = offer(event, context=target(plan=plan, equipment=EquipmentCapabilities()))
    if expected is None:
        assert not result.targets and result.reserve is None
        assert "deload_quantity_reduction_infeasible" in codes(result)
    else:
        assert quantities(result) == (expected, expected)
        assert result.reserve == (ReserveBand(3, 4) if reps else None)
        for original, slot in zip(event.sets, result.targets, strict=True):
            assert slot.target.loading == replace(original.load, body_mass_kg=None)
            assert slot.target.target_rir is None
            assert slot.relative_reduction == Fraction(quantity - expected, quantity)
            assert slot.reduction_dimension is (
                ReductionDimension.REPS if reps else ReductionDimension.TIME
            )


@pytest.mark.parametrize(
    ("ordinary", "override", "band", "reason"),
    [
        (2, None, ReserveBand(3, 4), None),
        (3, None, ReserveBand(3, 4), None),
        (4, None, None, "explicit_deload_reserve_required"),
        (5, None, None, "explicit_deload_reserve_required"),
        (None, None, None, "ordinary_reserve_unknown"),
        (4, DeloadReserveOverride(ReserveBand(4, 6), "approved reserve"), ReserveBand(4, 6), None),
        (
            5,
            DeloadReserveOverride(ReserveBand(4, 6), "approved reserve"),
            None,
            "deload_reserve_below_ordinary",
        ),
    ],
)
def test_deload_reserve_band_never_asks_for_less_reserve(ordinary, override, band, reason):
    plan = replace(PRESCRIPTION, target_rir=ordinary)
    result = offer(
        sample(1, 30, plan=plan, rir=ordinary or 2), context=target(plan=plan), override=override
    )
    assert result.reserve == band
    assert bool(result.targets) is (band is not None)
    if reason:
        assert reason in codes(result)
    if band and override:
        assert result.reserve_source == override.source


def test_one_unsupported_slot_withholds_all_targets_and_no_ordinary_editor_action():
    event = sample(1, 34, loads=(body(), assisted(None)))
    result = offer(event)
    assert result.source.observation.evidence.event == event
    assert not result.targets and result.reserve is None
    assert any(limit.working_slot == 2 for limit in result.limits)
    assert all(limit.action is Action.DELOAD for limit in result.limits)


def test_first_return_restores_ordinary_basis_without_counting_a_performance():
    earlier = sample(1, 34)
    exercise_deload = deload(2, 39)
    context = target(42, ScheduledPhase.NORMAL)
    analysis = history(earlier, exercise_deload, context=context)
    result = propose_phase_progression(analysis)
    assert result.kind is PhaseProposalKind.RETURN and result.requires_ordinary_return
    assert result.boundary.performed_deloads.executions == (exercise_deload.source,)
    assert result.source.observation.evidence.event == earlier
    assert quantities(result) == (10, 10) and weights(result) == (60, 60)
    assert all(slot.target.target_rir == 2 for slot in result.targets)
    assert all(slot.target.status is TargetStatus.PROVISIONAL for slot in result.targets)
    assert all(slot.reduction_dimension is None for slot in result.targets)
    assert not result.fresh_baseline.executions
    assert propose_ordinary_progression(analysis).scope is ProposalScope.RETURN_DEFERRED


@pytest.mark.parametrize("timed", [False, True])
def test_fresh_recorded_work_resets_all_ordinary_confirmations_after_unperformed_deload(timed):
    plan = Prescription(2, 30, 60, MeasurementUnit.SECONDS) if timed else PRESCRIPTION
    values = (60, 60) if timed else (12, 12)
    before = tuple(sample(i, 30 + i, plan=plan, quantities=values) for i in range(1, 4))
    fresh = sample(4, 42, plan=plan, quantities=values)
    context = target(43, ScheduledPhase.NORMAL, plan=plan)
    analysis = history(*before, fresh, context=context)
    result = propose_phase_progression(analysis)
    assert not result.requires_ordinary_return and not result.targets
    assert result.fresh_baseline.executions == (fresh.source,)
    assert not result.boundary.performed_deloads.executions
    assert (
        analysis.performance.history.ordinary_window[-1].comparison_boundary
        is HistoryReason.DELOAD_RESET
    )
    assert all(len(slot.window) == 1 and not slot.regression.trials for slot in analysis.slots)
    assert all(slot.persistent_window.observed_dates == 1 for slot in analysis.slots)
    assert propose_ordinary_progression(analysis).change is None


@pytest.mark.parametrize("partial_attempt", [True, False])
def test_failed_return_attempt_does_not_authorize_an_earlier_automatic_target(partial_attempt):
    previous = sample(1, 34)
    attempt = sample(2, 42, quantities=(10, 10) if partial_attempt else (7, 7), rir=1)
    if partial_attempt:
        attempt = partial(attempt)
    result = offer(previous, attempt, context=target(43, ScheduledPhase.NORMAL))
    assert result.requires_ordinary_return and not result.targets
    assert "ordinary_return_baseline_unestablished" in codes(result)


def test_moved_deload_after_an_older_success_starts_a_new_return_window():
    prior = sample(1, 34)
    older_success = sample(2, 43)
    moved = deload(3, 44, scheduled=39)
    context = target(45, ScheduledPhase.NORMAL)
    pending = offer(prior, older_success, moved, context=context)
    assert pending.boundary.ordinary_from == on(45)
    assert pending.boundary.performed_deloads.executions == (moved.source,)
    assert pending.requires_ordinary_return and pending.source.observation.evidence.event == prior
    assert quantities(pending) == (10, 10)
    returned = sample(4, 45, rir=3)
    analysis = history(prior, older_success, moved, returned, context=context)
    assert propose_phase_progression(analysis).fresh_baseline.executions == (returned.source,)
    assert propose_ordinary_progression(analysis).change.action is Action.INCREASE_REPS
    assert all(len(slot.window) == 1 for slot in analysis.slots)


def test_an_omitted_moved_deload_does_not_displace_a_genuine_ordinary_baseline():
    prior = sample(1, 34)
    fresh = sample(2, 42)
    moved = deload(3, 44, scheduled=39)
    skipped = omission(3, -2, moved.context)
    analysis = history(prior, fresh, skipped, context=target(45, ScheduledPhase.NORMAL))
    result = propose_phase_progression(analysis)
    assert result.boundary.omitted_deloads.executions == (skipped.source,)
    assert not result.boundary.performed_deloads.executions
    assert result.boundary.ordinary_from == on(42)
    assert result.fresh_baseline.executions == (fresh.source,)
    assert propose_ordinary_progression(analysis).scope is ProposalScope.ORDINARY


def test_performed_work_during_deload_keeps_its_deload_interpretation():
    prior = sample(1, 34)
    in_deload = deload(2, 38, scheduled=32)
    result = offer(prior, in_deload, context=target(42, ScheduledPhase.NORMAL))
    assert result.boundary.performed_deloads.executions == (in_deload.source,)
    assert result.source.observation.evidence.event == prior


def test_moved_early_deload_carries_its_current_cycle_identity():
    prior = sample(1, 25)
    moved = deload(2, 29, scheduled=37)
    result = offer(prior, moved, context=target(31, ScheduledPhase.NORMAL))
    assert result.boundary.reference_cycle.cycle == 1
    assert result.boundary.ordinary_from == on(30)
    assert result.requires_ordinary_return and weights(result) == (60, 60)


@pytest.mark.parametrize(
    "other_position",
    [
        replace(POSITION, plan_id=9),
        replace(
            POSITION,
            version_id=POSITION.version_id + 1,
            day_id=POSITION.day_id + 1,
            workout_position=POSITION.workout_position + 1,
            history_key="independent-workout",
        ),
    ],
)
def test_unrelated_deload_stays_visible_without_controlling_ordinary_scope(other_position):
    unrelated = deload(2, 30, scheduled=37, position=other_position)
    ordinary = sample(1, 28, rir=3)
    analysis = history(ordinary, unrelated, context=target(31, ScheduledPhase.NORMAL))
    assert propose_phase_progression(analysis).kind is PhaseProposalKind.NONE
    assert analysis.performance.history.days[-1].observations[0].evidence.event == unrelated
    assert propose_ordinary_progression(analysis).change.action is Action.INCREASE_REPS


def test_changed_workout_position_without_lineage_cannot_rule_out_a_relevant_deload():
    unknown_position = replace(
        POSITION,
        version_id=POSITION.version_id + 1,
        day_id=POSITION.day_id + 1,
        workout_position=POSITION.workout_position + 1,
        history_key=None,
    )
    suspect = deload(2, 30, scheduled=37, position=unknown_position)
    result = offer(sample(1, 28, rir=3), suspect, context=target(31, ScheduledPhase.NORMAL))
    assert result.boundary.unverified_deloads.executions == (suspect.source,)
    assert "deload_boundary_unverified" in codes(result) and not result.targets


def test_retained_deload_without_its_original_block_cannot_prove_return_boundary():
    suspect = deload(2, 39, block=None)
    result = offer(sample(1, 34), suspect, context=target(42, ScheduledPhase.NORMAL))
    assert result.boundary.unverified_deloads.executions == (suspect.source,)
    assert "deload_boundary_unverified" in codes(result) and not result.targets


def test_unknown_phase_between_the_reference_and_return_remains_a_limitation():
    older = sample(1, 34)
    uncertain = sample(2, 39, phase=HistoricalPhase.UNKNOWN, block=None)
    result = offer(older, uncertain, context=target(42, ScheduledPhase.NORMAL))
    assert result.requires_ordinary_return and not result.targets
    limit = next(
        item for item in result.limits if item.reason == "ordinary_source_boundary_unverified"
    )
    assert limit.evidence.executions == (uncertain.source,)


def test_previous_cycle_success_cannot_supply_a_new_cycle_baseline():
    prior = sample(1, 34)
    early_cycle_two = sample(2, 43)
    later_cycle_two = sample(3, 73)
    result = offer(
        prior, early_cycle_two, later_cycle_two, context=target(84, ScheduledPhase.NORMAL)
    )
    assert result.boundary.reference_cycle.cycle == 2
    assert result.requires_ordinary_return
    assert result.source.observation.evidence.event == later_cycle_two


def test_older_verified_cycle_boundary_does_not_create_cross_cycle_severe_regression():
    observations = (
        sample(1, 32, quantities=(12, 12), rir=4),
        sample(2, 34, quantities=(12, 12), rir=4),
        sample(3, 43, quantities=(8, 8)),
    )
    result = offer(*observations, context=target(55, ScheduledPhase.NORMAL))
    assert result.fresh_baseline.executions == (observations[-1].source,)
    assert "unresolved_severe_regression" not in codes(result)
    assert (
        result.history.performance.history.days[-1].comparison_boundary
        is HistoryReason.DELOAD_RESET
    )


def test_moderate_regression_uses_latest_actual_source_only_when_deload_is_configured():
    observed = (
        sample(1, 26, quantities=(10, 10)),
        sample(2, 29, quantities=(10, 10)),
        sample(3, 33, quantities=(8, 8)),
    )
    ordinary = offer(*observed, context=target(34, ScheduledPhase.NORMAL))
    assert ordinary.kind is PhaseProposalKind.NONE and not ordinary.targets
    result = offer(*observed)
    assert result.source.observation.evidence.event == observed[-1]
    assert quantities(result) == (8, 8) and weights(result) == (40, 40)


def test_timed_return_reuses_ordinary_duration_and_setting_without_reserve():
    plan = Prescription(2, 30, 60, MeasurementUnit.SECONDS)
    ordinary = sample(1, 34, plan=plan, quantities=(45, 50), loads=(40, 40))
    reduced = sample(
        2, 39, plan=plan, quantities=(31, 35), loads=(40, 40), phase=HistoricalPhase.DELOAD
    )
    result = offer(ordinary, reduced, context=target(42, ScheduledPhase.NORMAL, plan=plan))
    assert result.requires_ordinary_return and not result.fresh_baseline.executions
    assert quantities(result) == (45, 50) and weights(result) == (40, 40)
    assert result.reserve is None
    assert all(item.target.target_rir is None for item in result.targets)


def test_return_requires_review_if_ordinary_source_setting_is_no_longer_supported():
    original = sample(1, 34)
    context = target(
        42,
        ScheduledPhase.NORMAL,
        equipment=EquipmentCapabilities(available_weights_kg=frozenset({40})),
    )
    result = offer(original, deload(2, 39), context=context)
    assert result.source.observation.evidence.event == original
    assert "phase_source_weight_unavailable" in codes(result) and not result.targets


@pytest.mark.parametrize("upcoming", [target(), target(42, ScheduledPhase.NORMAL)])
def test_severe_regression_blocks_both_proposals_and_deload_cannot_recover(upcoming):
    ordinary = (
        sample(1, 23, quantities=(12, 12), rir=4),
        sample(2, 27, quantities=(12, 12), rir=4),
        sample(3, 32, quantities=(8, 8)),
    )
    result = offer(*ordinary, deload(4, 36), context=upcoming)
    assert "unresolved_severe_regression" in codes(result)
    assert not result.targets and result.reserve is None


def test_severe_history_survives_return_reset_until_actual_clearance():
    prior = (
        sample(1, 23, quantities=(12, 12), rir=4),
        sample(2, 27, quantities=(12, 12), rir=4),
        sample(3, 32, quantities=(8, 8)),
    )
    context = target(44, ScheduledPhase.NORMAL)
    still_severe = sample(5, 42, quantities=(8, 8))
    blocked = offer(*prior, deload(4, 38), still_severe, context=context)
    assert not blocked.fresh_baseline.executions
    assert "unresolved_severe_regression" in codes(blocked)
    recovered = sample(6, 43, quantities=(11, 11), rir=3)
    analysis = history(*prior, deload(4, 38), still_severe, recovered, context=context)
    result = propose_phase_progression(analysis)
    assert "unresolved_severe_regression" not in codes(result)
    assert result.fresh_baseline.executions == (recovered.source,)
    assert all(len(slot.window) == 2 for slot in analysis.slots)


def test_manual_setting_metadata_without_new_ordinary_work_cannot_clear_severe():
    prior = (
        sample(1, 23, quantities=(12, 12), rir=4),
        sample(2, 27, quantities=(12, 12), rir=4),
        sample(3, 32, quantities=(8, 8)),
    )
    only_deload = deload(4, 38)
    planned = sample(5, 42, quantities=(11, 11), loads=(50, 50))
    changes = frozenset(
        ManualSettingChange(before.source, after.source)
        for before, after in zip(prior[-1].sets, planned.sets, strict=True)
    )
    context = target(42, ScheduledPhase.NORMAL)
    analysis = history(*prior, only_deload, context=context, changes=changes)
    result = propose_phase_progression(analysis)
    assert "unresolved_severe_regression" in codes(result)
    assert result.requires_ordinary_return and not result.targets


@pytest.mark.parametrize("context", [target(81), target(84, ScheduledPhase.NORMAL)])
def test_expired_severe_review_blocks_an_otherwise_ready_phase_target(context):
    prior = (
        sample(1, 4, quantities=(12, 12), rir=4),
        sample(2, 8, quantities=(12, 12), rir=4),
        sample(3, 12, quantities=(8, 8)),
    )
    recent = tuple(sample(i, day, quantities=(8, 8)) for i, day in ((4, 43), (5, 62), (6, 75)))
    analysis = history(*prior, *recent, context=context)
    result = propose_phase_progression(analysis)
    assert "severe_history_needs_baseline_review" in codes(result)
    assert not result.targets and not result.fresh_baseline.executions


def test_phase_proposals_and_evidence_are_frozen():
    result = offer(sample(1, 33))
    with pytest.raises(FrozenInstanceError):
        result.targets[0].relative_reduction = 0
    with pytest.raises(ValueError, match="tuple"):
        replace(result, targets=list(result.targets))
    with pytest.raises(ValueError, match="both bounds"):
        DeloadReserveOverride(ReserveBand(5), "approved reserve")
