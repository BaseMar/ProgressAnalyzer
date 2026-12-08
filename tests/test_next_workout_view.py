"""Real Streamlit reruns for next-session selection, alternatives and target states."""

from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import select, text
from streamlit.testing.v1 import AppTest

from db.plan_adherence import (
    actual_exercises,
    actual_sets,
    load_plan_adherence,
    save_exercise_match,
)
from db.plan_schedule import assign_scheduled_session, load_scheduled_workouts
from db.progression import load_workout_recommendations
from db.set_classifications import classifications
from db.set_loads import insert_set_load, save_session_set_loads
from db.training_plans import save_training_plan
from metrics.utils.recommendation_text import goal_summary
from models.progression import ExerciseRecommendation, SetGoal
from models.set_load import SetLoad
from models.training_plan import (
    PlannedExercise,
    ProgressionSettings,
    TrainingDay,
    TrainingPlanDraft,
)
from test_plan_schedule import schedule_data as schedule_data
from test_progression import PLAN
from test_vnext_engine_integration import PRESS, direct, on, revise, rows, store_execution
from test_vnext_engine_integration import engine as engine
from test_vnext_history_adapter import ARM_HOLD, BASE, plan, record_arm_day
from test_vnext_history_adapter import fresh_engine as fresh_engine
from ui.utils.recommendation_sets import recommendation_sets_html

START = date(2026, 5, 4)
AS_OF = date(2026, 5, 20)
NEXT = date(2026, 5, 25)

APP = """
import streamlit as st
from data_manager import DataManager
from ui.next_workout_view import NextWorkoutView
from db.training_plans import load_training_plan_versions
manager = object.__new__(DataManager)
manager.engine = st.session_state["test_engine"]
versions = load_training_plan_versions(manager.engine, st.session_state["plan_id"])
NextWorkoutView(manager, {1: "Barbell Bench Press", 2: "Machine Chest Press"}).render(
    st.session_state["plan_id"], versions, as_of=st.session_state["as_of"])
"""


def seed(
    schedule_data, *, planned=PLAN, actual_id=1, classification=False, rir=2, progression=True
):
    engine, _, source, sessions = schedule_data
    plan = save_training_plan(
        engine,
        replace(
            source.draft,
            name="Strength block",
            effective_from=START,
            days=(TrainingDay("Upper A", 0, (planned,)),),
            progression=ProgressionSettings(START, 7) if progression else None,
        ),
    )
    if actual_id == 2:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO exercises (exercise_id, exercise_name) VALUES (2, 'Machine Chest Press')"
                )
            )
    with engine.begin() as connection:
        for sid, day in ((2, date(2026, 5, 11)), (3, date(2026, 5, 18))):
            connection.execute(
                sessions.update().where(sessions.c.session_id == sid).values(session_date=day)
            )
            connection.execute(
                actual_exercises.insert().values(
                    workout_exercise_id=sid * 100, session_id=sid, exercise_id=actual_id
                )
            )
            connection.execute(
                actual_sets.insert(),
                [
                    {
                        "set_id": sid * 10 + number,
                        "workout_exercise_id": sid * 100,
                        "set_number": number,
                        "repetitions": 10,
                        "weight": 60.0,
                        "rir": rir,
                    }
                    for number in (1, 2, 3)
                ],
            )
            if classification is not None:
                connection.execute(
                    classifications.insert(),
                    [
                        {"set_id": sid * 10 + number, "is_warmup": classification}
                        for number in (1, 2, 3)
                    ],
                )
            for number in (1, 2, 3):
                insert_set_load(connection, sid * 10 + number, SetLoad("external", 60))
    slots = load_scheduled_workouts(engine, plan.plan_id, date(2026, 5, 11), NEXT)
    for sid, slot in zip((2, 3), slots):
        assign_scheduled_session(engine, slot.day_id, slot.scheduled_date, sid)
        if actual_id != 1:
            target = (
                load_plan_adherence(engine, plan.plan_id, slot.scheduled_date, slot.scheduled_date)
                .workouts[0]
                .targets[0]
            )
            save_exercise_match(engine, sid, target.plan_exercise_id, sid * 100)
    return plan


def start_app(engine, plan, as_of=AS_OF):
    app = AppTest.from_string(APP, default_timeout=30)
    app.session_state["test_engine"] = engine
    app.session_state["plan_id"] = plan.plan_id
    app.session_state["as_of"] = as_of
    app.run()
    assert not app.exception
    assert not app.error
    return app


