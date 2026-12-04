"""Read-only recorded evidence for the isolated vNext history selector."""

from collections import defaultdict
from datetime import date

from sqlalchemy import select, union
from sqlalchemy.engine import Engine

from db.plan_schedule import links, sessions
from db.read_cache import has_table, read_cached
from db.recorded_workouts import actual_exercises, load_recorded_set_rows
from db.session_provenance import (
    detached_session_provenance,
    linked_session_provenance,
    provenance,
    recorded_date,
)
from db.training_plans import days, exercises, plans, progression_settings, versions
from metrics.vnext_cycle import same_planned_position
from models.progression_vnext.context import (
    ExercisePosition,
    HistoricalContext,
    HistoricalPhase,
    MeasurementUnit,
    Prescription,
    UpcomingContext,
)
from models.progression_vnext.evidence import (
    Attribution,
    ExecutionSource,
    ExerciseOmission,
    RecordedExecution,
    RecordedLoad,
    RecordedSet,
    SetSource,
)
from models.progression_vnext.policy import VNextPolicy
from models.set_load import SetLoad
from models.training_plan import ProgressionSettings


def _session_rows(connection, upcoming, policy):
    oldest = date.fromordinal(max(1, upcoming.as_of.toordinal() - policy.history.max_age_days))
    exact = select(actual_exercises.c.session_id).where(
        actual_exercises.c.exercise_id == upcoming.actual_exercise_id
    )
    assigned = (
        select(links.c.session_id)
        .join(exercises, exercises.c.day_id == links.c.day_id)
        .join(sessions, sessions.c.session_id == links.c.session_id)
        .where(
            exercises.c.exercise_id == upcoming.planned_exercise_id,
            sessions.c.session_date >= oldest,
        )
    )
    sources = [exact, assigned]
    if has_table(connection, provenance.name):
        # Detached snapshots can carry cross-plan lineage. Candidate discovery
        # is date-bounded; the selector never infers relevance from JSON names.
        sources.append(
            select(provenance.c.session_id)
            .join(sessions, sessions.c.session_id == provenance.c.session_id)
            .where(
                sessions.c.session_date >= oldest,
                ~select(links.c.session_id)
                .where(links.c.session_id == provenance.c.session_id)
                .exists(),
            )
        )
    query = select(sessions.c.session_id, sessions.c.session_date, sessions.c.start_time).where(
        sessions.c.session_id.in_(union(*sources))
    )
    # The exclusive next date also handles legacy actual dates with time components.
    if upcoming.as_of < date.max:
        query = query.where(
            sessions.c.session_date < date.fromordinal(upcoming.as_of.toordinal() + 1)
        )
    return (
        connection.execute(
            query.order_by(
                sessions.c.session_date,
                sessions.c.start_time.asc().nullslast(),
                sessions.c.session_id,
            )
        )
        .mappings()
        .all()
    )


def _source_identity(source):
    return source["plan_id"], source["plan_created_at"], source["version_id"], source["day_id"]


def _source_blocks(connection, sources):
    source_versions = {s["version_id"] for s in sources.values()}
    if not source_versions:
        return {}
    query = (
        select(
            plans.c.plan_id,
            plans.c.created_at,
            versions.c.version_id,
            days.c.day_id,
            progression_settings.c.block_start,
            progression_settings.c.block_weeks,
        )
        .select_from(versions.join(plans).join(days).outerjoin(progression_settings))
        .where(versions.c.version_id.in_(source_versions))
    )
    # A missing original version (or recycled plan identity) proves nothing.
    blocks = {}
    for plan_id, created, version_id, day_id, start, weeks in connection.execute(query):
        blocks[plan_id, created, version_id, day_id] = (
            ProgressionSettings(recorded_date(start), weeks) if start is not None else None
        )
    return blocks


def _historical_context(source, target, phase, preceding, block):
    unit = MeasurementUnit(target["target_unit"])
    return HistoricalContext(
        phase=phase,
        planned_exercise_id=target["exercise_id"],
        position=ExercisePosition(
            plan_id=source["plan_id"],
            plan_created_at=source["plan_created_at"],
            version_id=source["version_id"],
            day_id=source["day_id"],
            workout_position=source["workout_position"],
            plan_exercise_id=target["plan_exercise_id"],
            exercise_position=target["position"],
            history_key=target["history_key"],
            preceding_exercise_ids=preceding,
        ),
        prescription=Prescription(
            target["set_count"],
            target["target_min"],
            target["target_max"],
            unit,
            target["target_rir"] if unit is MeasurementUnit.REPS else None,
        ),
        scheduled_date=recorded_date(source["scheduled_date"]),
        block=block,
    )


