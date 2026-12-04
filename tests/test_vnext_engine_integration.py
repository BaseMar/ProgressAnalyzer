from dataclasses import replace
from datetime import date, time, timedelta
from fractions import Fraction
from unittest.mock import patch

import pytest
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from data_manager import DataManager
from db.plan_adherence import load_plan_performance, save_exercise_match
from db.plan_schedule import assign_scheduled_session, unassign_scheduled_session
from db.read_cache import read_scope
from db.set_classifications import classifications
from db.set_loads import insert_set_load
from db.starting_loads import load_starting_loads, save_starting_loads, starting_loads
from db.training_plans import load_plan_creation_time, save_training_plan
from db.vnext_history import load_history_candidates
from metrics.training_insights import compute_training_insights
from metrics.utils.recommendation_text import needs_starting_loads
from metrics.vnext_decision import resolve_exercise
from metrics.vnext_history import select_history
from metrics.vnext_history_assessment import analyze_set_history
from metrics.vnext_manual_preview import ManualTargetSelection, apply_manual_preview
from metrics.vnext_ordinary_proposals import propose_ordinary_progression
from metrics.vnext_performance import assess_history
from metrics.workout_template import workout_template, workout_template_limitation
from models.progression import (
    LEGACY_RULES_VERSION,
    RULES_VERSION,
    DeloadPolicy,
    ProgressionPolicy,
    SetGoal,
)
from models.progression_vnext.assessment import Regression
from models.progression_vnext.context import LoadProgrammingIntent, MeasurementUnit
from models.progression_vnext.evidence import EvidenceRefs, ExecutionSource, SetSource
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.policy import VNextPolicy
from models.progression_vnext.recommendation import (
    Action,
    Confidence,
    Notice,
    ReductionDimension,
    ReserveBand,
    TargetStatus,
)
from models.set_load import SetLoad
from models.training_insights import WorkoutPreview
from models.training_plan import (
    PlannedExercise,
    ProgressionSettings,
    TrainingDay,
    TrainingPlanDraft,
)
from scripts.baseline_fixture import create_fixture
from scripts.benchmark_project import database_fingerprint
from scripts.compare_recommendations import (
    benchmark,
    compare_recommendations,
    compare_synthetic_fixture,
)
from scripts.legacy_recommendations import load_legacy_workout_recommendations
from services.recommendations import (
    load_normal_workout_recommendations,
    load_workout_recommendations,
    prepare_plan_context,
    recommend_prepared_workout,
)
from test_vnext_history_adapter import ARM_HOLD, BASE, START, plan, record_arm_day, setup, slot
from test_vnext_history_adapter import PRESS as SOURCE_PRESS
from test_vnext_history_adapter import fresh_engine as fresh_engine
from ui.next_workout_view import recommendation_notices

PRESS = replace(SOURCE_PRESS, weight_increment=2.5)


@pytest.fixture
def engine(fresh_engine):
    setup(fresh_engine)
    return fresh_engine


def on(week):
    return START + timedelta(weeks=week)


def store_execution(
    engine, version, session, date, rows, *, actual=11, scheduled=None, start=time(9)
):
    exercise_id = session * 10 + 1
    with engine.begin() as conn:
        conn.execute(
            BASE["workout_sessions"]
            .insert()
            .values(session_id=session, session_date=date, start_time=start)
        )
        conn.execute(
            BASE["workout_exercises"]
            .insert()
            .values(
                workout_exercise_id=exercise_id,
                session_id=session,
                exercise_id=actual,
            )
        )
        for ordinal, (quantity, load, rir) in enumerate(rows, 1):
            set_id = session * 100 + ordinal
            timed = rir == "timed"
            conn.execute(
                BASE["workout_sets"]
                .insert()
                .values(
                    set_id=set_id,
                    workout_exercise_id=exercise_id,
                    set_number=ordinal,
                    repetitions=0 if timed else quantity,
                    duration_seconds=quantity if timed else None,
                    weight=load.external_weight_kg if load is not None else 0,
                    rir=None if timed else rir,
                )
            )
            conn.execute(classifications.insert().values(set_id=set_id, is_warmup=False))
            if load is not None:
                insert_set_load(conn, set_id, load)
    if version is not None:
        assignment = scheduled or date
        assign_scheduled_session(
            engine, slot(engine, version, assignment).day_id, assignment, session
        )
    return exercise_id


def rows(first=10, second=None, *, load=SetLoad("external", 60), rir=2):
    return ((first, load, rir), (first if second is None else second, load, rir))


def prepared(engine, version, date, *, as_of=None):
    context = prepare_plan_context(engine, version.plan_id, date, date, as_of=as_of or date)
    return context.prepare_workout(slot(engine, version, date).day_id, date)


def direct(engine, version, date, *, as_of=None, **options):
    return load_workout_recommendations(
        engine,
        version.plan_id,
        slot(engine, version, date).day_id,
        date,
        as_of=as_of or date,
        **options,
    )


def compare_single_exercise(engine, version, date):
    (legacy,) = load_legacy_workout_recommendations(
        engine, version.plan_id, slot(engine, version, date).day_id, date, as_of=date
    ).exercises
    (active,) = direct(engine, version, date).exercises
    assert (legacy.rules_version, active.rules_version) == (LEGACY_RULES_VERSION, RULES_VERSION)
    return legacy, active


def revise(engine, version, date, *exercises):
    with patch("db.training_plans.date") as clock:
        clock.today.return_value = date
        return save_training_plan(
            engine,
            replace(
                version.draft,
                effective_from=date,
                days=(replace(version.draft.days[0], exercises=exercises),),
            ),
            plan_id=version.plan_id,
        )