def start_overview(engine, as_of, names):
    app = AppTest.from_string(
        """
import streamlit as st
from data_manager import DataManager
from ui.overview_view import OverviewView

engine, as_of, names = st.session_state["fixture"]
OverviewView(DataManager(engine=engine), names, input_data=None).render(as_of=as_of)
""",
        default_timeout=30,
    )
    app.session_state["fixture"] = engine, as_of, names
    app.session_state["overview_tab"] = "Next workout"
    app.run()
    assert not app.exception
    assert not app.error
    return app


def rendered(app):
    return "\n".join(item.value for item in app.markdown)


def exercise_html(app):
    return next(item.value for item in app.markdown if 'class="recommendation-list"' in item.value)


def test_next_normal_goal_and_evidence_render_without_changing_logged_data(schedule_data):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data)
    with engine.connect() as connection:
        before = connection.execute(select(actual_sets)).mappings().all()
    app = start_app(engine, plan)
    assert app.selectbox(key=f"next_workout_{plan.plan_id}").value.endswith(str(NEXT))
    assert "3 × 6 reps · 62.5 kg" in exercise_html(app)
    assert "RIR ≥ 2" in exercise_html(app)
    assert "Increase load" in exercise_html(app)
    assert "Sources: 11 May and 18 May" in exercise_html(app)
    assert "session #3" not in exercise_html(app)
    assert not app.dataframe
    with engine.connect() as connection:
        assert connection.execute(select(actual_sets)).mappings().all() == before


def test_sources_across_new_year_show_each_date_once_with_its_year(engine):
    version = save_training_plan(
        engine,
        TrainingPlanDraft("Upper", date(2026, 12, 21), (TrainingDay("Upper", 0, (PRESS,)),)),
    )
    store_execution(engine, version, 1, date(2027, 1, 4), rows(12))
    store_execution(engine, version, 2, date(2026, 12, 28), rows(12))

    app = start_overview(engine, date(2027, 1, 11), {11: "Press"})
    assert "Increase load" in exercise_html(app)
    assert "Sources: 28 Dec 2026 and 4 Jan 2027</p>" in exercise_html(app)


def test_deload_and_return_render_as_different_decisions(schedule_data):
    engine, _, _, sessions = schedule_data
    plan = seed(schedule_data)
    with engine.begin() as connection:
        connection.execute(
            sessions.update()
            .where(sessions.c.session_id == 3)
            .values(session_date=date(2026, 6, 8))
        )
    # Move the latest log to the last normal Monday rather than leaving an old slot linked.
    from db.plan_schedule import unassign_scheduled_session

    old = load_scheduled_workouts(engine, plan.plan_id, date(2026, 5, 18), date(2026, 5, 18))[0]
    unassign_scheduled_session(engine, old.day_id, old.scheduled_date, 3)
    normal = load_scheduled_workouts(engine, plan.plan_id, date(2026, 6, 8), date(2026, 6, 8))[0]
    assign_scheduled_session(engine, normal.day_id, normal.scheduled_date, 3)
    app = start_app(engine, plan, as_of=date(2026, 6, 15))
    assert "3 × 10 reps · 40 kg" in exercise_html(app)
    assert "RIR 3–4" in exercise_html(app)
    assert "Target: 40 kg · 3 × 10 reps · RIR 3–4" in app.code[0].value
    assert "recommendation-phase--deload" in rendered(app)
    key = f"{normal.day_id}:2026-06-22"
    app.selectbox(key=f"next_workout_{plan.plan_id}").select(key).run()
    assert not app.exception
    assert "Return after deload" in exercise_html(app)
    assert "3 × 10 reps · 60 kg" in exercise_html(app)
    assert "RIR ≥ 2" in exercise_html(app)


