"""Historical references and manual choices must not manufacture progression evidence."""

import json
from dataclasses import replace
from datetime import date

from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from db.plan_adherence import actual_exercises, actual_sets
from db.plan_schedule import links, load_scheduled_workouts
from db.progression import load_workout_recommendations
from db.recommendation_references import load_recommendation_references
from db.starting_loads import starting_loads
from db.training_plans import save_training_plan
from metrics.overview_summary import workout_focus
from models.progression import WorkoutRecommendation
from test_next_workout_view import APP, AS_OF, NEXT, exercise_html, start_app
from test_plan_schedule import schedule_data as schedule_data
from test_recommendation_history import revised_plan_history as revised_plan_history


def snapshot(engine):
    with engine.connect() as connection:
        return tuple(connection.execute(select(table)).all() for table in (actual_sets, links))


def choose_conventions(app, convention="external"):
    choices = [item for item in app.selectbox if item.key and item.key.endswith("_convention")]
    assert choices
    for choice in choices:
        choice.select(convention)
    app.run()
    return app


def test_ambiguous_unlinked_entries_require_a_choice_without_changing_history(schedule_data):
    engine, _, source, sessions = schedule_data
    with engine.begin() as connection:
        connection.execute(
            sessions.update()
            .where(sessions.c.session_id == 2)
            .values(session_date=date(2026, 4, 27))
        )
        connection.execute(
            sessions.update()
            .where(sessions.c.session_id == 3)
            .values(session_date=date(2026, 5, 26))
        )
        for sid in (2, 3):
            for occurrence in (0, 1):
                we_id = sid * 100 + occurrence
                connection.execute(
                    actual_exercises.insert().values(
                        workout_exercise_id=we_id, session_id=sid, exercise_id=1
                    )
                )
                connection.execute(
                    actual_sets.insert().values(
                        workout_exercise_id=we_id, set_number=1, weight=90.0, repetitions=8, rir=1
                    )
                )
    before = snapshot(engine)
    references = load_recommendation_references(engine, {1}, as_of=AS_OF)
    assert len(references[1]) == 2
    assert {r["session_id"] for r in references[1]} == {2}
    assert all(r["date"] == date(2026, 4, 27) and r["workout"] is None for r in references[1])
    # Separate entries of the same exercise must not silently become one baseline.
    plan = seed_without_records(engine, source)
    app = start_app(engine, plan)
    html = exercise_html(app)
    assert "90 kg" not in html
    assert "Based on:" not in html and "27 Apr 2026" not in html
    assert "Unavailable" in html
    assert "RIR ≥ 2" not in html
    assert not [n for n in app.number_input if n.key.startswith("manual_start_")]
    assert snapshot(engine) == before
    slot = load_scheduled_workouts(engine, plan.plan_id, NEXT, NEXT)[0]
    result = load_workout_recommendations(engine, plan.plan_id, slot.day_id, NEXT, as_of=AS_OF)
    assert result.exercises[0].reason_code == "ambiguous_occurrence"
    assert not result.exercises[0].goals


def seed_without_records(engine, source):
    from models.training_plan import ProgressionSettings, TrainingDay
    from test_progression import PLAN

    return save_training_plan(
        engine,
        replace(
            source.draft,
            effective_from=date(2026, 5, 4),
            days=(TrainingDay("Upper A", 0, (PLAN,)),),
            progression=ProgressionSettings(date(2026, 5, 4), 7),
        ),
    )


