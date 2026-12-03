"""Load complete linked sessions across date filters and persist confirmations."""

from dataclasses import replace
from datetime import date

from sqlalchemy import Column, Integer, MetaData, Table, func, literal, select
from sqlalchemy.exc import IntegrityError

from db.migrations.v003_exercise_matches import define_table
from db.plan_schedule import links, load_scheduled_workouts, sessions
from db.read_cache import has_table, read_cached, shared_read_connection
from db.recorded_workouts import actual_exercises as actual_exercises
from db.recorded_workouts import actual_sets as actual_sets
from db.recorded_workouts import catalog_exercises, load_recorded_exercises
from db.training_plans import days, exercise_lineage, versions
from db.training_plans import exercises as targets
from metrics.load_metrics import suggested_load_type
from metrics.plan_adherence import compatible_set
from models.plan_adherence import (
    ExerciseMatch,
    PlanAdherenceInput,
    PlannedTarget,
    PlannedWorkout,
)
from models.training_plan import PlannedExercise

metadata = MetaData()
Table("training_plan_session_links", metadata, Column("session_id", Integer, primary_key=True))
Table("training_plan_exercises", metadata, Column("plan_exercise_id", Integer, primary_key=True))
matches = define_table(metadata)


def adherence_storage_ready(engine):
    with engine.connect() as connection:
        return has_table(connection, matches.name)


@read_cached
def _plan_targets(engine, plan_id):
    with engine.connect() as connection:
        has_lineage = has_table(connection, exercise_lineage.name)
        history_key = (
            exercise_lineage.c.history_key if has_lineage else literal(None).label("history_key")
        )
        source = targets.join(days).join(versions)
        if has_lineage:
            source = source.outerjoin(exercise_lineage)
        rows = (
            connection.execute(
                select(targets, history_key)
                .select_from(source)
                .where(versions.c.plan_id == plan_id)
                .order_by(targets.c.position)
            )
            .mappings()
            .all()
        )
        by_day = {}
        for row in rows:
            by_day.setdefault(row["day_id"], []).append(
                PlannedTarget(
                    row["plan_exercise_id"],
                    PlannedExercise(
                        row["exercise_id"],
                        row["set_count"],
                        row["target_min"],
                        row["target_max"],
                        row["target_unit"],
                        row["target_rir"],
                        row["weight_increment"],
                        history_key=row["history_key"],
                    ),
                )
            )
    return by_day


@read_cached
def _confirmed(connection, session_ids):
    return (
        tuple(
            ExerciseMatch(row.session_id, row.plan_exercise_id, row.workout_exercise_id)
            for row in connection.execute(
                select(matches).where(matches.c.session_id.in_(session_ids))
            )
        )
        if session_ids
        else ()
    )


@read_cached
def _manual_load_ids(connection):
    result = set(
        row.exercise_id
        for row in connection.execute(
            select(catalog_exercises.c.exercise_id, catalog_exercises.c.exercise_name)
        )
        if suggested_load_type(row.exercise_name) in ("bodyweight", "assisted_bodyweight")
    )
    from db.load_profiles import profiles

    if has_table(connection, profiles.name):
        for eid, kind in connection.execute(select(profiles.c.exercise_id, profiles.c.load_type)):
            if kind == "external":
                result.discard(eid)
            else:
                result.add(eid)
    return frozenset(result)


@read_cached
def load_plan_adherence(engine, plan_id, start, end) -> PlanAdherenceInput:
    with shared_read_connection(engine) as source:
        return _load_plan_adherence(source, plan_id, start, end)


def _load_plan_adherence(engine, plan_id, start, end, *, for_selection=False):
    slots = load_scheduled_workouts(engine, plan_id, start, end)
    session_ids = {slot.session_id for slot in slots if slot.session_id is not None}
    by_day = _plan_targets(engine, plan_id) if slots else {}
    with engine.connect() as connection:
        recorded = load_recorded_exercises(
            connection, session_ids, skip_malformed_sets=for_selection
        )
        confirmed = _confirmed(connection, session_ids)
        manual_ids = _manual_load_ids(connection)
    return PlanAdherenceInput(
        tuple(PlannedWorkout(slot, tuple(by_day.get(slot.day_id, ()))) for slot in slots),
        recorded,
        confirmed,
        manual_load_exercise_ids=manual_ids,
    )