@pytest.mark.parametrize(
    ("recorded_reps", "recorded_rir", "label", "note", "affected_sets"),
    [
        (
            (9, 9, 9),
            (2, 2, 2),
            "Plan limit",
            "The plan caps the target at 8 reps per set.",
            "sets 1–3",
        ),
        ((9, 8, 9), (2, 3, 2), "Plan limit", "The plan caps sets 1 and 3 at 8 reps.", "sets 1, 3"),
        (
            (8, 8, 8),
            (3, 3, 2),
            "Repeat result",
            "Keep the supported recorded setting and quantity.",
            "set 3",
        ),
    ],
    ids=["all-sets-capped", "some-sets-capped", "ordinary-maintenance"],
)
def test_squat_explains_plan_cap_and_keeps_source_and_rir_warning(
    engine, recorded_reps, recorded_rir, label, note, affected_sets
):
    with engine.begin() as connection:
        connection.execute(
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
    for session, performed, scheduled, reps, reserves in (
        (3, date(2026, 6, 19), None, (8, 8, 8), (3, 3, 3)),
        (4, date(2026, 11, 7), date(2026, 11, 6), (6, 6, 6), (3, 3, 3)),
        (5, date(2026, 11, 13), None, (8, 8, 8), (3, 3, 2)),
        (6, date(2026, 11, 27), None, recorded_reps, recorded_rir),
    ):
        store_execution(
            engine,
            version,
            session,
            performed,
            tuple((quantity, load, rir) for quantity, rir in zip(reps, reserves, strict=True)),
            actual=14,
            scheduled=scheduled,
        )
    app = start_overview(engine, date(2026, 12, 4), {14: "Barbell Squat"})
    card = exercise_html(app)
    assert "3 × 8 reps · 90 kg" in card and "RIR ≥ 3" in card
    assert f'recommendation-action--maintain">{label}</span>' in card
    assert f'<p>{note}</p><p class="recommendation-source">Source: 27 Nov</p>' in card
    assert card.count("Prior RIR below target:") == 1
    assert f"Prior RIR below target: {affected_sets}." in card
    assert "The recorded reserve was below the target." not in card
    target = "90 kg · 3 × 8 reps · RIR ≥ 3"
    assert f"Target: {target}" in app.code[0].value.splitlines()
    assert note not in app.code[0].value and "27 Nov" not in app.code[0].value
    assert f"Next target: 04 Dec: {target}." in rendered(app)


def test_squat_retains_add_a_rep_when_another_set_is_capped(engine):
    exercise = replace(PRESS, set_count=3, target_min=5, target_max=8, target_rir=3)
    version = plan(engine, exercise, name="Squat")
    load = SetLoad("external", 90)
    store_execution(engine, version, 1, on(0), ((9, load, 2), (6, load, 4), (8, load, 3)))

    (item,) = direct(engine, version, on(1)).exercises
    assert item.action == "increase_reps"
    assert item.required_goals == tuple(
        SetGoal(90, reps, reps, "reps", "external", 0) for reps in (8, 7, 8)
    )
    assert item.target_rir == 3
    assert [target.status.value for target in item.decision.targets] == ["established"] * 3
    assert [ref.set_id for ref in item.decision.primary.evidence.sets] == [102]

    app = start_overview(engine, on(1), {11: "Barbell Squat"})
    card = exercise_html(app)
    assert "Add a rep" in card and "Plan limit" not in card
    assert "7 reps" in card and "RIR ≥ 3" in card
    assert "The plan caps set 1 at 8 reps." in card
    assert "Prior RIR below target: set 1." in card
    assert "Source: 2 Nov" in card
    assert "Target: 90 kg · 8 / 7 / 8 reps · RIR ≥ 3" in app.code[0].value.splitlines()


def test_single_rep_plan_cap_explains_only_the_capped_set(engine):
    version = plan(engine, replace(PRESS, target_min=1, target_max=1))
    store_execution(engine, version, 1, on(0), rows(2, 1, rir=1))

    app = start_overview(engine, on(1), {11: "Press"})
    assert "The plan caps set 1 at 1 rep." in exercise_html(app)


@pytest.mark.parametrize(
    ("week", "label", "load", "seconds", "reserve"),
    [
        (4, "Repeat result", 60, 45, "RIR ≥ 2"),
        (5, "Deload", 40, 31, "RIR 3–4"),
        (6, "Return after deload", 60, 45, "RIR ≥ 2"),
    ],
    ids=["ordinary", "deload", "return"],
)
def test_arm_day_cites_ordinary_source_in_each_phase(engine, week, label, load, seconds, reserve):
    version = plan(engine, PRESS, ARM_HOLD, name="Arm Day", settings=ProgressionSettings(on(0), 6))
    record_arm_day(engine, version, 1, on(2))
    with engine.begin() as connection:
        sets = BASE["workout_sets"]
        connection.execute(
            sets.update().where(sets.c.workout_exercise_id == 12).values(duration_seconds=40)
        )
    record_arm_day(engine, version, 2, on(3))
    if week == 6:
        record_arm_day(engine, version, 3, on(5), deload=True)

    app = start_overview(engine, on(week), {11: "Press", 12: "Dead Hang"})
    press, hold = exercise_html(app).split('<div class="recommendation-exercise">')[1:]
    for card in (press, hold):
        assert label in card
        assert '<p class="recommendation-source">Source: 23 Nov</p>' in card
        assert ("Provisional" in card) == (week == 6)
        assert ("Log this workout to set a new baseline." in card) == (week == 6)
        assert "Restore the last supported ordinary setting" not in card
    assert f"2 × 10 reps · {load} kg" in press and reserve in press
    assert f"2 × {seconds} s · 5 kg" in hold and "RIR" not in hold
    if week == 6:
        assert "RIR ≥ 2 · Provisional" in press

    press_target = f"{load} kg · 2 × 10 reps · {reserve}"
    hold_target = f"5 kg · 2 × {seconds} s"
    status = " · Provisional" if week == 6 else ""
    note = app.code[0].value
    assert f"Target: {press_target}{status}" in note.splitlines()
    assert f"Target: {hold_target}{status}" in note.splitlines()
    assert "Source: 23 Nov" not in note
    assert "Log this workout to set a new baseline." not in note
    if week != 6:
        for target in (press_target, hold_target):
            assert f"Next target: {on(week):%d %b}: {target}." in rendered(app)


def test_timed_increase_cites_confirmation_and_ranking_dates(engine):
    version = plan(engine, ARM_HOLD, name="Arm Day")
    load = SetLoad("external", 5)
    for week, duration in enumerate((31, 34, 36, 38)):
        store_execution(
            engine,
            version,
            week + 1,
            on(week),
            rows(duration, 60, load=load, rir="timed"),
            actual=12,
        )

    app = start_overview(engine, on(4), {12: "Dead Hang"})
    card = exercise_html(app)
    assert "Add time" in card and "43 s" in card
    assert "Sources: 2 Nov, 9 Nov, 16 Nov and 23 Nov" in card


def test_missing_rir_after_plan_change_cites_blocking_session(engine):
    version = plan(engine, PRESS)
    store_execution(engine, version, 1, on(0), rows(rir=None))
    revise(engine, version, on(1), replace(PRESS, target_rir=3))

    app = start_overview(engine, on(1), {11: "Press"})
    card = exercise_html(app)
    assert "Starting loads needed" in card
    assert '<p class="recommendation-source">Source to review: 2 Nov</p>' in card
    assert "The actual reserve was not recorded for this set." in card
    assert "Plan: 2 sets, 8–12 reps; RIR: 3" in card
    assert "recommendation-set-rir" not in card and "60 kg" not in card
    assert "Choose starting loads" in [expander.label for expander in app.expander]
    assert (
        "Target: Starting loads needed. The recorded set does not demonstrate the current required reserve."
        in app.code[0].value.splitlines()
    )
    assert "Source to review" not in app.code[0].value


def test_no_recorded_source_omits_source_line(engine):
    plan(engine, PRESS)
    app = start_overview(engine, on(0), {11: "Press"})
    card = exercise_html(app)
    assert "Starting loads needed" in card
    assert "recommendation-source" not in card


@pytest.mark.parametrize(
    "options, text_expected",
    [
        ({"planned": replace(PLAN, target_rir=None)}, "does not establish a target reserve"),
        (
            {"planned": replace(PLAN, weight_increment=None)},
            "verified external-weight increment is unavailable",
        ),
    ],
)
def test_missing_data_preserves_recorded_goals_and_explains_what_blocks_increases(
    schedule_data, options, text_expected
):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data, **options)
    app = start_app(engine, plan)
    html = exercise_html(app)
    assert "Repeat result" in html
    assert "3 × 10 reps · 60 kg" in html
    assert text_expected in html
    assert "62.5 kg" not in html


