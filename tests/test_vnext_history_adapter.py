from dataclasses import replace
from datetime import datetime, time, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import event, select

from db.bootstrap import bootstrap_database
from db.plan_adherence import save_exercise_match
from db.plan_schedule import (
    assign_scheduled_session,
    load_scheduled_workouts,
    unassign_scheduled_session,
)
from db.read_cache import read_scope
from db.recorded_workouts import load_recorded_exercises
from db.schema import define_base_tables
from db.session_provenance import (
    clear_retained_session_context,
    linked_session_provenance,
    load_retained_session_context,
)
from db.set_classifications import classifications
from db.set_loads import insert_set_load
from db.training_plans import (
    delete_training_plan,
    exercise_lineage,
    exercises,
    plans,
    save_training_plan,
)
from db.vnext_history import load_history_candidates
from metrics.vnext_cycle import source_cycle
from metrics.vnext_history import select_history
from models.progression_vnext.context import (
    ExercisePosition,
    HistoricalPhase,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
    UpcomingContext,
)
from models.progression_vnext.evidence import (
    Attribution,
    EvidenceClass,
    ExecutionSource,
    ExerciseOmission,
    RecordedExecution,
    SetSource,
)
from models.progression_vnext.history import HistoryReason
from models.set_load import SetLoad
from models.training_plan import (
    PlannedExercise,
    ProgressionSettings,
    TrainingDay,
    TrainingPlanDraft,
)
from test_bootstrap import fresh_engine as fresh_engine
from test_vnext_history import AS_OF

START = AS_OF - timedelta(days=AS_OF.weekday() + 14)
PRESS = PlannedExercise(11, 2, 8, 12, target_rir=2, history_key="established-history")
ARM_HOLD = PlannedExercise(12, 2, 30, 60, target_unit="seconds", target_rir=4)
BASE = define_base_tables().tables


def setup(engine):
    bootstrap_database(engine)
    with engine.begin() as connection:
        connection.execute(
            BASE["exercises"].insert(),
            [
                {"exercise_id": 11, "exercise_name": "Press"},
                {"exercise_id": 12, "exercise_name": "Press"},
                {"exercise_id": 13, "exercise_name": "Row"},
            ],
        )


def plan(engine, *targets, settings=None, name="Upper"):
    return save_training_plan(
        engine,
        TrainingPlanDraft(
            name,
            START,
            (TrainingDay(name, START.weekday(), targets),),
            settings,
        ),
    )


def slot(engine, source, on):
    return load_scheduled_workouts(engine, source.plan_id, on, on)[0]


def upcoming(engine, source, *, actual=11, exercise_position=1, on=None):
    on = on or START + timedelta(weeks=3)
    scheduled = slot(engine, source, on)
    with engine.connect() as connection:
        created = connection.scalar(
            select(plans.c.created_at).where(plans.c.plan_id == source.plan_id)
        )
        target = (
            connection.execute(
                select(exercises, exercise_lineage.c.history_key)
                .join(exercise_lineage)
                .where(
                    exercises.c.day_id == scheduled.day_id,
                    exercises.c.position == exercise_position,
                )
            )
            .mappings()
            .one()
        )
    prefix = tuple(e.exercise_id for e in source.draft.days[0].exercises[: exercise_position - 1])
    unit = MeasurementUnit(target["target_unit"])
    return UpcomingContext(
        actual,
        target["exercise_id"],
        ExercisePosition(
            source.plan_id,
            created,
            source.version_id,
            scheduled.day_id,
            scheduled.position,
            target["plan_exercise_id"],
            exercise_position,
            target["history_key"],
            prefix,
        ),
        Prescription(
            target["set_count"],
            target["target_min"],
            target["target_max"],
            unit,
            target["target_rir"] if unit is MeasurementUnit.REPS else None,
        ),
        ScheduledPhase.NORMAL,
        on,
        on,
    )