def _resolve_targets(targets, occurrences):
    """Reserve explicit assignments, then attribute only unique remaining pairs."""
    reserved = {target["workout_exercise_id"] for target in targets}
    open_targets = defaultdict(list)
    remaining = defaultdict(list)
    for target in targets:
        if target["workout_exercise_id"] is None:
            open_targets[target["exercise_id"]].append(target)
    for occurrence, exercise in occurrences.items():
        if occurrence not in reserved:
            remaining[exercise].append(occurrence)
    for target in targets:
        explicit = target["workout_exercise_id"]
        exercise = target["exercise_id"]
        if explicit in occurrences:
            match, attribution = explicit, Attribution.CONFIRMED
        elif explicit is not None:
            match, attribution = None, Attribution.AMBIGUOUS
        elif len(open_targets[exercise]) == 1 and len(remaining[exercise]) == 1:
            match, attribution = remaining[exercise][0], Attribution.UNAMBIGUOUS
        elif remaining[exercise]:
            match, attribution = None, Attribution.AMBIGUOUS
        else:
            match, attribution = None, Attribution.UNKNOWN
        yield target, match, attribution


def _contexts_and_omissions(source, session_source, occurrences, upcoming, blocks):
    assignments = {}
    ambiguous_ids = set()
    omissions = []
    phase = HistoricalPhase.UNKNOWN
    if source is not None:
        identity = _source_identity(source)
        block = blocks.get(identity)
        phase = (
            HistoricalPhase.ORDINARY_UNCONFIGURED
            if source["phase"] == "unknown" and identity in blocks and block is None
            else HistoricalPhase(source["phase"])
        )
        targets = sorted(source["targets"], key=lambda target: target["position"])
        preceding = []
        for target, match, attribution in _resolve_targets(targets, occurrences):
            preceding_ids = tuple(preceding) if len(preceding) == target["position"] - 1 else None
            context = _historical_context(source, target, phase, preceding_ids, block)
            if match is not None:
                assignments[match] = context, attribution
            elif attribution is Attribution.AMBIGUOUS:
                ambiguous_ids.add(target["exercise_id"])
                if (
                    upcoming.actual_exercise_id not in occurrences.values()
                    and same_planned_position(context, upcoming)
                ):
                    omissions.append(ExerciseOmission(session_source, context, attribution))
            elif same_planned_position(context, upcoming):
                omissions.append(ExerciseOmission(session_source, context))
            preceding.append(
                occurrences[match]
                if match is not None and attribution is Attribution.CONFIRMED
                else target["exercise_id"]
            )
    return HistoricalContext(phase=phase), assignments, ambiguous_ids, omissions


def _recorded_set(source, row):
    load = RecordedLoad(
        row["load_type"] if row["load_type"] is not None else "legacy",
        row["weight"],
        row["body_mass_kg"],
        row["assistance_kg"],
    )
    if row["load_type"] is not None:
        try:
            load = SetLoad(
                row["load_type"], row["weight"], row["body_mass_kg"], row["assistance_kg"]
            )
        except (ValueError, OverflowError):
            pass
    return RecordedSet(
        SetSource(source, row["set_id"], row["set_number"]),
        row["repetitions"],
        row["duration_seconds"],
        row["rir"],
        row["is_warmup"],
        load,
    )


@read_cached
def load_history_candidates(
    engine: Engine, upcoming: UpcomingContext, *, policy: VNextPolicy = VNextPolicy()
) -> tuple[RecordedExecution | ExerciseOmission, ...]:
    """Read genuine exact-ID occurrences and relevant assigned omissions.

    All historical context comes from live assignments or retained provenance.
    The deployed history loader and WorkoutSet mapper are unchanged.
    """
    with engine.connect() as connection:
        records = _session_rows(connection, upcoming, policy)
        if not records:
            return ()
        session_ids = tuple(row["session_id"] for row in records)
        linked = linked_session_provenance(connection, session_ids)
        sources = detached_session_provenance(connection, tuple(set(session_ids) - linked.keys()))
        sources.update(linked)
        blocks = _source_blocks(connection, sources)
        occurrences = defaultdict(dict)
        for row in connection.execute(
            select(actual_exercises)
            .where(actual_exercises.c.session_id.in_(session_ids))
            .order_by(actual_exercises.c.session_id, actual_exercises.c.workout_exercise_id)
        ).mappings():
            occurrences[row["session_id"]][row["workout_exercise_id"]] = row["exercise_id"]
        sets = defaultdict(list)
        for row in load_recorded_set_rows(
            connection, session_ids, exercise_ids=(upcoming.actual_exercise_id,)
        ):
            sets[row["workout_exercise_id"]].append(row)

    output = []
    for row in records:
        session_id = row["session_id"]
        performed_on = recorded_date(row["session_date"])
        start = row["start_time"]
        known = occurrences[session_id]
        context, matches, ambiguous, omissions = _contexts_and_omissions(
            sources.get(session_id),
            ExecutionSource(session_id, performed_on, start_time=start),
            known,
            upcoming,
            blocks,
        )
        output.extend(omissions)
        for occurrence, exercise in known.items():
            if exercise != upcoming.actual_exercise_id:
                continue
            source = ExecutionSource(session_id, performed_on, exercise, occurrence, start)
            fallback = Attribution.AMBIGUOUS if exercise in ambiguous else Attribution.UNKNOWN
            historical, attribution = matches.get(occurrence, (context, fallback))
            output.append(
                RecordedExecution(
                    source,
                    tuple(_recorded_set(source, item) for item in sets[occurrence]),
                    historical,
                    attribution,
                )
            )
    return tuple(output)