def test_manual_fallback_without_history_saves_across_dates_and_browser_sessions(schedule_data):
    engine, _, source, _ = schedule_data
    revised = seed_without_records(engine, source)
    before = snapshot(engine)
    app = start_app(engine, revised)
    assert "Starting loads needed" in exercise_html(app)
    assert "Plan: 3 sets, 6–10 reps; RIR: 2" in app.code[0].value
    assert "Target: Starting loads needed." in app.code[0].value
    choose_conventions(app)
    inputs = [n for n in app.number_input if n.key.startswith("manual_start_")]
    assert len(inputs) == 3 and all(n.value is None for n in inputs)
    for field in inputs:
        field.set_value(55.0)
    app.run()
    assert not app.exception
    assert "Starting loads selected" in exercise_html(app)
    assert "3 × 6–10 reps · 55 kg" in exercise_html(app)
    assert "RIR ≥ 2" in exercise_html(app)
    template = app.code[0].value
    assert "Target: 55 kg · 3 × 6–10 reps · RIR ≥ 2" in template
    assert "Plan: 3 sets, 6–10 reps; RIR: 2" in template
    assert "Manual" in template
    assert "Result:\nRIR:" in template
    assert "__" not in template
    assert "Choose starting loads" not in [expander.label for expander in app.expander]
    assert not [n for n in app.number_input if n.key.startswith("manual_start_")]
    assert snapshot(engine) == before
    slot = load_scheduled_workouts(engine, revised.plan_id, NEXT, NEXT)[0]
    original = load_workout_recommendations(engine, revised.plan_id, slot.day_id, NEXT, as_of=AS_OF)
    assert original.exercises[0].reason_code == "no_history" and not original.exercises[0].goals
    other = load_scheduled_workouts(engine, revised.plan_id, date(2026, 6, 1), date(2026, 6, 1))[0]
    app.selectbox(key=f"next_workout_{revised.plan_id}").select(
        f"{other.day_id}:{other.scheduled_date}"
    ).run()
    assert not [n for n in app.number_input if n.key.startswith("manual_start_")]
    assert "55 kg" in exercise_html(app)
    fresh = start_app(engine, revised)
    assert not [n for n in fresh.number_input if n.key.startswith("manual_start_")]
    assert "Saved starting loads" in exercise_html(fresh)
    fresh.toggle[0].set_value(True).run()
    assert [n.value for n in fresh.number_input if n.key.startswith("manual_start_")] == [
        55.0,
        55.0,
        55.0,
    ]
    next(n for n in fresh.number_input if n.key.startswith("manual_start_")).set_value(50.0).run()
    app.toggle[0].set_value(True).run()
    assert [n.value for n in app.number_input if n.key.startswith("manual_start_")] == [
        50.0,
        55.0,
        55.0,
    ]
    app.toggle[0].set_value(False).run()
    assert not [n for n in app.number_input if n.key.startswith("manual_start_")]
    assert not [
        e for e in app.expander if e.label in ("Choose starting loads", "Edit starting loads")
    ]
    app.toggle[0].set_value(True).run()
    assert [n.value for n in app.number_input if n.key.startswith("manual_start_")] == [
        50.0,
        55.0,
        55.0,
    ]


def test_manual_start_readiness_does_not_count_an_unselected_start():
    from models.progression import ExerciseRecommendation, SetGoal, TrainingBlockPhase

    item = ExerciseRecommendation(1, 1, 1, NEXT, "insufficient_data", (), 2, "manual_start", "")
    phase = TrainingBlockPhase("normal")
    assert workout_focus(WorkoutRecommendation(phase, (item,))).available == 0
    selected = replace(
        item, goals=(SetGoal(55.0, 6, 10, "reps"),) * 3, reason_code="manual_start_selected"
    )
    focus = workout_focus(WorkoutRecommendation(phase, (selected,)))
    assert focus.available == 1 and not focus.gaps


def test_editing_saved_start_requires_new_values_after_convention_change(schedule_data):
    engine, _, source, _ = schedule_data
    plan = seed_without_records(engine, source)
    app = AppTest.from_string(
        APP.replace(
            "NextWorkoutView(manager,",
            'st.session_state["accepted_preview"] = NextWorkoutView(manager,',
        ),
        default_timeout=30,
    )
    app.session_state["test_engine"] = engine
    app.session_state["plan_id"] = plan.plan_id
    app.session_state["as_of"] = AS_OF

    def saved_row():
        with engine.connect() as connection:
            return connection.execute(select(starting_loads)).one()

    def preview_loads():
        assert not app.exception
        goals = app.session_state["accepted_preview"].recommendation.exercises[0].required_goals
        return [(goal.load_type, goal.weight) for goal in goals]

    choose_conventions(app.run())
    for field in app.number_input:
        field.set_value(40.0)
    app.run()
    original = saved_row()
    assert preview_loads() == [("external", 40.0)] * 3

    app.toggle[0].set_value(True).run()
    choose_conventions(app, "bodyweight")
    assert saved_row() == original
    assert preview_loads() == [("external", 40.0)] * 3
    assert [field.value for field in app.number_input] == [None] * 3

    app.run()
    assert saved_row() == original
    assert preview_loads() == [("external", 40.0)] * 3
    assert [field.value for field in app.number_input] == [None] * 3

    added_weights = (0.0, 5.0, 10.0)
    for field, weight in zip(app.number_input, added_weights, strict=True):
        field.set_value(weight)
    app.run()
    updated = saved_row()
    assert updated.context_key == original.context_key
    assert json.loads(updated.loads_json) == [
        {"load_type": "bodyweight", "weight": weight, "assistance_kg": None}
        for weight in added_weights
    ]
    assert preview_loads() == [("bodyweight", weight) for weight in added_weights]
    app.run()
    assert saved_row() == updated
    assert preview_loads() == [("bodyweight", weight) for weight in added_weights]


