"""Semantic comparisons retain exercise identity even when targets agree."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from models.progression import (
    ExerciseRecommendation,
    SetGoal,
    TrainingBlockPhase,
    WorkoutRecommendation,
)
from models.progression_vnext.context import (
    ExercisePosition,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
    UpcomingContext,
)
from models.progression_vnext.recommendation import (
    Action,
    Confidence,
    Decision,
    ExerciseDecision,
    SetTarget,
    TargetStatus,
)
from models.scheduled_workout import ScheduledWorkout
from scripts import compare_recommendations as comparison
from scripts.baseline_fixture import AS_OF


def workout(identities):
    decision = Decision(
        Action.MAINTAIN, "supported_recorded_maintenance", "Maintain.", Confidence.HIGH
    )
    target = SetTarget(
        1,
        decision,
        TargetStatus.ESTABLISHED,
        Confidence.HIGH,
        SetGoal(40, 45, 45, "seconds", "external"),
    )
    items = tuple(
        ExerciseRecommendation(
            position,
            planned,
            actual,
            AS_OF,
            "maintain",
            (),
            None,
            decision.reason_code,
            decision.explanation,
            decision=ExerciseDecision(
                UpcomingContext(
                    actual,
                    planned,
                    ExercisePosition(plan_exercise_id=position, exercise_position=position),
                    Prescription(1, 30, 60, MeasurementUnit.SECONDS),
                    ScheduledPhase.UNCONFIGURED,
                    AS_OF,
                    AS_OF,
                ),
                decision,
                (target,),
            ),
        )
        for position, (planned, actual) in enumerate(identities, 1)
    )
    return WorkoutRecommendation(TrainingBlockPhase("unconfigured"), items)


@pytest.mark.parametrize(
    ("legacy_ids", "active_ids", "mismatches"),
    [
        pytest.param(((1, 9),), ((2, 9),), [["planned_exercise_id"]], id="planned-only"),
        pytest.param(((1, 9),), ((1, 8),), [["actual_exercise_id"]], id="actual-only"),
        pytest.param(
            ((1, 9), (2, 8)),
            ((2, 8), (1, 9)),
            [["planned_exercise_id", "actual_exercise_id"]] * 2,
            id="swapped-positions",
        ),
        pytest.param(((1, 9), (2, 8)), ((1, 9), (2, 8)), [[], []], id="unchanged"),
    ],
)
def test_identity_changes_are_reported_by_workout_position(
    monkeypatch, legacy_ids, active_ids, mismatches
):
    slot = ScheduledWorkout(1, 1, AS_OF, "Identical timed targets")
    plan = SimpleNamespace(plan_id=1, draft=SimpleNamespace(progression=None))
    legacy = workout(legacy_ids)
    legacy = replace(
        legacy, exercises=tuple(replace(item, decision=None) for item in legacy.exercises)
    )
    active = workout(active_ids)
    monkeypatch.setattr(comparison, "selected_slots", lambda *_: (slot,))
    monkeypatch.setattr(comparison, "load_legacy_workout_recommendations", lambda *_, **__: legacy)
    monkeypatch.setattr(comparison, "load_workout_recommendations", lambda *_, **__: active)

    (scenario,) = comparison.compare_recommendations(None, plan)["scenarios"]
    rows = scenario["exercises"]
    assert [item["changed"] for item in rows] == [bool(fields) for fields in mismatches]
    assert [item["position"] for item in rows] == list(range(1, len(rows) + 1))
    assert [item["identity_mismatches"] for item in rows] == mismatches
    assert [
        (item["legacy"]["planned_exercise"], item["legacy"]["exercise"]) for item in rows
    ] == list(legacy_ids)
    assert [
        (item["active"]["planned_exercise"], item["active"]["exercise"]) for item in rows
    ] == list(active_ids)
    assert [item["review_categories"] for item in rows] == [
        ["unexplained"] if fields else [] for fields in mismatches
    ]