@pytest.mark.parametrize("confirmations", [1, 2])
def test_authoritative_service_context_versions_and_distinct_confirmation_dates(
    engine, confirmations
):
    original = plan(engine, PRESS)
    for session in range(1, confirmations + 1):
        store_execution(engine, original, session, on(session - 1), rows(12))
    changed = revise(engine, original, on(2), PRESS)
    selected = prepared(engine, changed, on(2))
    active = direct(engine, changed, on(2))
    assert active == recommend_prepared_workout(engine, selected)
    assert active.exercises == load_normal_workout_recommendations(
        engine,
        changed.plan_id,
        selected.upcoming.slot.day_id,
        on(2),
        as_of=on(2),
    )
    (item,) = active.exercises
    assert active.rules_version == item.rules_version == RULES_VERSION
    assert item.decision.context.position.version_id == changed.version_id
    identity = load_plan_creation_time(engine, changed.plan_id)
    assert identity == selected.plan_created_at == item.decision.context.position.plan_created_at
    assert identity != changed.created_at
    assert item.decision.context.position.preceding_exercise_ids == ()
    assert item.action == ("increase_weight" if confirmations == 2 else "maintain")
    assert [goal.weight for goal in item.goals] == [62.5 if confirmations == 2 else 60] * 2
    if confirmations == 2:
        assert [ref.set_id for ref in item.decision.primary.details.complete_load.sets] == [
            101,
            102,
            201,
            202,
        ]


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("reserve", "increase_reps"),
        ("weighted", "increase_weight"),
        ("assisted", "maintain"),
        ("time", "increase_time"),
        ("persistent", "reduce_weight"),
        ("severe", "manual_review"),
        ("local_plateau", "increase_reps"),
        ("exercise_plateau", "maintain"),
    ],
)
def test_supported_vnext_actions_and_evidence_through_database_service(engine, scenario, expected):
    timing = scenario == "time"
    exercise = (
        replace(PRESS, target_min=30, target_max=60, target_unit="seconds", target_rir=None)
        if timing
        else PRESS
    )
    version = plan(engine, exercise)
    load = {
        "weighted": SetLoad("bodyweight", 5, 80),
        "assisted": SetLoad("assisted_bodyweight", 0, 80, 20),
    }.get(scenario, SetLoad("external", 60))
    samples = {
        "reserve": [(10, 11, 3)],
        "weighted": [(12, 12, 2)] * 2,
        "assisted": [(12, 12, 2)] * 2,
        "time": [(40, 60, "timed")] * 3,
        "persistent": [(10, 10, 2), (10, 10, 2), (7, 10, 2), (7, 10, 2)],
        "severe": [(14, 10, 2), (14, 10, 2), (8, 10, 2)],
        "local_plateau": [(10, quantity, 3) for quantity in (8, 9, 10, 10, 11)],
        "exercise_plateau": [(10, 10, 2)] * 5,
    }[scenario]
    for session, (first, second, rir) in enumerate(samples, 1):
        store_execution(
            engine, version, session, on(session - 1), rows(first, second, load=load, rir=rir)
        )
    (item,) = direct(engine, version, on(len(samples))).exercises
    assert item.action == expected
    assert len(item.required_goals) == 2
    assert item.decision.primary.evidence.executions
    if scenario == "assisted":
        assert all(goal.assistance_kg == 20 for goal in item.goals)
        assert any(note.code == "assistance_step_missing" for note in item.decision.notices)
    if scenario == "weighted":
        assert all(goal.weight == 7.5 for goal in item.goals)
        assert item.decision.target_confidence is Confidence.MEDIUM
    if scenario == "time":
        assert item.target_rir is None and item.goals[0].minimum == 45
        assert "41" not in item.reason
    if scenario == "persistent":
        assert item.required_goals[0].weight == 57.5 and item.required_goals[1].weight == 60
    if scenario == "severe":
        assert item.required_goals == (None, None)
        assert item.decision.primary.confidence is Confidence.HIGH
    if scenario.endswith("plateau"):
        assert any("plateau" in restriction.code for restriction in item.decision.restrictions)


@pytest.mark.parametrize(
    ("convention", "unit", "quantity", "expected"),
    [
        ("external", "reps", 10, 10),
        ("bodyweight", "reps", 10, 7),
        ("assisted_bodyweight", "reps", 10, 7),
        ("external", "seconds", 45, 31),
    ],
)
def test_deload_and_first_return_keep_real_source_and_never_advance(
    engine, convention, unit, quantity, expected
):
    timing = unit == "seconds"
    exercise = (
        replace(PRESS, target_min=30, target_max=60, target_unit=unit, target_rir=None)
        if timing
        else PRESS
    )
    version = plan(engine, exercise, settings=ProgressionSettings(START, 6))
    mass = None if convention == "external" else 80
    load = SetLoad(
        convention,
        60 if convention == "external" else 5,
        mass,
        20 if convention == "assisted_bodyweight" else 0,
    )
    store_execution(
        engine, version, 1, on(4), rows(quantity, load=load, rir="timed" if timing else 2)
    )
    deload = direct(engine, version, on(5)).exercises[0]
    assert deload.action == "deload"
    assert [goal.minimum for goal in deload.goals] == [expected] * 2
    assert deload.target_rir == (None if timing else 3)
    assert deload.target_rir_max == (None if timing else 4)
    assert deload.decision.phase_evidence.source.session_id == 1
    with pytest.raises(ValueError, match="deload dates"):
        load_normal_workout_recommendations(
            engine, version.plan_id, slot(engine, version, on(5)).day_id, on(5), as_of=on(5)
        )
    store_execution(
        engine, version, 2, on(5), rows(expected, load=load, rir="timed" if timing else 4)
    )
    returned = direct(engine, version, on(6)).exercises[0]
    assert returned.action == "establish_baseline"
    assert [goal.minimum for goal in returned.goals] == [quantity] * 2
    assert returned.evidence_session_ids == (1,)
    assert all(target.status is TargetStatus.PROVISIONAL for target in returned.decision.targets)


@pytest.mark.parametrize(
    ("week", "action", "press_load", "press_rir", "hold_seconds"),
    [
        (4, "maintain", 60, 2, 45),
        (5, "deload", 40, 3, 31),
        (6, "establish_baseline", 60, 2, 45),
    ],
    ids=["ordinary", "deload", "first-return"],
)
def test_prepared_arm_day_preserves_mixed_targets_with_legacy_timed_reserve(
    engine, week, action, press_load, press_rir, hold_seconds
):
    version = plan(engine, PRESS, ARM_HOLD, settings=ProgressionSettings(START, 6), name="Arm Day")
    record_arm_day(engine, version, 1, on(3))
    if week == 6:
        record_arm_day(engine, version, 2, on(5), deload=True)

    before = database_fingerprint(engine)
    preview = recommend_prepared_workout(engine, prepared(engine, version, on(week)))
    press, hold = preview.exercises
    assert (press.action, hold.action) == (action, action)
    assert (press.target_rir, press.target_rir_max) == (press_rir, 4 if week == 5 else None)
    assert (hold.target_rir, hold.target_rir_max) == (None, None)
    assert press.required_goals == (SetGoal(press_load, 10, 10, "reps", "external", 0),) * 2
    assert (
        hold.required_goals
        == (SetGoal(5, hold_seconds, hold_seconds, "seconds", "external", 0),) * 2
    )

    for item, exercise, unit, reserve in (
        (press, PRESS, MeasurementUnit.REPS, 2),
        (hold, ARM_HOLD, MeasurementUnit.SECONDS, None),
    ):
        exercise_id = exercise.exercise_id
        assert item.planned_exercise_id == item.actual_exercise_id == exercise_id
        context = item.decision.context
        assert context.prescription.unit is unit and context.prescription.target_rir == reserve
        source = ExecutionSource(1, on(3), exercise_id, exercise_id, time(10))
        refs = tuple(SetSource(source, exercise_id * 10 + ordinal, ordinal) for ordinal in (1, 2))
        assert item.decision.primary.evidence == EvidenceRefs((source,), refs)
        if week >= 5:
            phase = item.decision.phase_evidence
            assert phase.source == source
            assert phase.source_context.prescription == context.prescription
            if week == 6:
                performed = ExecutionSource(2, on(5), exercise_id, exercise_id + 10, time(10))
                assert phase.boundary.performed_deloads == EvidenceRefs((performed,))
    assert database_fingerprint(engine) == before