@read_cached
def _performance_bounds(engine, plan_id):
    last_linked = (
        select(func.max(links.c.scheduled_date))
        .join(days, links.c.day_id == days.c.day_id)
        .join(versions, days.c.version_id == versions.c.version_id)
        .where(versions.c.plan_id == plan_id)
        .scalar_subquery()
    )
    with engine.connect() as connection:
        return tuple(
            connection.execute(
                select(func.min(versions.c.effective_from), last_linked).where(
                    versions.c.plan_id == plan_id,
                )
            ).one()
        )


@read_cached
def _session_order(connection, ids):
    return (
        tuple(
            connection.execute(
                select(sessions.c.session_id)
                .where(sessions.c.session_id.in_(ids))
                .order_by(
                    sessions.c.session_date,
                    sessions.c.start_time.asc().nullsfirst(),
                    sessions.c.session_id,
                )
            ).scalars()
        )
        if ids
        else ()
    )


@read_cached
def load_plan_performance(
    engine, plan_id, start, end, *, for_selection=False
) -> PlanAdherenceInput:
    """Include earlier linked workouts, independently of the visible month.

    Include linked future slots too: a workout may have been recorded early.
    Comparisons are ordered by actual session date/time, never planned date.
    """
    with shared_read_connection(engine) as source:
        return _load_plan_performance(source, plan_id, start, end, for_selection=for_selection)


def _load_plan_performance(engine, plan_id, start, end, *, for_selection):
    first, last_linked = _performance_bounds(engine, plan_id)
    bounds = min(start, first or start), max(end, date.today(), last_linked or end)
    if for_selection:
        # This snapshot supplies scheduling and approved alternatives. The vNext
        # history adapter reads every raw set separately, including malformed ones.
        data = _load_plan_adherence(engine, plan_id, *bounds, for_selection=True)
    else:
        data = load_plan_adherence(engine, plan_id, *bounds)
    ids = {item.slot.session_id for item in data.workouts if item.slot.session_id is not None}
    with engine.connect() as connection:
        order = _session_order(connection, ids)
    return replace(data, session_order=order)


def save_exercise_match(engine, session_id, plan_exercise_id, workout_exercise_id):
    try:
        with engine.begin() as connection:
            assignment = (
                connection.execute(
                    select(links).where(links.c.session_id == session_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if assignment is None:
                raise ValueError("Link the recorded session to a planned workout first")
            planned = (
                connection.execute(
                    select(targets).where(
                        targets.c.plan_exercise_id == plan_exercise_id,
                        targets.c.day_id == assignment["day_id"],
                    )
                )
                .mappings()
                .one_or_none()
            )
            actual = next(
                (
                    item
                    for item in load_recorded_exercises(connection, [session_id])
                    if item.workout_exercise_id == workout_exercise_id
                ),
                None,
            )
            if planned is None or actual is None:
                raise ValueError(
                    "Choose a planned position and an exercise from its linked session"
                )
            if not any(compatible_set(item, planned["target_unit"]) for item in actual.sets):
                raise ValueError("The replacement has no recorded sets with the planned unit")
            connection.execute(
                matches.delete().where(
                    matches.c.session_id == session_id,
                    matches.c.plan_exercise_id == plan_exercise_id,
                )
            )
            connection.execute(
                matches.insert().values(
                    session_id=session_id,
                    plan_exercise_id=plan_exercise_id,
                    workout_exercise_id=workout_exercise_id,
                )
            )
    except IntegrityError as exc:
        raise ValueError("This recorded exercise already covers another planned position") from exc


def remove_exercise_match(engine, session_id, plan_exercise_id):
    with engine.begin() as connection:
        connection.execute(
            matches.delete().where(
                matches.c.session_id == session_id, matches.c.plan_exercise_id == plan_exercise_id
            )
        )