def test_missing_source_rir_keeps_recorded_starting_loads_without_increasing_them(schedule_data):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data, rir=None)
    app = start_app(engine, plan)
    html = exercise_html(app)
    assert "Repeat result" in html and "3 × 10 reps · 60 kg" in html
    assert "actual reserve was not recorded" in html
    assert "Provisional" in html
    assert "62.5 kg" not in html
    assert "Choose starting loads" not in [e.label for e in app.expander]


def test_legacy_plan_has_ordinary_targets_without_a_calendar(schedule_data):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data, progression=False)
    app = start_app(engine, plan)
    assert any("Normal training" in item.value for item in app.markdown)
    assert not any(item.label == "Workout details" for item in app.expander)
    assert "62.5 kg" in exercise_html(app)


def test_automatic_working_sets_need_no_label_editor_before_recommendations(schedule_data):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data, classification=None)
    app = start_app(engine, plan)
    assert "Increase load" in exercise_html(app)
    assert "3 × 6 reps · 62.5 kg" in exercise_html(app)
    with engine.connect() as connection:
        assert connection.execute(select(classifications)).all() == []


def test_not_started_block_explains_date_and_offers_later_workouts(schedule_data):
    engine, _, source, _ = schedule_data
    plan = save_training_plan(
        engine,
        replace(
            source.draft, effective_from=START, progression=ProgressionSettings(date(2026, 6, 1), 7)
        ),
    )
    app = start_app(engine, plan)
    assert any("starts on 01 Jun 2026" in item.value for item in app.info)
    next_slot = load_scheduled_workouts(engine, plan.plan_id, date(2026, 6, 1), date(2026, 6, 1))[0]
    app.selectbox(key=f"next_workout_{plan.plan_id}").select(f"{next_slot.day_id}:2026-06-01").run()
    assert not app.exception
    assert "Starting loads needed" in exercise_html(app)
    assert "Target: Starting loads needed." in app.code[0].value
    assert "Increase load" not in exercise_html(app)