def test_other_workout_deload_does_not_block_known_return_across_plan_revision(engine):
    original = plan(engine, PRESS, settings=ProgressionSettings(START, 6))
    own = original.draft.days[0]
    other = replace(
        own,
        name="Other workout",
        weekday=1,
        exercises=(replace(PRESS, history_key="other-workout-press"),),
    )
    with patch("db.training_plans.date") as clock:
        clock.today.return_value = START
        earlier = save_training_plan(
            engine,
            replace(original.draft, effective_from=on(1), days=(own, other)),
            plan_id=original.plan_id,
        )
    store_execution(engine, earlier, 1, on(4), rows(10))
    store_execution(engine, earlier, 2, on(5), rows(10, rir=4))
    store_execution(engine, earlier, 3, on(5) + timedelta(days=1), rows(10, rir=4))
    with patch("db.training_plans.date") as clock:
        clock.today.return_value = on(6)
        changed = save_training_plan(
            engine,
            replace(
                earlier.draft, effective_from=on(6), days=(replace(own, name="Renamed"), other)
            ),
            plan_id=earlier.plan_id,
        )
    returned = direct(engine, changed, on(6)).exercises[0]
    assert returned.reason_code == "first_ordinary_baseline"
    assert returned.evidence_session_ids == (1,)
    assert [
        ref.session_id
        for ref in returned.decision.phase_evidence.boundary.performed_deloads.executions
    ] == [2]
    assert not returned.decision.phase_evidence.boundary.unverified_deloads.executions


def test_alternative_needs_verified_selection_and_uses_its_own_setting(engine):
    from db.plan_adherence import save_exercise_match

    version = plan(engine, PRESS)
    next_day = on(2)
    upcoming = prepared(engine, version, next_day).upcoming
    substitution = {upcoming.targets[0].plan_exercise_id: 12}
    with pytest.raises(ValueError, match="approved alternative"):
        direct(engine, version, next_day, substitutions=substitution)
    for number in (1, 2):
        occurrence = store_execution(engine, version, number, on(number - 1), rows(12), actual=12)
        save_exercise_match(engine, number, upcoming.targets[0].plan_exercise_id, occurrence)
    base = direct(engine, version, next_day).exercises[0]
    actual = direct(engine, version, next_day, substitutions=substitution).exercises[0]
    assert base.actual_exercise_id == 11 and not base.goals
    assert actual.actual_exercise_id == 12 and actual.action == "maintain"
    assert actual.decision.context.equipment.weight_increment_kg is None
    moved = direct(
        engine, version, next_day, substitutions=substitution, replacement_weight_steps={12: 5}
    ).exercises[0]
    assert moved.action == "increase_weight" and moved.goals[0].weight == 65
    assert {ref.actual_exercise_id for ref in moved.decision.primary.evidence.executions} == {12}
    assert direct(engine, version, next_day).exercises[0] == base


def test_prepared_selection_reloads_after_link_unlink_and_plan_revision(engine):
    version = plan(engine, PRESS)
    store_execution(engine, version, 1, on(0), rows(10, rir=3))
    held = prepared(engine, version, on(1))
    before = recommend_prepared_workout(engine, held)
    assert before.exercises[0].action == "increase_reps"
    store_execution(engine, version, 2, on(1), rows(10))
    assert recommend_prepared_workout(engine, held).exercises[0].reason_code == "already_recorded"
    unassign_scheduled_session(engine, held.upcoming.slot.day_id, on(1), 2)
    assert recommend_prepared_workout(engine, held).exercises[0].evidence_session_ids == (2,)
    changed = revise(engine, version, on(1), replace(PRESS, target_min=6, target_max=8))
    with pytest.raises(ValueError, match="Prepare the workout again"):
        recommend_prepared_workout(engine, held)
    new = direct(engine, changed, on(1)).exercises[0]
    assert new.action == "establish_baseline" and [goal.minimum for goal in new.goals] == [8, 8]


def test_unlinked_unknown_and_later_omission_cannot_supply_a_numeric_target(engine):
    version = plan(engine, PRESS)
    store_execution(engine, version, 1, on(0), rows(10, rir=3))
    store_execution(engine, None, 2, on(1), rows(12))
    unknown = direct(engine, version, on(2)).exercises[0]
    assert unknown.reason_code == "unattributed_occurrence"
    assert unknown.required_goals == (None, None) and not needs_starting_loads(
        unknown, direct(engine, version, on(2)).block
    )
    store_execution(engine, version, 3, on(2), rows(), actual=13)
    omitted = direct(engine, version, on(3)).exercises[0]
    assert omitted.reason_code == "omission" and omitted.evidence_session_ids == (3,)


def test_future_actual_and_legacy_settings_are_excluded_from_automatic_targets(engine):
    version = plan(engine, PRESS)
    store_execution(engine, version, 1, on(0), rows(10, load=None))
    store_execution(engine, version, 2, on(1), rows(12))
    before = direct(engine, version, on(2), as_of=on(0)).exercises[0]
    assert before.reason_code == "load_setting_unverified"
    assert before.evidence_session_ids == (1,)
    assert before.required_goals == (None, None)