def test_bodyweight_manual_choice_does_not_reinterpret_legacy_kilograms(revised_plan_history):
    from db.training_plans import load_training_plan_versions

    dm, plan, next_day, _, _, names = revised_plan_history
    app = AppTest.from_string(
        """
import streamlit as st
from ui.next_workout_view import NextWorkoutView
NextWorkoutView(st.session_state['manager'],st.session_state['names']).render(
    st.session_state['plan_id'],st.session_state['versions'])
""",
        default_timeout=30,
    )
    app.session_state["manager"] = dm
    app.session_state["names"] = names
    app.session_state["plan_id"] = plan.plan_id
    app.session_state["versions"] = load_training_plan_versions(dm.engine, plan.plan_id)
    app.run()
    slot = next(
        s
        for s in dm.load_scheduled_workouts(plan.plan_id, next_day, next_day)
        if s.name == "Upper A"
    )
    app.selectbox(key=f"next_workout_{plan.plan_id}").select(f"{slot.day_id}:{next_day}").run()
    assert not [n for n in app.number_input if "Pull-Up" in n.label]
    assert not app.exception
    assert "Pull-Up" in exercise_html(app)
    assert "bodyweight + 0 kg" not in exercise_html(app)
    assert "90.3 kg" not in exercise_html(app)


def test_saved_start_is_replaced_by_actual_training_history(schedule_data):
    from db.plan_schedule import assign_scheduled_session
    from db.set_loads import insert_set_load
    from models.set_load import SetLoad

    engine, _, source, sessions = schedule_data
    plan = seed_without_records(engine, source)
    app = choose_conventions(start_app(engine, plan))
    for field in app.number_input:
        if field.key.startswith("manual_start_"):
            field.set_value(55.0)
    app.run()
    assert "Saved starting loads" in exercise_html(app)
    with engine.begin() as connection:
        connection.execute(
            sessions.update()
            .where(sessions.c.session_id == 2)
            .values(session_date=date(2026, 5, 18))
        )
        connection.execute(
            actual_exercises.insert().values(workout_exercise_id=200, session_id=2, exercise_id=1)
        )
        connection.execute(
            actual_sets.insert(),
            [
                dict(
                    set_id=200 + n,
                    workout_exercise_id=200,
                    set_number=n,
                    weight=60.0,
                    repetitions=10,
                    rir=2,
                )
                for n in (1, 2, 3)
            ],
        )
        for n in (1, 2, 3):
            insert_set_load(connection, 200 + n, SetLoad("external", 60))
    slot = load_scheduled_workouts(engine, plan.plan_id, date(2026, 5, 18), date(2026, 5, 18))[0]
    assign_scheduled_session(engine, slot.day_id, slot.scheduled_date, 2)
    app.run()
    assert not app.exception
    assert "Repeat result" in exercise_html(app)
    assert "60 kg" in exercise_html(app)
    assert "Saved starting loads" not in exercise_html(app)
    assert not [n for n in app.number_input if n.key.startswith("manual_start_")]


def test_setup_stays_until_every_exercise_is_saved_then_hides(schedule_data):
    from models.training_plan import ProgressionSettings, TrainingDay
    from test_progression import PLAN

    engine, _, source, _ = schedule_data
    plan = save_training_plan(
        engine,
        replace(
            source.draft,
            effective_from=date(2026, 5, 4),
            days=(TrainingDay("Upper A", 0, (PLAN, PLAN)),),
            progression=ProgressionSettings(date(2026, 5, 4), 7),
        ),
    )
    app = choose_conventions(start_app(engine, plan))
    inputs = [n for n in app.number_input if n.key.startswith("manual_start_")]
    assert len(inputs) == 6
    for field in inputs[:3]:
        field.set_value(55.0)
    app.run()
    assert "Choose starting loads" in [e.label for e in app.expander]
    assert [n.value for n in app.number_input if n.key.startswith("manual_start_")] == [
        55.0,
        55.0,
        55.0,
        None,
        None,
        None,
    ]
    for field in list(app.number_input)[3:]:
        field.set_value(50.0)
    app.run()
    assert not app.exception
    assert "Choose starting loads" not in [e.label for e in app.expander]
    assert not [n for n in app.number_input if n.key.startswith("manual_start_")]
    assert exercise_html(app).count("Saved starting loads") == 2
    app.run()
    assert not app.exception
    assert "Choose starting loads" not in [e.label for e in app.expander]
    assert "55 kg" in exercise_html(app) and "50 kg" in exercise_html(app)
    app.toggle[0].set_value(True).run()
    assert [n.value for n in app.number_input if n.key.startswith("manual_start_")] == [
        55.0,
        55.0,
        55.0,
        50.0,
        50.0,
        50.0,
    ]


def test_missing_storage_keeps_preview_available_and_explains_unsaved_choices(schedule_data):
    from db.starting_loads import starting_loads

    engine, _, source, _ = schedule_data
    with engine.begin() as connection:
        starting_loads.drop(connection)
    plan = seed_without_records(engine, source)
    app = start_app(engine, plan)
    assert any("saving is unavailable" in warning.value for warning in app.warning)
    choose_conventions(app, "bodyweight")
    for field in app.number_input:
        if field.key.startswith("manual_start_"):
            field.set_value(0.0)
    app.run()
    assert not app.exception
    assert "Starting loads selected" in exercise_html(app)
    assert "bodyweight + 0 kg" in exercise_html(app)
    assert "Saved starting loads" not in exercise_html(app)