def test_confirmed_alternative_uses_own_history_step_and_resets_for_another_date(schedule_data):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data, actual_id=2)
    app = start_app(engine, plan)
    assert "Starting loads needed" in exercise_html(app)
    selector = next(item for item in app.selectbox if item.key.endswith("_exercise"))
    selector.select(2).run()
    assert not app.exception
    assert "Machine Chest Press" in exercise_html(app)
    assert "Instead of Barbell Bench Press" in exercise_html(app)
    assert "verified external-weight increment is unavailable" in exercise_html(app)
    step = next(item for item in app.number_input if "Weight step" in item.label)
    step.set_value(5.0).run()
    assert not app.exception
    assert "3 × 6 reps · 65 kg" in exercise_html(app)
    next_slot = load_scheduled_workouts(
        engine, plan.plan_id, NEXT + timedelta(days=7), NEXT + timedelta(days=7)
    )[0]
    app.selectbox(key=f"next_workout_{plan.plan_id}").select(
        f"{next_slot.day_id}:{next_slot.scheduled_date}"
    ).run()
    assert not app.exception
    assert "Instead of" not in exercise_html(app)
    assert next(item for item in app.selectbox if item.key.endswith("_exercise")).value == 1
    original = load_plan_adherence(engine, plan.plan_id, date(2026, 5, 18), date(2026, 5, 18))
    assert original.matches[0].workout_exercise_id == 300
    assert not any(
        slot.session_id
        for slot in load_scheduled_workouts(engine, plan.plan_id, NEXT, NEXT + timedelta(days=7))
    )


def test_new_session_link_invalidates_old_selection_instead_of_showing_stale_targets(schedule_data):
    engine, _, _, sessions = schedule_data
    plan = seed(schedule_data)
    app = start_app(engine, plan)
    slot = load_scheduled_workouts(engine, plan.plan_id, NEXT, NEXT)[0]
    with engine.begin() as connection:
        connection.execute(
            sessions.update().where(sessions.c.session_id == 1).values(session_date=NEXT)
        )
    assign_scheduled_session(engine, slot.day_id, NEXT, 1)
    app.run()
    assert not app.exception
    assert app.selectbox(key=f"next_workout_{plan.plan_id}").value.endswith("2026-06-01")


def test_future_plan_and_same_date_workouts_have_stable_distinct_choices(schedule_data):
    engine, _, source, _ = schedule_data
    first = date(2027, 1, 4)
    day = TrainingDay("Upper A", 0, (PLAN,))
    plan = save_training_plan(
        engine,
        replace(
            source.draft,
            effective_from=first,
            days=(day, replace(day, name="Upper B")),
            progression=ProgressionSettings(first, 7),
        ),
    )
    app = start_app(engine, plan)
    choices = app.selectbox(key=f"next_workout_{plan.plan_id}")
    assert choices.value.endswith("2027-01-04")
    assert len([option for option in choices.options if "04 Jan 2027" in option]) == 2