def test_repeated_occurrences_require_positions_and_keep_independent_evidence(engine):
    version = plan(engine, PRESS, replace(PRESS, history_key="press-second-position"))
    store_execution(engine, version, 1, on(0), rows(10, rir=3))
    with engine.begin() as conn:
        conn.execute(
            BASE["workout_exercises"]
            .insert()
            .values(workout_exercise_id=12, session_id=1, exercise_id=11)
        )
        for ordinal in (1, 2):
            set_id = 110 + ordinal
            conn.execute(
                BASE["workout_sets"]
                .insert()
                .values(
                    set_id=set_id,
                    workout_exercise_id=12,
                    set_number=ordinal,
                    repetitions=8,
                    weight=40,
                    rir=2,
                )
            )
            conn.execute(classifications.insert().values(set_id=set_id, is_warmup=False))
            insert_set_load(conn, set_id, SetLoad("external", 40))
    before = direct(engine, version, on(1))
    assert [item.reason_code for item in before.exercises] == ["ambiguous_occurrence"] * 2
    for target, occurrence in zip(prepared(engine, version, on(0)).upcoming.targets, (11, 12)):
        save_exercise_match(engine, 1, target.plan_exercise_id, occurrence)
    first, second = direct(engine, version, on(1)).exercises
    assert [goal.weight for goal in first.goals] == [60, 60]
    assert [goal.weight for goal in second.goals] == [40, 40]
    assert {ref.occurrence_id for ref in first.decision.primary.evidence.executions} == {11}
    assert {ref.occurrence_id for ref in second.decision.primary.evidence.executions} == {12}


def test_complete_start_reads_legacy_key_and_explicit_save_keeps_existing_format(engine):
    version = plan(engine, PRESS)
    selected = prepared(engine, version, on(1))
    original = load_legacy_workout_recommendations(
        engine, version.plan_id, selected.upcoming.slot.day_id, on(1), as_of=on(1)
    )
    current = direct(engine, version, on(1))
    (item,) = current.exercises
    goals = (SetGoal(55, 8, 12, "reps", "external"),) * 2
    assert needs_starting_loads(item, current.block)
    save_starting_loads(engine, selected.upcoming, original.exercises[0], original.block, goals)
    created = selected.plan_created_at
    with engine.begin() as conn:
        conn.execute(starting_loads.update().values(updated_at=created - timedelta(seconds=1)))
    assert load_starting_loads(engine, selected.upcoming, item, current.block) == ()
    with engine.begin() as conn:
        conn.execute(starting_loads.update().values(updated_at=created + timedelta(seconds=1)))
    assert load_starting_loads(engine, selected.upcoming, item, current.block) == goals
    save_starting_loads(engine, selected.upcoming, item, current.block, goals)
    with engine.connect() as conn:
        payload, current_payload = conn.execute(select(starting_loads.c.loads_json)).scalars().all()
        assert current_payload == payload
    assert '"weight": 55' in payload
    assert not direct(engine, version, on(1)).exercises[0].goals
    copied = plan(engine, PRESS, name="Independent plan with reused lineage")
    copied_preview = direct(engine, copied, on(1))
    assert (
        load_starting_loads(
            engine,
            prepared(engine, copied, on(1)).upcoming,
            copied_preview.exercises[0],
            copied_preview.block,
        )
        == ()
    )


def test_count_adaptation_and_manual_preview_detect_same_set_correction_after_commit(engine):
    original = plan(engine, replace(PRESS, set_count=3))
    store_execution(engine, original, 1, on(0), (*rows(12, 10), (8, SetLoad("external", 60), 2)))
    changed = revise(engine, original, on(1), replace(PRESS, set_count=4))
    selection = ManualTargetSelection(11, 4, MeasurementUnit.REPS, 9, SetLoad("external", 55))
    held = prepared(engine, changed, on(1))
    with read_scope():
        workout = recommend_prepared_workout(engine, held)
        (item,) = workout.exercises
        current = item.decision
        scope = current.manual_preview
        assert [slot.number for slot in scope.slots] == [4]
        assert item.required_goals[-1] is None
        edited = replace(item, decision=apply_manual_preview(current, scope, (selection,)))
        assert edited.required_goals[-1].weight == 55
        assert edited.decision.targets[:3] == current.targets[:3]
        assert edited.decision.targets[3].status is TargetStatus.MANUAL
        from metrics.utils.recommendation_text import goal_summary

        assert "S4: 55 kg" in goal_summary(edited)
        assert "S4: 55 kg" in workout_template(
            held.upcoming, replace(workout, exercises=(edited,)), {11: "Press"}
        )
        with pytest.raises(ValueError, match="ordinary manual-start"):
            save_starting_loads(engine, held.upcoming, edited, workout.block, edited.goals)
        with engine.begin() as conn:
            conn.execute(
                BASE["workout_sets"]
                .update()
                .where(BASE["workout_sets"].c.set_id == 101)
                .values(repetitions=11)
            )
        fresh = recommend_prepared_workout(engine, held)
        assert fresh == direct(engine, changed, on(1))
        assert fresh.exercises[0].decision.manual_preview.fingerprint != scope.fingerprint
        with pytest.raises(ValueError, match="stale or unavailable"):
            apply_manual_preview(fresh.exercises[0].decision, scope, (selection,))
    with engine.connect() as conn:
        assert not conn.execute(select(starting_loads)).all()


def test_streamlit_partial_preview_copy_and_same_id_correction_are_read_only(engine, monkeypatch):
    original = plan(engine, replace(PRESS, set_count=3))
    store_execution(engine, original, 1, on(0), (*rows(12, 10), (8, SetLoad("external", 60), 2)))
    changed = revise(engine, original, on(1), replace(PRESS, set_count=4))
    clipboard = []
    monkeypatch.setattr("ui.utils.copy_workout._COPY", lambda *, data, key: clipboard.append(data))
    app = AppTest.from_string("""
import streamlit as st
from ui.next_workout_view import NextWorkoutView

manager, plan, day = st.session_state["fixture"]
preview = NextWorkoutView(manager, {11: "Press"}).render(
    plan.plan_id, (plan,), as_of=day
)
if preview is not None:
    st.session_state["accepted_preview"] = preview
""")
    app.session_state["fixture"] = DataManager(engine=engine), changed, on(1)
    before = database_fingerprint(engine)
    app.run()
    assert not app.exception and "S4: Unavailable" in app.code[0].value
    initial = app.session_state["accepted_preview"].recommendation.exercises[0]
    for choice in app.selectbox:
        if choice.key and choice.key.startswith("partial_start_"):
            choice.select("external")
    next(field for field in app.number_input if field.label == "Press · Set 4 reps").set_value(9)
    next(
        field for field in app.number_input if "Set 4" in field.label and "load" in field.label
    ).set_value(55.0)
    next(button for button in app.button if button.label == "Apply to preview").click().run()
    assert not app.exception
    assert "S4: 55 kg × 9 reps (manual)" in app.code[0].value
    assert clipboard[-1]["text"] == app.code[0].value + "\n"
    edited = app.session_state["accepted_preview"].recommendation.exercises[0]
    assert edited.decision.targets[:3] == initial.decision.targets[:3]
    assert edited.decision.targets[3].status is TargetStatus.MANUAL
    assert database_fingerprint(engine) == before
    with engine.begin() as conn:
        conn.execute(
            BASE["workout_sets"]
            .update()
            .where(BASE["workout_sets"].c.set_id == 101)
            .values(repetitions=11)
        )
    app.run()
    assert not app.exception and "S4: Unavailable" in app.code[0].value
    assert any("partial target was cleared" in note.value for note in app.caption)


