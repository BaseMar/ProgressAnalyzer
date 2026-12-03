"""Prepare plan inputs once, then apply decisions for the selected workout."""

from sqlalchemy.engine import Engine

from db.plan_adherence import load_plan_performance
from db.read_cache import read_cached, read_scope, shared_read_connection
from db.training_plans import load_plan_creation_time, load_training_plan_versions
from db.vnext_history import load_history_candidates
from metrics.recommendation_history import approved_alternatives
from metrics.training_block import training_block_phase
from metrics.vnext_decision import resolve_exercise
from metrics.vnext_history import select_history
from metrics.vnext_history_assessment import analyze_set_history
from metrics.vnext_performance import assess_history
from models.plan_context import PlanReadContext, PreparedWorkout
from models.progression import RULES_VERSION, ExerciseRecommendation, WorkoutRecommendation
from models.progression_vnext.context import (
    EquipmentCapabilities,
    ExercisePosition,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
    UpcomingContext,
)
from models.progression_vnext.policy import VNextPolicy


def prepare_plan_context(engine, plan_id, start, end, *, as_of, versions=None) -> PlanReadContext:
    """Load current plan snapshots, linked history and the requested preview window."""
    if versions is not None and any(version.plan_id != plan_id for version in versions):
        raise ValueError("Plan versions must belong to the selected plan")
    return _current_plan_context(engine, plan_id, start, end, as_of=as_of)


@read_cached
def _current_plan_context(engine, plan_id, start, end, *, as_of):
    with shared_read_connection(engine) as source:
        versions = tuple(load_training_plan_versions(source, plan_id))
        created_at = load_plan_creation_time(source, plan_id)
        history = load_plan_performance(source, plan_id, start, end, for_selection=True)
    return PlanReadContext(plan_id, as_of, versions, history, (start, end), created_at)


def recommend_prepared_workout(
    engine,
    prepared: PreparedWorkout,
    *,
    policy=VNextPolicy(),
    deload_policy=None,
    substitutions=None,
    replacement_weight_steps=None,
    fresh=False,
):
    """Use the prepared occurrence as a selection, then read its current inputs."""
    _validate_policy(policy, deload_policy)
    with read_scope(fresh=fresh or not isinstance(engine, Engine)):
        return _recommend_snapshot(
            engine,
            refresh_prepared_workout(engine, prepared),
            policy=policy,
            substitutions=substitutions,
            replacement_weight_steps=replacement_weight_steps,
        )


def refresh_prepared_workout(engine, prepared: PreparedWorkout) -> PreparedWorkout:
    """Revalidate the selected occurrence against its effective committed version."""
    selected = prepared.upcoming.slot
    context = _current_plan_context(
        engine, prepared.plan_id, *prepared.window, as_of=prepared.as_of
    )
    try:
        current = context.prepare_workout(selected.day_id, selected.scheduled_date)
        previous_version = next(v for v in prepared.versions if v.version_id == selected.version_id)
        current_version = next(
            v for v in current.versions if v.version_id == current.upcoming.slot.version_id
        )
        if (
            previous_version.version_id != current_version.version_id
            or previous_version.created_at != current_version.created_at
            or prepared.plan_created_at != context.plan_created_at
        ):
            raise ValueError("The selected plan version has changed")
    except (ValueError, StopIteration) as exc:
        raise ValueError("The selected workout changed. Prepare the workout again.") from exc
    return current


def _validate_policy(policy, deload_policy):
    if not isinstance(policy, VNextPolicy) or deload_policy is not None:
        raise TypeError("Active recommendations require VNextPolicy, including its deload policy")


def _actual_exercises(prepared, substitutions):
    upcoming = prepared.upcoming
    substitutions = substitutions or {}
    if substitutions.keys() - {target.plan_exercise_id for target in upcoming.targets}:
        raise ValueError("An alternative must belong to the selected workout")
    alternatives = (
        approved_alternatives(
            prepared.history,
            upcoming.slot,
            tuple(target.exercise for target in upcoming.targets),
            as_of=prepared.as_of,
        )
        if substitutions
        else {}
    )
    actual_exercises = []
    for index, target in enumerate(upcoming.targets, 1):
        planned = target.exercise.exercise_id
        actual = substitutions.get(target.plan_exercise_id, planned)
        if actual != planned and actual not in alternatives.get(index, ()):
            raise ValueError("The replacement is not an approved alternative for this position")
        actual_exercises.append(actual)
    return tuple(actual_exercises)