def test_goal_summary_preserves_unequal_sets_and_zero_rir():
    item = ExerciseRecommendation(
        1,
        1,
        1,
        NEXT,
        "increase_reps",
        (SetGoal(60.0, 10, 10, "reps"), SetGoal(60.0, 9, 9, "reps"), SetGoal(60.0, 8, 8, "reps")),
        0,
        "one_more_rep",
        "",
    )
    assert goal_summary(item) == "60 kg · 10 / 9 / 8 reps · RIR ≥ 0"
    mixed = replace(item, goals=(SetGoal(60.0, 6, 10, "reps"), SetGoal(65.0, 6, 10, "reps")))
    assert "S1: 60 kg × 6–10 reps" in goal_summary(mixed)
    assert "S2: 65 kg × 6–10 reps" in goal_summary(mixed)


@pytest.mark.parametrize("kind", ["bodyweight", "assisted_bodyweight"])
def test_card_bodyweight_targets_preserve_assistance_reps_and_reserve(kind):
    goal = SetGoal(
        5.0,
        6,
        10,
        "reps",
        load_type=kind,
        assistance_kg=20.0 if kind == "assisted_bodyweight" else None,
    )
    item = ExerciseRecommendation(
        1, 1, 1, NEXT, "maintain", (goal,) * 3, 0, "bodyweight_load_manual", ""
    )
    setting = "bodyweight + 5 kg" + (" · assistance 20 kg" if kind == "assisted_bodyweight" else "")
    text = recommendation_sets_html(item)
    assert "3 × 6–10 reps · " + setting in text
    assert text.count("RIR ≥ 0") == 1
    # Copy/export keeps the existing per-set format.
    assert "S1:" in goal_summary(item) and "S3:" in goal_summary(item)
    mixed = replace(item, goals=(goal, replace(goal, weight=10.0, minimum=8, maximum=8)))
    text = recommendation_sets_html(mixed)
    assert "Set 1" in text and "bodyweight + 5 kg" in text
    assert "Set 2" in text and "bodyweight + 10 kg" in text
    assert "8 reps" in text and text.count("RIR ≥ 0") == 1
    if kind == "assisted_bodyweight":
        different_assistance = replace(item, goals=(goal, replace(goal, assistance_kg=15.0)))
        text = recommendation_sets_html(different_assistance)
        assert "Set 1" in text and "assistance 20 kg" in text
        assert "Set 2" in text and "assistance 15 kg" in text
    timed = replace(
        item, target_rir=None, goals=(replace(goal, unit="seconds", minimum=30, maximum=30),) * 2
    )
    assert "2 × 30 s · " + setting in recommendation_sets_html(timed)
    assert "RIR" not in recommendation_sets_html(timed)


def test_card_set_rows_keep_output_order_loads_and_missing_values_distinct():
    goals = (SetGoal(60, 10, 10, "reps"), SetGoal(60, 9, 9, "reps"), SetGoal(55, 8, 8, "reps"))
    item = ExerciseRecommendation(
        1, 1, 1, NEXT, "maintain", goals, 3, "mixed_loads", "", target_rir_max=4
    )
    text = recommendation_sets_html(item)
    assert text.index("10 reps") < text.index("9 reps") < text.index("8 reps")
    assert text.count('class="recommendation-set-row"') == 3
    assert text.count("60 kg") == 2 and "55 kg" in text
    assert text.count("RIR 3–4") == 1
    unknown = replace(item, goals=(replace(goals[0], weight=0), replace(goals[0], weight=None)))
    text = recommendation_sets_html(unknown)
    assert "0 kg" in text and "choose load" in text
    assisted = replace(
        item, goals=(replace(goals[0], load_type="assisted_bodyweight", assistance_kg=None),)
    )
    assert "assistance unknown" in recommendation_sets_html(assisted)