def record(engine, session, on, *catalog_ids, assigned=None, warmup=False, set_values=None):
    set_values = set_values or {}
    with engine.begin() as connection:
        connection.execute(
            BASE["workout_sessions"]
            .insert()
            .values(
                session_id=session,
                session_date=on,
                start_time=time(10),
                end_time=time(11),
            )
        )
        for index, exercise_id in enumerate(catalog_ids, 1):
            entry = session * 10 + index
            connection.execute(
                BASE["workout_exercises"]
                .insert()
                .values(
                    workout_exercise_id=entry,
                    session_id=session,
                    exercise_id=exercise_id,
                )
            )
            for ordinal in range(1, 4 if warmup else 3):
                sid = entry * 10 + ordinal
                values = {"repetitions": 10, "weight": 60, "rir": 0 if ordinal == 1 else None}
                values.update(set_values.get(exercise_id, {}))
                connection.execute(
                    BASE["workout_sets"]
                    .insert()
                    .values(
                        set_id=sid,
                        workout_exercise_id=entry,
                        set_number=ordinal,
                        **values,
                    )
                )
                connection.execute(
                    classifications.insert().values(
                        set_id=sid,
                        is_warmup=warmup and ordinal == 1,
                    )
                )
                insert_set_load(connection, sid, SetLoad("external", values["weight"]))
    if assigned:
        assign_scheduled_session(engine, slot(engine, assigned, on).day_id, on, session)


def by_session(candidates):
    return {item.source.session_id: item for item in candidates}


def record_arm_day(engine, version, session, on, *, deload=False):
    record(
        engine,
        session,
        on,
        11,
        12,
        assigned=version,
        set_values={
            11: {"weight": 40 if deload else 60, "rir": 4 if deload else 2},
            12: {
                "repetitions": 0,
                "duration_seconds": 31 if deload else 45,
                "weight": 5,
                "rir": None,
            },
        },
    )


@pytest.mark.parametrize("retained", [False, True], ids=["live", "retained"])
def test_adapter_normalizes_timed_historical_reserve_without_changing_provenance(
    fresh_engine, retained
):
    setup(fresh_engine)
    version = plan(fresh_engine, PRESS, ARM_HOLD, name="Arm Day")
    record_arm_day(fresh_engine, version, 1, START)
    if retained:
        unassign_scheduled_session(
            fresh_engine, slot(fresh_engine, version, START).day_id, START, 1
        )

    for position, unit, reserve in (
        (1, MeasurementUnit.REPS, 2),
        (2, MeasurementUnit.SECONDS, None),
    ):
        exercise_id = 10 + position
        context = upcoming(fresh_engine, version, actual=exercise_id, exercise_position=position)
        (execution,) = load_history_candidates(fresh_engine, context)
        assert isinstance(execution, RecordedExecution)
        assert execution.context.prescription == context.prescription
        assert execution.context.prescription.unit is unit
        assert execution.context.prescription.target_rir == reserve
        assert execution.context.position == context.position
        assert execution.context.planned_exercise_id == exercise_id
        assert execution.context.scheduled_date == START
        assert execution.attribution is Attribution.UNAMBIGUOUS
        source = ExecutionSource(1, START, exercise_id, exercise_id, time(10))
        assert execution.source == source
        assert tuple(item.source for item in execution.sets) == tuple(
            SetSource(source, exercise_id * 10 + ordinal, ordinal) for ordinal in (1, 2)
        )

    if retained:
        stored = load_retained_session_context(fresh_engine, 1)
    else:
        with fresh_engine.connect() as connection:
            stored = linked_session_provenance(connection, (1,))[1]
    assert [target["target_rir"] for target in stored["targets"]] == [2, 4]