def test_insights_uses_the_same_active_decision_and_txt_only_reads_actual_fields(engine):
    from ui.sidebar_upload import SidebarUpload

    version = plan(engine, PRESS)
    store_execution(engine, version, 1, on(0), rows(10, rir=3))
    store_execution(engine, version, 2, on(1), rows(11, rir=3))
    upcoming = prepared(engine, version, on(2)).upcoming
    workout = direct(engine, version, on(2))
    history = load_plan_performance(engine, version.plan_id, on(0), on(2))
    before = database_fingerprint(engine)
    report = compute_training_insights(
        history, as_of=on(2), preview=WorkoutPreview(upcoming, workout)
    )
    item = workout.exercises[0]
    assert item.action == "increase_reps"
    assert any(annotation.recommendation is item for annotation in report.annotations)
    text = workout_template(upcoming, workout, {11: "Press"})
    assert "Target:" in text and "Plan:" in text
    parser = object.__new__(SidebarUpload)
    assert parser._parse_txt(text) is None
    filled = text.replace("Result:\nRIR:", "Result: 8x55 / 7x50\nRIR: 2 / 0")
    assert parser._parse_txt(filled) == [
        {
            "name": "Press",
            "sets": [
                {"reps": 8, "weight": 55.0, "rir": 2},
                {"reps": 7, "weight": 50.0, "rir": 0},
            ],
        }
    ]
    assert database_fingerprint(engine) == before


def test_txt_refuses_ambiguous_mixed_conventions_but_preserves_zero_external_load(engine):
    version = plan(engine, PRESS)
    mixed = ((10, SetLoad("external", 0), 2), (10, SetLoad("bodyweight", 0, 80), 2))
    store_execution(engine, version, 1, on(0), mixed)
    next_workout = prepared(engine, version, on(1)).upcoming
    result = direct(engine, version, on(1))
    assert [goal.load_type for goal in result.exercises[0].goals] == ["external", "bodyweight"]
    assert workout_template_limitation(result)
    with pytest.raises(ValueError, match="multiple load conventions"):
        workout_template(next_workout, result, {11: "Press"})
    store_execution(engine, version, 2, on(1), rows(10, load=SetLoad("external", 0)))
    next_workout = prepared(engine, version, on(2)).upcoming
    result = direct(engine, version, on(2))
    assert "Target: 0 kg" in workout_template(next_workout, result, {11: "Press"})


def test_legacy_policy_arguments_are_rejected_at_the_public_boundary(engine):
    version = plan(engine, PRESS)
    for options in ({"policy": ProgressionPolicy()}, {"deload_policy": DeloadPolicy()}):
        with pytest.raises(TypeError, match="VNextPolicy"):
            direct(engine, version, on(1), **options)
    ordinary = VNextPolicy()
    custom = replace(ordinary, history=replace(ordinary.history, max_age_days=42))
    with read_scope():
        assert direct(engine, version, on(1)).exercises[0].decision.policy == ordinary
        assert direct(engine, version, on(1), policy=custom).exercises[0].decision.policy == custom


def test_sd02_engine_level_equalization_requires_established_incidental_intent(engine):
    version = plan(engine, replace(PRESS, set_count=3))
    working_sets = tuple((12, SetLoad("external", weight), 2) for weight in (60, 55, 55))
    store_execution(engine, version, 1, on(0), working_sets)
    store_execution(engine, version, 2, on(1), working_sets)
    preview_date = on(2)
    (active,) = direct(engine, version, preview_date).exercises
    (legacy,) = load_legacy_workout_recommendations(
        engine,
        version.plan_id,
        slot(engine, version, preview_date).day_id,
        preview_date,
        as_of=preview_date,
    ).exercises

    maintenance_goals = (
        SetGoal(60, 12, 12, "reps", "external", 0.0),
        SetGoal(55, 12, 12, "reps", "external", 0.0),
        SetGoal(55, 12, 12, "reps", "external", 0.0),
    )
    assert legacy.rules_version == LEGACY_RULES_VERSION
    assert (legacy.action, legacy.reason_code) == ("equalize_weight", "equalize_loads")
    assert legacy.goals == (
        maintenance_goals[0],
        SetGoal(60, 8, 8, "reps", "external", 0.0),
        SetGoal(60, 8, 8, "reps", "external", 0.0),
    )
    assert (legacy.target_rir, legacy.target_rir_max) == (2, None)
    assert legacy.evidence_session_ids == (2,)
    assert legacy.evidence_dates == (on(1),)

    context = active.decision.context
    assert active.rules_version == RULES_VERSION
    assert context.equipment.weight_increment_kg == 2.5
    assert context.equipment.programming_intent is LoadProgrammingIntent.UNKNOWN
    candidates = load_history_candidates(engine, context)
    earlier = ExecutionSource(1, on(0), 11, 11, time(9))
    latest = ExecutionSource(2, on(1), 11, 21, time(9))
    earlier_sets = tuple(SetSource(earlier, 100 + ordinal, ordinal) for ordinal in (1, 2, 3))
    latest_sets = tuple(SetSource(latest, 200 + ordinal, ordinal) for ordinal in (1, 2, 3))
    both = EvidenceRefs((earlier, latest), earlier_sets + latest_sets)
    slot_two = EvidenceRefs((earlier, latest), (earlier_sets[1], latest_sets[1]))
    maintenance_sources = tuple(EvidenceRefs((latest,), (source,)) for source in latest_sets)

    # Explicit programming intent is supplied only at the engine boundary.
    # All three decisions use the same recorded history and default policy.
    for intent in LoadProgrammingIntent:
        supplied = replace(context, equipment=replace(context.equipment, programming_intent=intent))
        history = select_history(supplied, candidates)
        analysis = analyze_set_history(assess_history(history))
        decision = resolve_exercise(analysis)
        assert decision.policy == VNextPolicy()
        assert tuple(target.slot for target in decision.targets) == (1, 2, 3)
        assert all(
            target.reserve == ReserveBand(2)
            and target.status is TargetStatus.ESTABLISHED
            and target.target_confidence is Confidence.HIGH
            for target in decision.targets
        )
        goals = tuple(target.goal for target in decision.targets)
        actions = tuple(target.decision.action for target in decision.targets)
        sources = tuple(target.decision.evidence for target in decision.targets)
        if intent is LoadProgrammingIntent.INCIDENTAL:
            assert decision.primary.action is Action.EQUALIZE_WEIGHT
            assert decision.primary.reason_code == "incidental_external_load_equalization"
            assert goals == (
                maintenance_goals[0],
                SetGoal(57.5, 8, 8, "reps", "external", 0.0),
                maintenance_goals[2],
            )
            assert actions == (Action.MAINTAIN, Action.EQUALIZE_WEIGHT, Action.MAINTAIN)
            assert decision.primary.evidence == decision.primary.details.complete_load == both
            assert sources == (maintenance_sources[0], slot_two, maintenance_sources[2])
            assert decision.targets[1].decision.details.complete_load == slot_two
            assert decision.targets[0] == active.decision.targets[0]
            assert decision.targets[2] == active.decision.targets[2]
        else:
            assert decision.primary.action is Action.MAINTAIN
            assert decision.primary.reason_code == "supported_recorded_maintenance"
            assert goals == maintenance_goals
            assert actions == (Action.MAINTAIN,) * 3
            assert decision.primary.evidence == EvidenceRefs((latest,), latest_sets)
            assert sources == maintenance_sources
            proposal = propose_ordinary_progression(analysis)
            assert proposal.change is None
            assert proposal.load_confirmation == both
            (limit,) = [
                item
                for item in proposal.limits
                if item.reason == "incidental_mixed_load_intent_unverified"
            ]
            assert limit.action is Action.EQUALIZE_WEIGHT
            assert limit.evidence == both
            if intent is LoadProgrammingIntent.UNKNOWN:
                assert decision == active.decision