def test_partial_preview_clears_only_the_filled_set_warning(engine):
    original = plan(engine, replace(PRESS, set_count=3))
    store_execution(engine, original, 1, on(0), (*rows(12, 10), (8, SetLoad("external", 60), 2)))
    revise(engine, original, on(1), replace(PRESS, set_count=5))

    app = start_overview(engine, on(1), {11: "Press"})
    warning = "There is no supported target for this required set."
    missing_row = 'Set {number}</span><span class="recommendation-set-quantity">Unavailable</span>'
    card = exercise_html(app)
    original_note = app.code[0].value
    for number in (4, 5):
        assert missing_row.format(number=number) in card
        assert f"Set {number}. {warning}" in card
        assert f"S{number}: Unavailable" in original_note

    next(field for field in app.number_input if field.label == "Press · Set 4 reps").set_value(9)
    next(
        field for field in app.number_input if "Set 4" in field.label and "load" in field.label
    ).set_value(55.0)
    next(button for button in app.button if button.label == "Apply to preview").click().run()

    assert not app.exception
    card = exercise_html(app)
    assert (
        'Set 4 · Manual</span><span class="recommendation-set-quantity">9 reps</span>'
        '<span class="recommendation-set-load">55 kg</span>' in card
    )
    assert f"Set 4. {warning}" not in card
    assert missing_row.format(number=5) in card
    assert f"Set 5. {warning}" in card
    assert "The prescription changed and needs a fresh baseline." in card
    assert app.code[0].value == original_note.replace(
        "S4: Unavailable", "S4: 55 kg × 9 reps (manual)"
    )


def test_partial_assisted_target_matches_copy_preview_and_clipboard(schedule_data, monkeypatch):
    engine = schedule_data[0]
    plan = seed(schedule_data, planned=replace(PLAN, set_count=2), progression=False)
    with engine.begin() as connection:
        connection.execute(actual_sets.delete().where(actual_sets.c.set_id.in_((23, 33))))
        connection.execute(
            actual_sets.update().where(actual_sets.c.set_id == 31).values(weight=0, repetitions=9)
        )
        # A present, explicitly assigned but unusable second slot does not erase
        # the supported first slot. A missing row would leave attribution unknown.
        connection.execute(actual_sets.update().where(actual_sets.c.set_id == 32).values(weight=-5))
    save_session_set_loads(engine, 3, {31: SetLoad("assisted_bodyweight", 0, 80, 20)})
    clipboard = []
    monkeypatch.setattr("ui.utils.copy_workout._COPY", lambda *, data, key: clipboard.append(data))
    app = start_app(engine, plan)
    card, note = exercise_html(app), app.code[0].value
    assert "bodyweight + 0 kg · assistance 20 kg" in card
    assert "9 reps" in card and "6–10 reps" in card and "Unavailable" in card
    assert "S1: bodyweight + 0 kg · assistance 20 kg × 9 reps · S2: Unavailable" in note
    assert "Plan: 2 sets, 6–10 reps; RIR: 2" in note
    assert note.splitlines()[-3:] == ["Assistance (kg):", "Result:", "RIR:"]
    assert clipboard == [{"text": note + "\n"}]


@pytest.mark.parametrize(
    ("omitted", "label", "guidance"),
    [
        (False, "Unavailable", "The recorded loading values are invalid."),
        (True, "Starting loads needed", "The latest relevant workout omitted this exercise."),
    ],
)
def test_unavailable_evidence_keeps_plan_separate_in_note(schedule_data, omitted, label, guidance):
    engine = schedule_data[0]
    plan = seed(schedule_data, progression=False)
    with engine.begin() as connection:
        if omitted:
            connection.execute(actual_sets.delete().where(actual_sets.c.workout_exercise_id == 300))
            connection.execute(
                actual_exercises.delete().where(actual_exercises.c.workout_exercise_id == 300)
            )
        else:
            connection.execute(
                actual_sets.update()
                .where(actual_sets.c.workout_exercise_id == 300)
                .values(weight=-5)
            )
    app = start_app(engine, plan)
    card, note = exercise_html(app), app.code[0].value
    assert label in card and guidance in card
    assert "Plan: 3 sets, 6–10 reps; RIR: 2" in note
    assert f"Target: {label}. {guidance}" in note
    assert note.splitlines()[-2:] == ["Result:", "RIR:"]
    assert any(e.label == "Choose starting loads" for e in app.expander) == omitted