def test_adapter_keeps_exact_ids_raw_fields_and_confirmed_substitution(fresh_engine):
    setup(fresh_engine)
    source = plan(fresh_engine, PlannedExercise(12, 2, 8, 12, target_rir=2), PRESS)
    record(fresh_engine, 1, START, 12, assigned=source)
    record(fresh_engine, 2, START + timedelta(weeks=1), 13, 11, assigned=source, warmup=True)
    context = upcoming(fresh_engine, source)
    save_exercise_match(fresh_engine, 2, context.position.plan_exercise_id, 21)
    replacement = replace(context, actual_exercise_id=13)
    raw = load_history_candidates(fresh_engine, replacement)
    assert len(raw) == 1 and isinstance(execution := raw[0], RecordedExecution)
    assert execution.source.actual_exercise_id == 13
    assert execution.source.occurrence_id == 21
    assert execution.source.start_time == time(10)
    assert execution.context.planned_exercise_id == 12
    assert execution.attribution is Attribution.CONFIRMED
    assert execution.context.phase is HistoricalPhase.ORDINARY_UNCONFIGURED
    assert execution.context.position.plan_created_at == context.position.plan_created_at
    assert execution.context.position.preceding_exercise_ids == ()
    assert [s.source.set_id for s in execution.sets] == [211, 212, 213]
    assert [s.source.recorded_ordinal for s in execution.sets] == [1, 2, 3]
    assert execution.sets[0].is_warmup and execution.sets[0].rir == 0
    assert execution.sets[1].rir is None and execution.sets[1].load == SetLoad("external", 60)
    # Neither the same name nor a planned replacement transfers recorded work.
    exact_press = load_history_candidates(fresh_engine, replace(context, actual_exercise_id=11))
    assert [r.source.session_id for r in exact_press if isinstance(r, RecordedExecution)] == [2]
    result = select_history(replacement, raw)
    assert not result.confirmation_candidate_dates
    assert result.days[0].observations[0].evidence.sets[0].classification is EvidenceClass.EXCLUDED
    with fresh_engine.connect() as connection:
        legacy = load_recorded_exercises(connection, (2,), exercise_ids=(13,))[0]
    assert not hasattr(legacy.sets[0], "set_id")
    assert legacy.sets[0].set_number == 1


def test_live_detached_and_proven_cross_plan_omissions_are_retained(fresh_engine):
    setup(fresh_engine)
    current = plan(fresh_engine, PRESS)
    related = plan(fresh_engine, PRESS, name="Cloned position")
    unrelated = plan(fresh_engine, replace(PRESS, history_key="different"), name="Other")
    context = upcoming(fresh_engine, current)
    record(fresh_engine, 1, START, 11, assigned=current)
    omission_day = START + timedelta(weeks=1)
    record(fresh_engine, 2, omission_day, 13, assigned=current)
    record(fresh_engine, 3, omission_day, 13, assigned=unrelated)
    record(fresh_engine, 4, omission_day, 13)
    record(fresh_engine, 5, START + timedelta(weeks=2), 13, assigned=related)
    raw = by_session(load_history_candidates(fresh_engine, context))
    assert set(raw) == {1, 2, 5}
    assert isinstance(raw[2], ExerciseOmission) and isinstance(raw[5], ExerciseOmission)
    assert raw[2].source.occurrence_id is None
    unassign_scheduled_session(
        fresh_engine, slot(fresh_engine, current, omission_day).day_id, omission_day, 2
    )
    cross_day = START + timedelta(weeks=2)
    unassign_scheduled_session(
        fresh_engine, slot(fresh_engine, related, cross_day).day_id, cross_day, 5
    )
    retained = by_session(load_history_candidates(fresh_engine, context))
    assert retained == raw
    result = select_history(context, retained.values())
    assert result.ordinary_window == ()
    assert result.days[-1].observations[0].reasons == (HistoryReason.OMISSION,)


def test_repeated_occurrences_keep_stable_sets_and_respect_explicit_assignments(fresh_engine):
    setup(fresh_engine)
    original = plan(fresh_engine, PRESS, replace(PRESS, history_key="other-position"))
    context = upcoming(fresh_engine, original)
    record(fresh_engine, 1, START, 11, 11, assigned=original)
    uncertain = load_history_candidates(fresh_engine, context)
    assert len(uncertain) == 2 and all(r.attribution is Attribution.AMBIGUOUS for r in uncertain)
    assert select_history(context, uncertain).ordinary_window == ()
    save_exercise_match(fresh_engine, 1, context.position.plan_exercise_id, 11)
    assigned = load_history_candidates(fresh_engine, context)
    assert {r.source.occurrence_id for r in assigned} == {11, 12}
    assert assigned[0].attribution is Attribution.CONFIRMED
    assert assigned[1].attribution is Attribution.UNAMBIGUOUS
    assert [s.source.set_id for r in assigned for s in r.sets] == [111, 112, 121, 122]
    result = select_history(context, assigned)
    assert result.days[0].observations[0].evidence.classification is EvidenceClass.COMPARABLE
    assert HistoryReason.OTHER_OCCURRENCE in result.days[0].observations[1].reasons


