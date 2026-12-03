"""Compare v3 with the active service on reproducible, synthetic records."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from datetime import time, timedelta
from pathlib import Path

from db.plan_schedule import assign_scheduled_session, load_scheduled_workouts, sessions
from db.read_cache import read_scope
from db.recorded_workouts import actual_exercises, actual_sets, catalog_exercises
from db.set_classifications import classifications
from db.set_loads import insert_set_load
from db.training_plans import save_training_plan
from metrics.training_block import training_block_phase
from models.progression import LEGACY_RULES_VERSION, RULES_VERSION
from models.set_load import SetLoad
from models.training_plan import PlannedExercise, TrainingDay, TrainingPlanDraft
from scripts.baseline_fixture import AS_OF, create_fixture
from scripts.baseline_snapshot import normalized, recommendation_values
from scripts.benchmark_project import ReadOnlyProbe, database_fingerprint
from scripts.legacy_recommendations import load_legacy_workout_recommendations
from services.recommendations import (
    load_workout_recommendations,
    prepare_plan_context,
    recommend_prepared_workout,
)

_CONTEXT = frozenset(
    (
        "adapted_prescription_baseline",
        "adaptation_context_unverified",
        "adaptation_higher_range_unverified",
        "adaptation_reserve_unverified",
        "adaptation_setting_unverified",
        "unattributed_occurrence",
        "ambiguous_occurrence",
        "unknown_phase",
        "unknown_prescription",
        "no_history",
        "omission",
        "expired",
        "continuation_gap_exceeded",
        "load_setting_unverified",
        "load_setting_missing",
        "required_slot_missing",
        "new_required_set",
        "working_slot_unresolved",
        "recorded_target_reserve_unresolved",
        "provisional_maintenance",
    )
)


def _active_value(item):
    decision = item.decision
    phase = decision.phase_evidence
    return {
        "exercise": item.actual_exercise_id,
        "planned_exercise": item.planned_exercise_id,
        "action": item.action,
        "reason": item.reason_code,
        "explanation": item.reason,
        "decision_confidence": decision.primary.confidence,
        "target_confidence": decision.target_confidence,
        "source": asdict(decision.primary.evidence),
        "support": asdict(decision.primary.details),
        "phase": {
            "cycle": asdict(phase.source_cycle) if phase.source_cycle is not None else None,
            "source": asdict(phase.source) if phase.source is not None else None,
            "fresh_baseline": asdict(phase.fresh_baseline),
            "reserve_source": phase.reserve_source,
            "source_age_days": phase.source_age_days,
            "source_continuation_gap_days": phase.source_continuation_gap_days,
        }
        if phase is not None
        else None,
        "slots": [
            {
                "slot": target.slot,
                "goal": asdict(target.goal) if target.goal is not None else None,
                "reserve": asdict(target.reserve) if target.reserve is not None else None,
                "action": target.decision.action,
                "reason": target.decision.reason_code,
                "explanation": target.decision.explanation,
                "decision_confidence": target.decision.confidence,
                "status": target.status,
                "confidence": target.target_confidence,
                "source": asdict(target.decision.evidence),
                "support": asdict(target.decision.details),
                "reference_body_mass_kg": target.reference_body_mass_kg,
                "deload_dimension": target.reduction_dimension,
                "deload_fraction": str(target.relative_reduction)
                if target.relative_reduction is not None
                else None,
            }
            for target in decision.targets
        ],
        "notices": [asdict(notice) for notice in decision.notices],
        "restrictions": [asdict(restriction) for restriction in decision.restrictions],
    }


def _categories(old, active, block):
    """Suggest review categories. A tag never approves the concrete outcome."""
    categories = []
    reason = active.primary.reason_code
    slot_codes = {item.decision.reason_code for item in active.targets}
    old_action = old["action"]
    if (
        old_action == "increase_weight"
        and len(set(old["source_dates"])) == 1
        and active.primary.action != "increase_weight"
    ):
        categories.append("SD01")
    if old_action == "equalize_weight" or active.primary.action == "equalize_weight":
        categories.append("SD02")
    if old_action == "increase_reps" or active.primary.action == "increase_reps":
        categories.append("SD03")
    if old_action == "reduce_weight" or "regression" in reason:
        categories.append("SD04")
    if any("plateau" in item.code for item in active.notices) or "plateau" in reason:
        categories.append("SD05")
    if active.context.prescription.unit == "seconds":
        categories.append("SD06")
    loads = {item.goal.load_type for item in active.targets if item.goal is not None}
    if loads.intersection(("bodyweight", "assisted_bodyweight")) or any(
        goal[4] in ("bodyweight", "assisted_bodyweight") for goal in old["goals"]
    ):
        categories.append("SD07")
    if reason in _CONTEXT or slot_codes.intersection(_CONTEXT):
        categories.append("SD08")
    if (
        old["reason"] == "resume_after_deload"
        or block.phase == "deload"
        or reason == "first_ordinary_baseline"
        or reason in ("no_ordinary_source_in_cycle", "upcoming_phase_context_unverified")
        or reason.startswith(("deload_boundary_", "ordinary_source_", "ordinary_return_"))
    ):
        categories.append("SD09")
    return categories or ["unexplained"]


def selected_slots(engine, plan, as_of):
    return tuple(
        slot
        for slot in load_scheduled_workouts(engine, plan.plan_id, as_of, as_of + timedelta(days=6))
        if slot.session_id is None
    )


def _phase_slots(engine, plan, as_of):
    settings = plan.draft.progression
    if settings is None:
        return ()
    end = as_of + timedelta(weeks=settings.block_weeks + 1)
    slots = load_scheduled_workouts(engine, plan.plan_id, as_of, end)
    deload = next(
        (
            slot
            for slot in slots
            if training_block_phase(slot.scheduled_date, settings).phase == "deload"
        ),
        None,
    )
    if deload is None:
        return ()
    returning = next(
        (
            slot
            for slot in slots
            if slot.scheduled_date > deload.scheduled_date
            and training_block_phase(slot.scheduled_date, settings).phase == "normal"
        ),
        None,
    )
    return tuple(
        (label, slot)
        for label, slot in (("configured_deload", deload), ("ordinary_return", returning))
        if slot is not None and slot.session_id is None
    )


def compare_recommendations(engine, plan, *, as_of=AS_OF, label="upcoming_week"):
    scenarios = []
    upcoming = tuple((label, slot) for slot in selected_slots(engine, plan, as_of))
    for label, slot in (*upcoming, *_phase_slots(engine, plan, as_of)):
        args = (engine, plan.plan_id, slot.day_id, slot.scheduled_date)
        old = load_legacy_workout_recommendations(*args, as_of=as_of)
        active = load_workout_recommendations(*args, as_of=as_of)
        old_values = recommendation_values(old)["exercises"]
        rows = []
        for position, (before, after) in enumerate(
            zip(old_values, active.exercises, strict=True), 1
        ):
            decision = after.decision
            value = _active_value(after)
            identity_mismatches = []
            if before["planned_exercise"] != value["planned_exercise"]:
                identity_mismatches.append("planned_exercise_id")
            if before["exercise"] != value["exercise"]:
                identity_mismatches.append("actual_exercise_id")
            comparable = (
                before["action"],
                before["reason"],
                before["rir"],
                before["rir_max"],
                before["goals"],
            )
            after_goals = [
                [
                    goal.weight,
                    goal.minimum,
                    goal.maximum,
                    goal.unit,
                    goal.load_type,
                    goal.assistance_kg,
                ]
                if goal is not None
                else None
                for goal in after.required_goals
            ]
            changed = (
                bool(identity_mismatches)
                or comparable
                != (
                    after.action,
                    after.reason_code,
                    after.target_rir,
                    after.target_rir_max,
                    after_goals,
                )
                or before["source_sessions"] != after.evidence_session_ids
                or before["source_dates"] != after.evidence_dates
            )
            categories = []
            if identity_mismatches:
                # Different exercises at one position cannot establish a policy difference.
                categories = ["unexplained"]
            elif changed:
                categories = _categories(before, decision, active.block)
            rows.append(
                {
                    "planned_exercise_id": after.planned_exercise_id,
                    "actual_exercise_id": after.actual_exercise_id,
                    "position": position,
                    "legacy": before,
                    "active": value,
                    "changed": changed,
                    "identity_mismatches": identity_mismatches,
                    "review_categories": categories,
                }
            )
        scenarios.append(
            {
                "scenario": label,
                "workout": slot.name,
                "scheduled_date": slot.scheduled_date,
                "legacy_phase": old.block.phase,
                "active_phase": active.block.phase,
                "exercises": rows,
            }
        )
    return normalized(
        {
            "as_of": as_of,
            "legacy_rules": LEGACY_RULES_VERSION,
            "active_rules": RULES_VERSION,
            "category_counts": _category_counts(scenarios),
            "scenarios": scenarios,
        }
    )


def _category_counts(scenarios):
    return dict(
        Counter(
            category
            for scenario in scenarios
            for item in scenario["exercises"]
            for category in item["review_categories"]
        )
    )


def _verified_ordinary_plan(engine):
    """Keep the original fixture intact while adding controlled comparison histories."""
    external = SetLoad("external", 60)
    weighted = SetLoad("bodyweight", 5, 80)
    cases = (
        ("Single ceiling", "reps", external, ((12, 2),)),
        ("Additional reserve", "reps", external, ((10, 3),)),
        ("Persistent regression", "reps", external, ((10, 2), (10, 2), (7, 2), (7, 2))),
        ("Persistent plateau", "reps", external, ((10, 2),) * 5),
        ("Below-minimum timed hold", "seconds", external, ((20, None),)),
        ("Verified weighted bodyweight", "reps", weighted, ((12, 2),) * 2),
    )
    numbered = tuple(enumerate(cases, 101))
    with engine.begin() as conn:
        conn.execute(
            catalog_exercises.insert(),
            [{"exercise_id": eid, "exercise_name": case[0]} for eid, case in numbered],
        )
    start = AS_OF - timedelta(weeks=5)
    plan = save_training_plan(
        engine,
        TrainingPlanDraft(
            "Verified ordinary comparisons",
            start,
            (
                TrainingDay(
                    "Verified ordinary comparisons",
                    start.weekday(),
                    tuple(
                        PlannedExercise(eid, 2, 30, 60, unit, weight_increment=2.5)
                        if unit == "seconds"
                        else PlannedExercise(eid, 2, 8, 12, target_rir=2, weight_increment=2.5)
                        for eid, (_, unit, _, _) in numbered
                    ),
                ),
            ),
        ),
    )
    for offset in range(5, 0, -1):
        day = AS_OF - timedelta(weeks=offset)
        with engine.begin() as conn:
            sid = conn.execute(
                sessions.insert().values(session_date=day, start_time=time(9))
            ).inserted_primary_key[0]
            for eid, (_, unit, loading, samples) in numbered:
                if offset > len(samples):
                    continue
                quantity, rir = samples[-offset]
                occurrence = conn.execute(
                    actual_exercises.insert().values(session_id=sid, exercise_id=eid)
                ).inserted_primary_key[0]
                for ordinal in (1, 2):
                    set_id = conn.execute(
                        actual_sets.insert().values(
                            workout_exercise_id=occurrence,
                            set_number=ordinal,
                            repetitions=0 if unit == "seconds" else quantity,
                            duration_seconds=quantity if unit == "seconds" else None,
                            weight=loading.external_weight_kg,
                            rir=rir,
                        )
                    ).inserted_primary_key[0]
                    conn.execute(classifications.insert().values(set_id=set_id, is_warmup=False))
                    insert_set_load(conn, set_id, loading)
        (slot,) = load_scheduled_workouts(engine, plan.plan_id, day, day)
        assign_scheduled_session(engine, slot.day_id, day, sid)
    return plan


def compare_synthetic_fixture(engine, plan):
    report = compare_recommendations(engine, plan)
    examples = _verified_ordinary_plan(engine)
    ordinary = compare_recommendations(engine, examples, label="verified_ordinary")
    report["scenarios"].extend(ordinary["scenarios"])
    report["category_counts"] = _category_counts(report["scenarios"])
    return report


def benchmark(engine, plan, *, as_of=AS_OF):
    slot = selected_slots(engine, plan, as_of)[0]
    with ReadOnlyProbe(engine) as probe:
        before = database_fingerprint(engine)
        with read_scope():
            cold = probe.measure(
                lambda: prepare_plan_context(
                    engine, plan.plan_id, slot.scheduled_date, slot.scheduled_date, as_of=as_of
                )
            )
            context = prepare_plan_context(
                engine, plan.plan_id, slot.scheduled_date, slot.scheduled_date, as_of=as_of
            )
            prepared = context.prepare_workout(slot.day_id, slot.scheduled_date)
            first = probe.measure(lambda: recommend_prepared_workout(engine, prepared))
            warm = probe.measure(lambda: recommend_prepared_workout(engine, prepared))
        direct = probe.measure(
            lambda: load_workout_recommendations(
                engine,
                plan.plan_id,
                slot.day_id,
                slot.scheduled_date,
                as_of=as_of,
            )
        )
        if before != database_fingerprint(engine):
            raise RuntimeError("Recommendation validation changed the synthetic database")
    return {
        "exercise_count": len(prepared.upcoming.targets),
        "prepare": cold,
        "first_prepared": first,
        "warm_prepared": warm,
        "cold_direct": direct,
        "database_unchanged": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    engine, plan = create_fixture()
    try:
        payload = (
            benchmark(engine, plan) if args.benchmark else compare_synthetic_fixture(engine, plan)
        )
        text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        if args.output:
            args.output.write_text(text, encoding="utf-8")
        else:
            print(text, end="")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