def _upcoming_context(prepared, index, target, actuals, phase, settings, steps):
    slot = prepared.upcoming.slot
    planned, actual = target.exercise, actuals[index - 1]
    return UpcomingContext(
        actual,
        planned.exercise_id,
        ExercisePosition(
            prepared.plan_id,
            prepared.plan_created_at,
            slot.version_id,
            slot.day_id,
            slot.position,
            target.plan_exercise_id,
            index,
            planned.history_key,
            actuals[: index - 1],
        ),
        Prescription(
            planned.set_count,
            planned.target_min,
            planned.target_max,
            MeasurementUnit(planned.target_unit),
            planned.target_rir if planned.target_unit == "reps" else None,
        ),
        ScheduledPhase(phase.phase),
        prepared.as_of,
        slot.scheduled_date,
        EquipmentCapabilities(
            weight_increment_kg=planned.weight_increment
            if actual == planned.exercise_id
            else steps.get(actual)
        ),
        settings,
    )


@read_cached
def _resolve_upcoming(engine, context, policy):
    candidates = load_history_candidates(engine, context, policy=policy)
    history = select_history(context, candidates, policy=policy)
    return resolve_exercise(analyze_set_history(assess_history(history)))


def _recommend_snapshot(engine, prepared, *, policy, substitutions, replacement_weight_steps):
    upcoming = prepared.upcoming
    slot = upcoming.slot
    settings = prepared.settings_by_version[slot.version_id]
    phase = training_block_phase(slot.scheduled_date, settings)
    steps = replacement_weight_steps or {}
    if slot.session_id is not None or slot.scheduled_date < prepared.as_of:
        code = "already_recorded" if slot.session_id is not None else "past_occurrence"
        reason = (
            "This workout is already linked."
            if slot.session_id is not None
            else ("Choose a scheduled workout on or after the evaluation date.")
        )
        exercises = tuple(
            ExerciseRecommendation(
                item.plan_exercise_id,
                item.exercise.exercise_id,
                item.exercise.exercise_id,
                slot.scheduled_date,
                "insufficient_data",
                (),
                None,
                code,
                reason,
                rules_version=RULES_VERSION,
                required_set_count=item.exercise.set_count,
            )
            for item in upcoming.targets
        )
        return WorkoutRecommendation(phase, exercises, RULES_VERSION)
    if prepared.plan_created_at is None:
        raise ValueError("The plan creation identity could not be verified")
    actuals = _actual_exercises(prepared, substitutions)
    with shared_read_connection(engine) as source:
        exercises = []
        for index, item in enumerate(upcoming.targets, 1):
            context = _upcoming_context(prepared, index, item, actuals, phase, settings, steps)
            decision = _resolve_upcoming(source, context, policy)
            exercises.append(
                ExerciseRecommendation(
                    item.plan_exercise_id,
                    item.exercise.exercise_id,
                    context.actual_exercise_id,
                    slot.scheduled_date,
                    decision.primary.action.value,
                    (),
                    None,
                    decision.primary.reason_code,
                    decision.primary.explanation,
                    decision=decision,
                )
            )
    return WorkoutRecommendation(phase, tuple(exercises), RULES_VERSION)


@read_scope()
@read_cached
def load_workout_recommendations(
    engine,
    plan_id,
    day_id,
    scheduled_date,
    *,
    as_of,
    policy=VNextPolicy(),
    deload_policy=None,
    substitutions=None,
    replacement_weight_steps=None,
):
    _validate_policy(policy, deload_policy)
    with read_scope(fresh=not isinstance(engine, Engine)):
        context = prepare_plan_context(engine, plan_id, scheduled_date, scheduled_date, as_of=as_of)
        return _recommend_snapshot(
            engine,
            context.prepare_workout(day_id, scheduled_date),
            policy=policy,
            substitutions=substitutions,
            replacement_weight_steps=replacement_weight_steps,
        )


def load_normal_workout_recommendations(
    engine,
    plan_id,
    day_id,
    scheduled_date,
    *,
    as_of,
    policy=VNextPolicy(),
    substitutions=None,
    replacement_weight_steps=None,
):
    """Compatibility entry point; reject deload dates rather than prescribe increases."""
    result = load_workout_recommendations(
        engine,
        plan_id,
        day_id,
        scheduled_date,
        as_of=as_of,
        policy=policy,
        substitutions=substitutions,
        replacement_weight_steps=replacement_weight_steps,
    )
    if result.block.phase == "deload":
        raise ValueError("Use load_workout_recommendations for deload dates")
    return result.exercises