def test_detached_phase_uses_original_version_and_never_uses_recycled_plan_identity(fresh_engine):
    setup(fresh_engine)
    source = plan(fresh_engine, PRESS)
    record(fresh_engine, 1, START, 11, assigned=source)
    day_id = slot(fresh_engine, source, START).day_id
    unassign_scheduled_session(fresh_engine, day_id, START, 1)
    original = upcoming(fresh_engine, source)
    assert (
        load_history_candidates(fresh_engine, original)[0].context.phase
        is HistoricalPhase.ORDINARY_UNCONFIGURED
    )
    # Simulate numeric ID reuse while keeping the historical snapshot intact.
    with fresh_engine.begin() as connection:
        connection.execute(
            plans.update()
            .where(plans.c.plan_id == source.plan_id)
            .values(
                created_at=datetime(2031, 1, 1),
            )
        )
    recycled = upcoming(fresh_engine, source)
    retained = load_history_candidates(fresh_engine, recycled)[0]
    assert retained.context.position.plan_created_at != recycled.position.plan_created_at
    assert retained.context.phase is HistoricalPhase.UNKNOWN
    assert retained.context.prescription == original.prescription
    assert clear_retained_session_context(fresh_engine, 1)
    cleared = load_history_candidates(fresh_engine, recycled)[0]
    assert cleared.context.prescription is None
    assert cleared.context.phase is HistoricalPhase.UNKNOWN


def test_known_normal_and_detached_deload_keep_source_context(fresh_engine):
    setup(fresh_engine)
    source = plan(fresh_engine, PRESS, settings=ProgressionSettings(START, 6))
    normal = START + timedelta(weeks=4)
    deload = START + timedelta(weeks=5)
    on = START + timedelta(weeks=6)
    record(fresh_engine, 1, normal, 11, assigned=source)
    record(fresh_engine, 2, deload, 11, assigned=source)
    record(fresh_engine, 3, on + timedelta(days=1), 11)
    unassign_scheduled_session(fresh_engine, slot(fresh_engine, source, deload).day_id, deload, 2)
    context = upcoming(fresh_engine, source, on=on)
    raw = by_session(load_history_candidates(fresh_engine, context))
    assert set(raw) == {1, 2}
    assert raw[1].context.phase is HistoricalPhase.NORMAL
    assert raw[2].context.phase is HistoricalPhase.DELOAD
    assert raw[1].context.block == raw[2].context.block == source.draft.progression
    result = select_history(context, raw.values())
    assert result.deload_observations[0].evidence.event.source.session_id == 2
    assert not result.ordinary_window
    assert result.latest_ordinary_execution_date == normal


def test_moved_deload_retains_original_block_until_the_source_version_is_deleted(fresh_engine):
    setup(fresh_engine)
    saved = ProgressionSettings(START, 6)
    original = plan(fresh_engine, PRESS, settings=saved)
    scheduled = START + timedelta(weeks=5)
    performed = START + timedelta(weeks=6)
    record(fresh_engine, 1, performed, 11)
    day_id = slot(fresh_engine, original, scheduled).day_id
    assign_scheduled_session(fresh_engine, day_id, scheduled, 1)
    block_next = ProgressionSettings(performed, 7)
    with patch("db.training_plans.date") as calendar:
        calendar.today.return_value = performed
        current = save_training_plan(
            fresh_engine,
            replace(original.draft, effective_from=performed, progression=block_next),
            plan_id=original.plan_id,
        )
    upcoming_context = replace(upcoming(fresh_engine, current, on=performed), block=block_next)
    (linked,) = load_history_candidates(fresh_engine, upcoming_context)
    assert linked.context.block == saved
    assert linked.context.phase is HistoricalPhase.DELOAD
    assert linked.context.position.version_id == original.version_id
    assert linked.context.scheduled_date == scheduled
    assert linked.source.performed_on == performed
    assert source_cycle(linked, upcoming_context).cycle_start == START
    unassign_scheduled_session(fresh_engine, day_id, scheduled, 1)
    assert load_history_candidates(fresh_engine, upcoming_context) == (linked,)
    assert delete_training_plan(fresh_engine, original.plan_id)
    (detached,) = load_history_candidates(fresh_engine, upcoming_context)
    assert detached.context.phase is HistoricalPhase.DELOAD
    assert detached.context.position == linked.context.position
    assert detached.context.block is None
    assert source_cycle(detached, upcoming_context) is None


