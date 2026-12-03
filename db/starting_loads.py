"""Saved manual settings are defaults, never progression evidence."""

import hashlib
import json
from datetime import UTC
from math import isfinite

from sqlalchemy import MetaData, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from db.migrations.v008_starting_loads import define_table
from db.read_cache import has_table, read_cached
from db.training_plans import days, exercise_lineage, exercises, versions
from metrics.plan_performance import comparison_context
from metrics.utils.recommendation_text import needs_starting_loads
from models.progression import SetGoal
from models.progression_vnext.context import EquipmentCapabilities

starting_loads = define_table(MetaData())


def starting_load_storage_ready(engine):
    with engine.connect() as connection:
        return has_table(connection, starting_loads.name)


def _key_inputs(upcoming, item, block):
    position, target = next(
        (position, target)
        for position, target in enumerate(upcoming.targets, 1)
        if target.plan_exercise_id == item.plan_exercise_id
    )
    # Dates of previews do not matter. New prescriptions, blocks, alternatives
    # and source executions require their own manual choice.
    context = (
        comparison_context(upcoming.slot, position, target.exercise, item.actual_exercise_id),
        target.exercise.weight_increment,
        block.cycle_start,
        item.reason_code,
        item.evidence_session_ids,
        item.evidence_dates,
    )
    return target, context


def _digest(context):
    return hashlib.sha256(json.dumps(context, default=str).encode("utf-8")).hexdigest()


def starting_load_key(upcoming, item, block):
    _, context = _key_inputs(upcoming, item, block)
    if item.decision is None:
        return _digest(context)
    active = item.decision.context
    equipment = active.equipment
    return _digest(
        context
        + (
            "vnext-complete-start",
            active.position.plan_id,
            active.position.plan_created_at,
            active.position.preceding_exercise_ids,
            equipment.weight_increment_kg,
            equipment.assistance_increment_kg,
            sorted(equipment.available_weights_kg)
            if equipment.available_weights_kg is not None
            else None,
            sorted(equipment.available_assistance_kg)
            if equipment.available_assistance_kg is not None
            else None,
            equipment.programming_intent,
        )
    )


def _compatible_legacy_keys(upcoming, item, block):
    if item.decision is None or item.reason_code != "no_history" or item.evidence_session_ids:
        return ()
    target, context = _key_inputs(upcoming, item, block)
    active = item.decision.context
    if (
        item.actual_exercise_id != item.planned_exercise_id
        or not target.exercise.history_key
        or active.position.plan_created_at is None
        or active.position.preceding_exercise_ids != ()
        or active.equipment != EquipmentCapabilities(target.exercise.weight_increment)
    ):
        return ()
    # Older keys never recorded preceding exercise identities. An empty leading
    # position with the same lineage, prescription and equipment can be verified.
    return tuple(
        _digest((*context[:-3], code, (), ())) for code in ("no_history", "no_normal_baseline")
    )


def _legacy_source_matches(connection, position, updated_at):
    def utc(value):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    if utc(updated_at) < utc(position.plan_created_at):
        return False
    owners = connection.scalars(
        select(versions.c.plan_id)
        .select_from(exercise_lineage.join(exercises).join(days).join(versions))
        .where(exercise_lineage.c.history_key == position.history_key)
        .distinct()
    ).all()
    return owners == [position.plan_id]


@read_cached
def load_starting_loads(engine, upcoming, item, block):
    if not needs_starting_loads(item, block):
        return ()
    key = starting_load_key(upcoming, item, block)
    legacy = _compatible_legacy_keys(upcoming, item, block)
    with engine.connect() as connection:
        stored = {
            entry.context_key: entry
            for entry in connection.execute(
                select(starting_loads).where(starting_loads.c.context_key.in_((key, *legacy)))
            )
        }
        saved = stored.get(key)
        if saved is None and legacy:
            candidate = next((stored[key] for key in legacy if key in stored), None)
            if candidate is not None and _legacy_source_matches(
                connection, item.decision.context.position, candidate.updated_at
            ):
                saved = candidate
    if saved is None:
        return ()
    planned = next(
        t.exercise for t in upcoming.targets if t.plan_exercise_id == item.plan_exercise_id
    )
    goals = tuple(
        SetGoal(
            load["weight"],
            planned.target_min,
            planned.target_max,
            planned.target_unit,
            load_type=load["load_type"],
            assistance_kg=load["assistance_kg"],
        )
        for load in json.loads(saved.loads_json)
    )
    return (
        goals
        if len(goals) == planned.set_count and all(_valid_goal(g, item) for g in goals)
        else ()
    )


def _valid_goal(goal, item):
    def valid_load(value):
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and isfinite(value)
            and value >= 0
        )

    if (
        not valid_load(goal.weight)
        or goal.load_type not in ("external", "bodyweight", "assisted_bodyweight")
        or (goal.assistance_kg is not None and not valid_load(goal.assistance_kg))
        or (goal.load_type == "assisted_bodyweight" and goal.assistance_kg is None)
        or (goal.load_type != "assisted_bodyweight" and goal.assistance_kg not in (0, None))
    ):
        return False
    if item.decision is None:
        return True
    equipment = item.decision.context.equipment
    return (
        equipment.available_weights_kg is None or goal.weight in equipment.available_weights_kg
    ) and (
        goal.load_type != "assisted_bodyweight"
        or equipment.available_assistance_kg is None
        or goal.assistance_kg in equipment.available_assistance_kg
    )


def save_starting_loads(engine, upcoming, item, block, goals):
    if not needs_starting_loads(item, block):
        raise ValueError("Starting loads require an ordinary manual-start recommendation")
    planned = next(
        t.exercise for t in upcoming.targets if t.plan_exercise_id == item.plan_exercise_id
    )

    if len(goals) != planned.set_count or any(not _valid_goal(g, item) for g in goals):
        raise ValueError("Enter a valid load for every working set, including required assistance")
    key = starting_load_key(upcoming, item, block)
    payload = json.dumps(
        [dict(weight=g.weight, load_type=g.load_type, assistance_kg=g.assistance_kg) for g in goals]
    )
    # Both supported databases provide atomic upserts, including simultaneous tabs.
    with engine.begin() as connection:
        insert = sqlite_insert if connection.dialect.name == "sqlite" else pg_insert
        statement = insert(starting_loads).values(context_key=key, loads_json=payload)
        connection.execute(
            statement.on_conflict_do_update(
                index_elements=[starting_loads.c.context_key],
                set_={"loads_json": payload, "updated_at": func.current_timestamp()},
            )
        )