def test_sd08_same_records_set_count_revision_preserves_only_attributed_targets(engine):
    original_exercise = replace(PRESS, set_count=3)
    original = plan(engine, original_exercise)
    store_execution(engine, original, 1, on(0), (*rows(12, 10), (8, SetLoad("external", 60), 2)))
    changed = revise(engine, original, on(1), replace(original_exercise, set_count=4))
    legacy, active = compare_single_exercise(engine, changed, on(1))

    original_goals = tuple(SetGoal(60, reps, reps, "reps", "external", 0) for reps in (12, 10, 8))
    assert (legacy.action, legacy.reason_code) == ("maintain", "changed_set_count")
    assert legacy.required_goals == (*original_goals, SetGoal(None, 8, 12, "reps"))
    assert active.required_goals == (*original_goals, None)
    for item in (legacy, active):
        assert item.evidence_session_ids == (1,)
        assert item.evidence_dates == (on(0),)
        assert (item.target_rir, item.target_rir_max) == (2, None)

    decision = active.decision
    assert (decision.primary.action, decision.primary.reason_code) == (
        Action.ESTABLISH_BASELINE,
        "adapted_prescription_baseline",
    )
    targets = decision.targets
    assert tuple(target.slot for target in targets) == (1, 2, 3, 4)
    source = ExecutionSource(1, on(0), 11, 11, time(9))
    sets = tuple(SetSource(source, 100 + ordinal, ordinal) for ordinal in (1, 2, 3))
    assert decision.primary.evidence == EvidenceRefs((source,), sets)
    assert not decision.primary.details.complete_load.sets
    for target, ref in zip(targets[:3], sets, strict=True):
        assert target.decision.action is Action.ESTABLISH_BASELINE
        assert target.status is TargetStatus.PROVISIONAL
        assert target.target_confidence is Confidence.LOW
        assert target.reserve == ReserveBand(2)
        assert target.decision.evidence == EvidenceRefs((source,), (ref,))
    unavailable = targets[3]
    assert unavailable.decision.reason_code == "new_required_set"
    assert (
        unavailable.status is TargetStatus.MANUAL
        and unavailable.target_confidence is Confidence.LOW
    )
    assert unavailable.goal is None and unavailable.reserve is None
    assert unavailable.decision.evidence == EvidenceRefs((source,))
    assert tuple(slot.number for slot in decision.manual_preview.slots) == (4,)