def test_ordinary_scheduled_work_performed_in_saved_deload_week_is_deload(fresh_engine):
    setup(fresh_engine)
    settings = ProgressionSettings(START, 6)
    original = plan(fresh_engine, PRESS, settings=settings)
    scheduled = START + timedelta(weeks=4)
    performed = START + timedelta(weeks=5)
    on = START + timedelta(weeks=6)
    record(fresh_engine, 1, performed, 11)
    assign_scheduled_session(
        fresh_engine, slot(fresh_engine, original, scheduled).day_id, scheduled, 1
    )
    context = replace(upcoming(fresh_engine, original, on=on), block=settings)
    (evidence,) = load_history_candidates(fresh_engine, context)
    assert evidence.context.phase is HistoricalPhase.DELOAD
    assert (
        evidence.context.scheduled_date == scheduled and evidence.source.performed_on == performed
    )
    assert source_cycle(evidence, context).deload_start == performed
    assert select_history(context, (evidence,)).return_boundary.performed_deloads.executions == (
        evidence.source,
    )


def test_adapter_reads_only_and_refreshes_in_existing_read_scope(fresh_engine):
    setup(fresh_engine)
    source = plan(fresh_engine, PRESS)
    record(fresh_engine, 1, START, 11)
    context = upcoming(fresh_engine, source)
    statements = []

    def observe(connection, cursor, statement, params, query_context, executemany):
        statements.append(statement.strip())

    with read_scope():
        event.listen(fresh_engine, "before_cursor_execute", observe)
        try:
            first = load_history_candidates(fresh_engine, context)
            assert load_history_candidates(fresh_engine, context) is first
            assert statements and all(
                s.lower().startswith(("select", "pragma")) for s in statements
            )
        finally:
            event.remove(fresh_engine, "before_cursor_execute", observe)
        assert first[0].context.prescription is None
        assign_scheduled_session(fresh_engine, slot(fresh_engine, source, START).day_id, START, 1)
        refreshed = load_history_candidates(fresh_engine, context)
        assert refreshed[0].context.prescription == context.prescription


def test_stale_retained_match_is_an_ambiguous_interruption(fresh_engine):
    setup(fresh_engine)
    source = plan(fresh_engine, PRESS)
    context = upcoming(fresh_engine, source)
    record(fresh_engine, 1, START, 11, assigned=source)
    recent = START + timedelta(weeks=1)
    record(fresh_engine, 2, recent, 13, assigned=source)
    save_exercise_match(fresh_engine, 2, context.position.plan_exercise_id, 21)
    unassign_scheduled_session(fresh_engine, slot(fresh_engine, source, recent).day_id, recent, 2)
    with fresh_engine.begin() as connection:
        connection.execute(
            BASE["workout_exercises"]
            .delete()
            .where(BASE["workout_exercises"].c.workout_exercise_id == 21)
        )
    events = load_history_candidates(fresh_engine, context)
    result = select_history(context, events)
    assert len(result.days) == 2 and result.ordinary_window == ()
    interruption = result.days[-1].observations[0]
    assert interruption.reasons == (HistoryReason.AMBIGUOUS_OCCURRENCE,)
    assert interruption.evidence.event.source.session_id == 2
    assert interruption.evidence.sets == ()
