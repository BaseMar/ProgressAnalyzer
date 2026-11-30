"""Copied notes keep targets separate from the user's performed workout."""

from datetime import date
from types import SimpleNamespace

import pytest

from metrics.workout_template import workout_template
from models.plan_adherence import PlannedTarget, PlannedWorkout
from models.progression import (
    ExerciseRecommendation,
    SetGoal,
    TrainingBlockPhase,
    WorkoutRecommendation,
)
from models.scheduled_workout import ScheduledWorkout
from models.training_plan import PlannedExercise
from test_next_workout_view import seed, start_app
from test_plan_schedule import schedule_data as schedule_data
from ui.sidebar_upload import SidebarUpload


def note(
    goals=(),
    *,
    unit="reps",
    reason="reuse_exercise_baseline",
    actual_id=2,
    rir=2,
    rir_max=None,
    phase="normal",
):
    plan = PlannedExercise(
        1, 3, 30 if unit == "seconds" else 6, 60 if unit == "seconds" else 10, unit, target_rir=rir
    )
    upcoming = PlannedWorkout(
        ScheduledWorkout(10, 1, date(2026, 11, 9), "Upper A"), (PlannedTarget(1, plan),)
    )
    recommendation = ExerciseRecommendation(
        1,
        1,
        actual_id,
        upcoming.slot.scheduled_date,
        "maintain" if goals else "insufficient_data",
        tuple(goals),
        rir,
        reason,
        "",
        target_rir_max=rir_max,
    )
    return workout_template(
        upcoming,
        WorkoutRecommendation(TrainingBlockPhase(phase), (recommendation,)),
        {1: "Bench Press", 2: "Machine Chest Press"},
    )


@pytest.fixture
def parser(monkeypatch):
    monkeypatch.setattr("ui.sidebar_upload.st.sidebar", SimpleNamespace(warning=lambda _: None))
    return object.__new__(SidebarUpload)


def test_untouched_template_cannot_import_suggested_results(parser):
    text = note(
        [
            SetGoal(80.0, 10, 12, "reps"),
            SetGoal(70.0, 10, 12, "reps"),
            SetGoal(70.0, 10, 12, "reps"),
        ]
    )
    assert "Date: 2026-11-09" in text
    assert "1. Machine Chest Press" in text
    assert "Starting loads" in text
    assert "Time:\n" in text
    assert "Result:\nRIR:\n" in text
    assert "__" not in text
    assert parser._parse_txt(text) is None


@pytest.mark.parametrize("target_label,result_label", [("Target:", "Result:"), ("Cel:", "Wynik:")])
def test_completed_template_imports_actual_values_and_preserves_unknown_rir_positions(
    parser, target_label, result_label
):
    text = note(
        [
            SetGoal(80.0, 10, 12, "reps"),
            SetGoal(70.0, 10, 12, "reps"),
            SetGoal(70.0, 10, 12, "reps"),
        ]
    )
    text = text.replace("Result:", "Result: 8x75 / 11x65 / 10x65")
    text = text.replace("\nRIR:\n", "\nRIR: __ / 2 / 0\n")
    text = text.replace("Target:", target_label).replace("Result:", result_label)
    assert parser._parse_txt(text) == [
        {
            "name": "Machine Chest Press",
            "sets": [
                {"reps": 8, "weight": 75.0, "rir": None},
                {"reps": 11, "weight": 65.0, "rir": 2},
                {"reps": 10, "weight": 65.0, "rir": 0},
            ],
        }
    ]


@pytest.mark.parametrize("result", ["__x80 / 11x65 / __x70", "8x__ / 11x65 / __x70"])
@pytest.mark.parametrize("result_label", ["Result:", "Wynik:"])
def test_partial_note_keeps_rir_assigned_to_its_actual_set(parser, result, result_label):
    text = note(
        [
            SetGoal(80.0, 10, 12, "reps"),
            SetGoal(70.0, 10, 12, "reps"),
            SetGoal(70.0, 10, 12, "reps"),
        ]
    )
    text = text.replace("Result:", "Result: " + result)
    text = text.replace("\nRIR:\n", "\nRIR: __ / 2 / 0\n")
    text = text.replace("Result:", result_label)
    assert parser._parse_txt(text)[0]["sets"] == [{"reps": 11, "weight": 65.0, "rir": 2}]


def test_missing_recommendation_keeps_exercise_and_unknown_weight(parser):
    text = note(reason="no_history", actual_id=1)
    assert "1. Bench Press" in text
    assert "Plan: 3 sets, 6–10 reps; RIR: 2" in text
    assert "Target: Starting loads needed." in text
    assert "Result:\nRIR:\n" in text
    assert parser._parse_txt(text) is None