def test_sd09_same_records_deload_return_and_post_deload_confirmation_reset(engine):
    version = plan(engine, PRESS, settings=ProgressionSettings(START, 6))
    store_execution(engine, version, 1, on(3), rows(12))
    store_execution(engine, version, 2, on(4), rows(12))
    ordinary = ExecutionSource(2, on(4), 11, 21, time(9))
    ordinary_sets = (SetSource(ordinary, 201, 1), SetSource(ordinary, 202, 2))
    ordinary_refs = EvidenceRefs((ordinary,), ordinary_sets)
    lowered = (SetGoal(40, 12, 12, "reps", "external", 0),) * 2
    ordinary_goals = (SetGoal(60, 12, 12, "reps", "external", 0),) * 2

    legacy_deload, deload = compare_single_exercise(engine, version, on(5))
    assert (legacy_deload.action, legacy_deload.reason_code) == ("deload", "scheduled_deload")
    assert (deload.action, deload.reason_code) == ("deload", "supported_deload_source")
    for item in (legacy_deload, deload):
        assert item.required_goals == lowered
        assert (item.target_rir, item.target_rir_max) == (3, 4)
        assert (item.evidence_session_ids, item.evidence_dates) == ((2,), (on(4),))
    assert deload.decision.primary.evidence == ordinary_refs
    assert deload.decision.phase_evidence.source == ordinary
    for target, ref in zip(deload.decision.targets, ordinary_sets, strict=True):
        assert target.decision.action is Action.DELOAD
        assert target.decision.evidence == EvidenceRefs((ordinary,), (ref,))
        assert target.reduction_dimension is ReductionDimension.WEIGHT
        assert target.relative_reduction == Fraction(1, 3)

    store_execution(engine, version, 3, on(5), rows(12, load=SetLoad("external", 40), rir=4))
    performed_deload = ExecutionSource(3, on(5), 11, 31, time(9))
    legacy_return, returning = compare_single_exercise(engine, version, on(6))
    assert (legacy_return.action, legacy_return.reason_code) == ("maintain", "resume_after_deload")
    assert (returning.action, returning.reason_code) == (
        "establish_baseline",
        "first_ordinary_baseline",
    )
    for item in (legacy_return, returning):
        assert item.required_goals == ordinary_goals
        assert (item.target_rir, item.target_rir_max) == (2, None)
        assert (item.evidence_session_ids, item.evidence_dates) == ((2,), (on(4),))
    assert returning.decision.primary.evidence == ordinary_refs
    phase = returning.decision.phase_evidence
    assert phase.source == ordinary and phase.fresh_baseline == EvidenceRefs()
    assert phase.boundary.ordinary_from == on(6)
    assert phase.boundary.performed_deloads == EvidenceRefs((performed_deload,))
    reserve_notices = tuple(
        notice for notice in returning.decision.notices if notice.code == "target_reserve_missing"
    )
    assert reserve_notices == tuple(
        Notice(
            "target_reserve_missing",
            f"Set {ordinal}. The target reserve for this historical deload could not be verified.",
            EvidenceRefs(
                (performed_deload,),
                (SetSource(performed_deload, 300 + ordinal, ordinal),),
            ),
        )
        for ordinal in (1, 2)
    )
    assert recommendation_notices(returning) == tuple(
        notice.explanation for notice in reserve_notices
    )
    for target, ref in zip(returning.decision.targets, ordinary_sets, strict=True):
        assert (
            target.status is TargetStatus.PROVISIONAL and target.target_confidence is Confidence.LOW
        )
        assert target.decision.action is Action.ESTABLISH_BASELINE
        assert target.decision.evidence == EvidenceRefs((ordinary,), (ref,))

    store_execution(engine, version, 4, on(6), rows(12))
    legacy_next, next_workout = compare_single_exercise(engine, version, on(7))
    assert (legacy_next.action, legacy_next.reason_code) == (
        "increase_weight",
        "upper_range_confirmed",
    )
    assert legacy_next.required_goals == (SetGoal(62.5, 8, 8, "reps", "external", 0),) * 2
    assert (next_workout.action, next_workout.reason_code) == (
        "maintain",
        "supported_recorded_maintenance",
    )
    assert next_workout.required_goals == ordinary_goals
    for item in (legacy_next, next_workout):
        assert (item.target_rir, item.target_rir_max) == (2, None)
        assert (item.evidence_session_ids, item.evidence_dates) == ((4,), (on(6),))
    fresh = ExecutionSource(4, on(6), 11, 41, time(9))
    fresh_sets = (SetSource(fresh, 401, 1), SetSource(fresh, 402, 2))
    fresh_refs = EvidenceRefs((fresh,), fresh_sets)
    decision = next_workout.decision
    assert decision.primary.evidence == decision.phase_evidence.fresh_baseline == fresh_refs
    assert decision.primary.details.complete_load == EvidenceRefs()
    assert decision.phase_evidence.boundary.performed_deloads == EvidenceRefs((performed_deload,))
    assert all(notice.code != "target_reserve_missing" for notice in decision.notices)
    for target, ref in zip(decision.targets, fresh_sets, strict=True):
        assert (
            target.status is TargetStatus.ESTABLISHED and target.decision.action is Action.MAINTAIN
        )
        assert target.decision.evidence == EvidenceRefs((fresh,), (ref,))

    candidates = load_history_candidates(engine, decision.context)
    assert {candidate.source.session_id for candidate in candidates} == {1, 2, 3, 4}
    history = select_history(decision.context, candidates)
    (day,) = history.ordinary_window
    assert day.comparison_boundary is HistoryReason.DELOAD_RESET
    assert history.confirmation_candidate_dates == (on(6),)
    assert tuple(item.evidence.event.source for item in day.observations) == (fresh,)


@pytest.mark.parametrize(
    ("june_sets", "severe_history"),
    [
        pytest.param((), False, id="november-only"),
        pytest.param(((3, 19, 8, 3),), False, id="single-expired-execution"),
        pytest.param(
            ((1, 5, 13, 3), (2, 12, 13, 3), (3, 19, 5, 2)), True, id="expired-severe-decline"
        ),
    ],
)
def test_squat_expired_history_requires_evidence_of_a_severe_decline(
    engine, june_sets, severe_history
):
    with engine.begin() as conn:
        conn.execute(
            BASE["exercises"].insert().values(exercise_id=14, exercise_name="Barbell Squat")
        )
    version = save_training_plan(
        engine,
        TrainingPlanDraft(
            "Synthetic squat",
            date(2026, 6, 5),
            (
                TrainingDay(
                    "Squat",
                    4,
                    (PlannedExercise(14, 3, 5, 8, target_rir=3, weight_increment=2.5),),
                ),
            ),
        ),
    )
    load = SetLoad("external", 90)
    for session, day, repetitions, reserve in june_sets:
        store_execution(
            engine,
            version,
            session,
            date(2026, 6, day),
            ((repetitions, load, reserve),) * 3,
            actual=14,
        )
    for session, day, repetitions, reserves in (
        (4, 7, 6, (3, 3, 3)),
        (5, 13, 8, (3, 3, 2)),
        (6, 27, 9, (3, 3, 2)),
    ):
        store_execution(
            engine,
            version,
            session,
            date(2026, 11, day),
            tuple((repetitions, load, reserve) for reserve in reserves),
            actual=14,
            scheduled=date(2026, 11, 6) if day == 7 else None,
        )

    (result,) = direct(engine, version, date(2026, 12, 4)).exercises
    if severe_history:
        (before_expiry,) = direct(engine, version, date(2026, 6, 26)).exercises
        assert before_expiry.reason_code == "unresolved_severe_regression"
        assert tuple(ref.set_id for ref in before_expiry.decision.primary.evidence.sets) == (
            101,
            102,
            103,
            201,
            202,
            203,
            301,
            302,
            303,
        )
        assert (result.action, result.reason_code) == (
            "manual_review",
            "severe_history_needs_baseline_review",
        )
        assert result.required_goals == (None, None, None)
        assert result.evidence_session_ids == (1, 2, 3)
        assert not result.decision.primary.evidence.sets
    else:
        assert (result.action, result.reason_code) == ("maintain", "supported_recorded_maintenance")
        assert result.required_goals == (SetGoal(90, 8, 8, "reps", "external", 0),) * 3
        assert result.target_rir == 3
        assert result.evidence_dates == (date(2026, 11, 27),)
        assert tuple(ref.set_id for ref in result.decision.primary.evidence.sets) == (601, 602, 603)
        assert all(target.decision.action is Action.MAINTAIN for target in result.decision.targets)
        assert result.decision.primary.details.complete_load == EvidenceRefs()
        (reserve_notice,) = (
            notice for notice in result.decision.notices if notice.code == "reserve_below_target"
        )
        assert reserve_notice.evidence.sets == (result.decision.primary.evidence.sets[2],)
        assert all(
            restriction.code != "severe_history_needs_baseline_review"
            for restriction in result.decision.restrictions
        )