def test_timed_floor_keeps_targets_and_explains_plan_minimum(schedule_data):
    engine = schedule_data[0]
    timed = replace(
        PLAN, set_count=2, target_unit="seconds", target_min=30, target_max=60, target_rir=None
    )
    plan = seed(schedule_data, planned=timed, progression=False)
    with engine.begin() as connection:
        connection.execute(actual_sets.delete().where(actual_sets.c.set_id.in_((23, 33))))
        for set_number, seconds in enumerate((20, 45), 1):
            connection.execute(
                actual_sets.update()
                .where(actual_sets.c.set_number == set_number)
                .values(repetitions=0, duration_seconds=seconds, weight=5, rir=None)
            )
        connection.execute(
            actual_sets.update().where(actual_sets.c.set_id == 21).values(duration_seconds=30)
        )
    slot = load_scheduled_workouts(engine, plan.plan_id, NEXT, NEXT)[0]
    result = load_workout_recommendations(engine, plan.plan_id, slot.day_id, NEXT, as_of=AS_OF)
    item = result.exercises[0]
    assert (item.action, item.reason_code, item.evidence_session_ids) == (
        "maintain",
        "supported_recorded_maintenance",
        (3,),
    )
    assert [(g.minimum, g.maximum, g.weight, g.unit) for g in item.goals] == [
        (20, 20, 5, "seconds"),
        (45, 45, 5, "seconds"),
    ]
    assert item.target_rir is None
    app = start_app(engine, plan)
    card, note = exercise_html(app), app.code[0].value
    assert "Set 1 · Provisional" in card and "20 s" in card
    assert "Target: S1: 5 kg × 20 s (provisional) · S2: 5 kg × 45 s" in note
    assert "Plan: 2 sets, 30–60 s" in note
    assert "RIR" not in card and "RIR" not in next(
        line for line in note.splitlines() if line.startswith("Target:")
    )


@pytest.mark.parametrize("unit", ["reps", "seconds"])
def test_deload_and_unresolved_return_do_not_authorize_ordinary_setup(schedule_data, unit):
    engine, _, source, _ = schedule_data
    planned = PLAN
    if unit == "seconds":
        planned = replace(PLAN, target_unit=unit, target_min=30, target_max=60, target_rir=None)
    plan = save_training_plan(
        engine,
        replace(
            source.draft,
            effective_from=START,
            days=(TrainingDay("Upper A", 0, (planned,)),),
            progression=ProgressionSettings(START, 7),
        ),
    )
    app = start_app(engine, plan, as_of=date(2026, 6, 15))
    card, note = exercise_html(app), app.code[0].value
    assert "No deload target available" in card
    assert "A comparable ordinary execution is needed for this deload." in card
    assert "Target: No deload target available." in note
    assert "A comparable ordinary execution is needed for this deload." in note
    assert "RIR" not in card and note.count("RIR:") == 1 and "Plan:" not in note
    assert "starting load" not in card.lower()
    assert not any(e.label == "Choose starting loads" for e in app.expander)
    after = date(2026, 6, 22)
    slot = load_scheduled_workouts(engine, plan.plan_id, after, after)[0]
    app.selectbox(key=f"next_workout_{plan.plan_id}").select(f"{slot.day_id}:{after}").run()
    assert not app.exception
    assert "Unavailable" in exercise_html(app)
    assert "Plan:" in app.code[0].value
    assert not any(e.label == "Choose starting loads" for e in app.expander)


def test_historical_analytics_has_no_duplicate_next_workout(schedule_data):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data)
    app = AppTest.from_string(
        """
import streamlit as st
from data_manager import DataManager
from ui.plan_adherence_view import PlanAdherenceView
manager = object.__new__(DataManager)
manager.engine = st.session_state["test_engine"]
PlanAdherenceView(manager=manager, exercise_names={1: "Bench Press"}, selected_month="2026-05").render()
""",
        default_timeout=30,
    )
    app.session_state["test_engine"] = engine
    app.session_state["adherence_plan"] = plan.plan_id
    app.run()
    assert not app.exception
    assert not any(item.label == "Upcoming workout" for item in app.selectbox)
    assert not any('class="recommendation-list"' in item.value for item in app.markdown)
    assert [item.value for item in app.metric] == ["2/4", "50%", "100%"]
    assert "An unlinked workout is not proof it was skipped" in app.metric[0].proto.help


def test_card_failure_does_not_raise_or_hide_rest_of_page():
    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from datetime import date
from sqlalchemy.exc import OperationalError
from ui.next_workout_view import NextWorkoutView
def fail(*args):
    raise OperationalError("schedule read", {}, Exception("unavailable"))
manager = SimpleNamespace(prepare_plan_context=lambda *args, **kwargs: fail())
version = SimpleNamespace(draft=SimpleNamespace(effective_from=date.today()))
NextWorkoutView(manager).render(1, [version])
st.caption("Historical analysis remains visible")
""")
    app.run()
    assert not app.exception
    assert any("could not be loaded" in item.value for item in app.error)
    assert any("Historical analysis remains visible" in item.value for item in app.caption)