def test_mixed_load_conventions_and_reserve_are_formatted_per_set():
    goals = [
        SetGoal(0, 9, 9, "reps", load_type="assisted_bodyweight", assistance_kg=0),
        SetGoal(0, 8, 8, "reps", load_type="assisted_bodyweight"),
        SetGoal(10, 7, 7, "reps", load_type="external"),
        SetGoal(None, 6, 10, "reps", load_type="manual_bodyweight"),
        SetGoal(None, 30, 45, "seconds"),
    ]
    target = next(line for line in note(goals, rir=3, rir_max=4).splitlines() if "Target:" in line)
    assert target.endswith(
        "S1: bodyweight + 0 kg · assistance 0 kg × 9 reps"
        " · S2: bodyweight + 0 kg · assistance unknown × 8 reps"
        " · S3: 10 kg × 7 reps"
        " · S4: choose added weight or assistance × 6–10 reps"
        " · S5: choose load × 30–45 s · RIR 3–4"
    )


def test_assisted_note_keeps_targets_independent_from_actual_assistance_and_results(parser):
    goals = [
        SetGoal(0, 9, 9, "reps", load_type="assisted_bodyweight", assistance_kg=20),
        SetGoal(5, 8, 8, "reps", load_type="assisted_bodyweight", assistance_kg=15),
    ]
    text = note(goals, reason="incomplete_sets")
    assert "S1: bodyweight + 0 kg · assistance 20 kg × 9 reps" in text
    assert "S2: bodyweight + 5 kg · assistance 15 kg × 8 reps" in text
    assert parser._parse_txt(text) is None
    text = text.replace("Assistance (kg):\n", "Assistance (kg): 12\n")
    text = text.replace("Result:\nRIR:\n", "Result: 7x3\nRIR: 0\n")
    assert parser._parse_txt(text)[0]["sets"] == [
        {"reps": 7, "weight": 3.0, "rir": 0, "_weight_mode": "additional", "_assistance_kg": 12.0}
    ]


def test_unavailable_note_reimports_only_actual_fields(parser):
    text = note(reason="invalid_values", actual_id=1)
    assert "Plan: 3 sets, 6–10 reps; RIR: 2" in text
    assert "Target: Unavailable. Correct the recorded load or RIR in History." in text
    assert parser._parse_txt(text) is None
    text = text.replace("Result:\nRIR:\n", "Result: 8x55\nRIR: 1\n")
    assert parser._parse_txt(text)[0]["sets"] == [{"reps": 8, "weight": 55.0, "rir": 1}]


@pytest.mark.parametrize(
    ("reason", "guidance"),
    [
        ("missing_weight_step", "Set the available weight step in Plan → Progression & RIR."),
        ("deload_timed_not_supported", "Choose a lighter timed deload target manually."),
        ("history_gap", "The ordinary execution is too old to calculate a deload target."),
    ],
)
def test_unavailable_deload_note_preserves_specific_guidance(reason, guidance):
    text = note(reason=reason, actual_id=1, phase="deload")
    assert "Target: No deload target available. " + guidance in text
    assert "Plan:" not in text and text.endswith("Result:\nRIR:\n")


def test_deload_template_uses_reduced_goal_count_and_target_reserve(parser):
    text = note([SetGoal(52.5, 6, 6, "reps")] * 2, reason="scheduled_deload", rir=4)
    assert "2 × 6 reps" in text and "RIR ≥ 4" in text
    assert "Result:\n" in text
    assert "\nRIR:\n" in text
    assert parser._parse_txt(text) is None


def test_timed_template_keeps_duration_and_recorded_load_on_import(parser):
    text = note([SetGoal(5.0, 30, 60, "seconds")] * 3, unit="seconds", rir=None)
    assert "Result:\nRIR:\n" in text
    assert parser._parse_txt(text) is None
    text = text.replace(
        "Result:",
        "Result: 45s @ 5 kg / 40s @ 5 kg / 35s @ 5 kg",
    )
    assert parser._parse_txt(text)[0]["sets"] == [
        {"reps": duration, "weight": 5.0, "rir": None, "duration_seconds": duration}
        for duration in (45, 40, 35)
    ]


@pytest.mark.parametrize("label", ["Cel", "Target", "Plan"])
def test_import_ignores_target_lines_and_retains_measured_rir(parser, label):
    parsed = parser._parse_txt(f"1. Row\n{label}: 3 x 10 reps; RIR 3\n8x60 / 8x60\nRIR: ? / 1\n")
    assert parsed[0]["sets"] == [
        {"reps": 8, "weight": 60.0, "rir": None},
        {"reps": 8, "weight": 60.0, "rir": 1},
    ]


def test_copy_preview_tracks_selected_alternative_and_weight_step(schedule_data):
    engine, _, _, _ = schedule_data
    plan = seed(schedule_data, actual_id=2)
    app = start_app(engine, plan)
    assert len(app.code) == 1
    assert "1. Barbell Bench Press" in app.code[0].value
    assert "Result:\nRIR:" in app.code[0].value
    next(item for item in app.selectbox if item.key.endswith("_exercise")).select(2).run()
    next(item for item in app.number_input if "Weight step" in item.label).set_value(5.0).run()
    assert not app.exception
    assert "1. Machine Chest Press" in app.code[0].value
    assert "65 kg" in app.code[0].value
    assert "Result:\nRIR:" in app.code[0].value
    assert "1. Barbell Bench Press" not in app.code[0].value