@pytest.mark.parametrize("old_weight", [90, 80], ids=["flat-same-load", "flat-different-load"])
def test_flat_expired_history_leaves_one_successful_squat_execution_eligible(engine, old_weight):
    exercise = replace(PRESS, set_count=3, target_min=5, target_rir=3)
    version = save_training_plan(
        engine,
        TrainingPlanDraft(
            "Squat baseline", date(2026, 6, 5), (TrainingDay("Squat", 4, (exercise,)),)
        ),
    )
    for session, june_day in enumerate((5, 12, 19), 1):
        store_execution(
            engine,
            version,
            session,
            date(2026, 6, june_day),
            ((8, SetLoad("external", old_weight), 3),) * 3,
        )
    store_execution(engine, version, 6, date(2026, 11, 27), ((9, SetLoad("external", 90), 4),) * 3)

    (result,) = direct(engine, version, date(2026, 12, 4)).exercises
    assert (result.action, result.reason_code) == ("increase_reps", "verified_additional_reserve")
    assert result.required_goals == tuple(
        SetGoal(90, reps, reps, "reps", "external", 0) for reps in (10, 9, 9)
    )
    assert result.target_rir == 3
    assert [ref.set_id for ref in result.decision.primary.evidence.sets] == [601]
    context = result.decision.context
    history = select_history(context, load_history_candidates(engine, context))
    analysis = analyze_set_history(assess_history(history))
    assert all(item.regression.status is Regression.UNKNOWN for item in analysis.slots)
    assert all(
        item.code != "severe_history_needs_baseline_review" for item in result.decision.restrictions
    )


@pytest.mark.parametrize("other_position", [False, True], ids=["own-only", "other-position"])
def test_other_planned_position_does_not_invent_severe_history(engine, other_position):
    exercise = replace(PRESS, set_count=3, target_min=5, target_rir=3)
    other = replace(exercise, history_key="other-squat-position")
    row = replace(exercise, exercise_id=13, history_key="accessory-row")
    version = save_training_plan(
        engine,
        TrainingPlanDraft(
            "Separate squat positions",
            date(2026, 11, 13),
            (TrainingDay("Other", 3, (row, other)), TrainingDay("Own", 4, (exercise,))),
        ),
    )
    working_sets = ((8, SetLoad("external", 60), 3),) * 3
    for session, november_day in enumerate((20, 27), 1):
        store_execution(engine, version, session, date(2026, 11, november_day), working_sets)
    if other_position:
        store_execution(engine, version, 3, date(2026, 12, 3), working_sets)

    (result,) = direct(engine, version, date(2026, 12, 4)).exercises
    assert all(
        item.code != "severe_history_needs_baseline_review" for item in result.decision.restrictions
    )
    if other_position:
        assert (result.action, result.reason_code) == (
            "manual_review",
            "adaptation_context_unverified",
        )
        assert result.required_goals == (None, None, None)
        assert result.evidence_session_ids == (3,)
    else:
        assert (result.action, result.reason_code) == ("maintain", "supported_recorded_maintenance")
        assert result.required_goals == (SetGoal(60, 8, 8, "reps", "external", 0),) * 3
        assert [ref.set_id for ref in result.decision.primary.evidence.sets] == [201, 202, 203]


@pytest.mark.parametrize("last_reps", [6, 11], ids=["still-severe", "genuinely-recovered"])
def test_rep_range_revision_preserves_severe_review_after_lower_baseline_stabilizes(
    engine, last_reps
):
    exercise = replace(PRESS, target_min=5)
    original = plan(engine, exercise)
    for session, repetitions in enumerate((14, 14, 5, 6, 6, 6, last_reps), 1):
        store_execution(engine, original, session, on(session - 1), rows(repetitions))
        if session not in (3, 6 if last_reps == 11 else 7):
            continue
        (result,) = direct(engine, original, on(session), as_of=on(session - 1)).exercises
        assert (result.action, result.reason_code) == (
            "manual_review",
            "unresolved_severe_regression",
        )
        assert result.required_goals == (None, None)
        drops = result.decision.primary.details.regression
        assert {(drop.baseline_median, drop.observed, drop.latest.set_id) for drop in drops} >= {
            (16, 7, 301),
            (16, 7, 302),
        }
        assert {ref.set_id for ref in result.decision.primary.evidence.sets} >= {
            101,
            102,
            201,
            202,
            301,
            302,
        }

    revision = revise(engine, original, on(7), replace(exercise, target_max=11))
    (result,) = direct(engine, revision, on(7)).exercises
    if last_reps == 11:
        assert (result.action, result.reason_code) == (
            "establish_baseline",
            "adapted_prescription_baseline",
        )
        assert result.required_goals == (SetGoal(60, 11, 11, "reps", "external", 0),) * 2
        assert tuple(ref.set_id for ref in result.decision.primary.evidence.sets) == (701, 702)
        return
    assert (result.action, result.reason_code) == (
        "manual_review",
        "severe_history_needs_baseline_review",
    )
    assert result.required_goals == (None, None)
    assert set(result.evidence_session_ids) == set(range(1, 8))


def test_synthetic_semantic_report_and_benchmark_use_read_only_active_routes():
    engine, version = create_fixture(weeks=2)
    try:
        report = compare_recommendations(engine, version)
        assert report == compare_recommendations(engine, version)
        assert (
            report["legacy_rules"] == LEGACY_RULES_VERSION
            and report["active_rules"] == RULES_VERSION
        )
        assert report["category_counts"]["SD08"] > 0
        assert all(
            item["active"]["slots"]
            for scenario in report["scenarios"]
            for item in scenario["exercises"]
        )
        comparison = compare_synthetic_fixture(engine, version)
        (ordinary,) = [
            item for item in comparison["scenarios"] if item["scenario"] == "verified_ordinary"
        ]
        assert [
            (item["actual_exercise_id"], item["active"]["action"]) for item in ordinary["exercises"]
        ] == [
            (101, "maintain"),
            (102, "increase_reps"),
            (103, "reduce_weight"),
            (104, "maintain"),
            (105, "maintain"),
            (106, "increase_weight"),
        ]
        assert ordinary["exercises"][0]["review_categories"] == ["SD01"]
        assert ordinary["exercises"][4]["active"]["slots"][0]["goal"]["minimum"] == 20
        measurements = benchmark(engine, version)
        assert measurements["database_unchanged"]
        assert measurements["warm_prepared"]["sql_count"] == 0
    finally:
        engine.dispose()
