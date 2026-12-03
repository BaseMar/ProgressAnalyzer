"""Explicit v3 route for synthetic regression and semantic comparisons."""

from db.exercise_history_load_settings import load_legacy_body_mass_exercise_ids
from db.exercise_starting_history import load_exercise_starting_history
from db.read_cache import read_scope
from metrics.history_starting_loads import with_history_starting_loads
from metrics.progression import recommend_workout
from models.progression import DeloadPolicy, ProgressionPolicy
from services.recommendations import prepare_plan_context, refresh_prepared_workout


@read_scope()
def load_legacy_workout_recommendations(
    engine,
    plan_id,
    day_id,
    scheduled_date,
    *,
    as_of,
    policy=ProgressionPolicy(),
    deload_policy=DeloadPolicy(),
    substitutions=None,
    replacement_weight_steps=None,
):
    prepared = prepare_plan_context(engine, plan_id, scheduled_date, scheduled_date, as_of=as_of)
    return legacy_recommend_prepared(
        engine,
        prepared.prepare_workout(day_id, scheduled_date),
        policy=policy,
        deload_policy=deload_policy,
        substitutions=substitutions,
        replacement_weight_steps=replacement_weight_steps,
    )


@read_scope()
def legacy_recommend_prepared(
    engine,
    prepared,
    *,
    policy=ProgressionPolicy(),
    deload_policy=DeloadPolicy(),
    substitutions=None,
    replacement_weight_steps=None,
):
    prepared = refresh_prepared_workout(engine, prepared)
    data, upcoming, as_of = prepared.history, prepared.upcoming, prepared.as_of
    settings = prepared.settings_by_version
    exercise_ids = {
        (substitutions or {}).get(target.plan_exercise_id, target.exercise.exercise_id)
        for target in upcoming.targets
    }
    history = load_exercise_starting_history(
        engine, exercise_ids, as_of=as_of, plan_id=prepared.plan_id
    )
    result = recommend_workout(
        data,
        upcoming,
        as_of=as_of,
        settings=settings[upcoming.slot.version_id],
        settings_by_version=settings,
        policy=policy,
        deload_policy=deload_policy,
        substitutions=substitutions,
        replacement_weight_steps=replacement_weight_steps,
        exercise_history=history,
    )
    if result.block.phase not in ("normal", "unconfigured"):
        return result
    return with_history_starting_loads(
        result,
        upcoming,
        history,
        as_of=as_of,
        manual_load_exercise_ids=data.manual_load_exercise_ids,
        legacy_body_mass_exercise_ids=load_legacy_body_mass_exercise_ids(engine),
        max_history_gap_days=policy.max_history_gap_days,
    )
