"""Construct evidence and results without running vNext recommendation rules."""

from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime, time

import pytest

from models.progression import (
    LEGACY_RULES_VERSION,
    RULES_VERSION,
    ExerciseRecommendation,
    ProgressionPolicy,
    SetGoal,
    TrainingBlockPhase,
    WorkoutRecommendation,
)
from models.progression import DeloadPolicy as DeployedDeloadPolicy
from models.progression_vnext.assessment import (
    ExerciseAssessment,
    Plateau,
    ProgressionPath,
    Regression,
    Restriction,
    RestrictionScope,
    SetAssessment,
    Trend,
)
from models.progression_vnext.context import (
    EquipmentCapabilities,
    ExercisePosition,
    HistoricalContext,
    HistoricalPhase,
    LoadProgrammingIntent,
    MeasurementUnit,
    Prescription,
    ScheduledPhase,
    UpcomingContext,
)
from models.progression_vnext.evidence import (
    Attribution,
    EvidenceClass,
    EvidenceRefs,
    ExecutionCompleteness,
    ExecutionEvidence,
    ExecutionSource,
    ExerciseOmission,
    RecordedExecution,
    RecordedLoad,
    RecordedSet,
    SetEvidence,
    SetSource,
    WorkingSlot,
)
from models.progression_vnext.policy import VNextPolicy
from models.progression_vnext.recommendation import (
    Action,
    Confidence,
    Decision,
    ExerciseDecision,
    Notice,
    ReserveBand,
    SetTarget,
    TargetStatus,
)
from models.set_interpretation import SetInterpretation
from models.set_load import SetLoad

PERFORMED = date(2026, 11, 20)
AS_OF = date(2026, 12, 1)
UPCOMING_DATE = date(2026, 12, 2)


@pytest.fixture
def upcoming():
    return UpcomingContext(
        18,
        12,
        ExercisePosition(1, datetime(2026, 7, 1), 3, 5, 2, 9, 2, "press", (4,)),
        Prescription(3, 6, 8, target_rir=2),
        ScheduledPhase.NORMAL,
        AS_OF,
        UPCOMING_DATE,
    )


@pytest.fixture
def recorded_set():
    execution = ExecutionSource(100, PERFORMED, 18, 30, time(18, 30))
    source = SetSource(execution, set_id=222, recorded_ordinal=3)
    return RecordedSet(source, repetitions=9, rir=0, is_warmup=False, load=SetLoad("external", 60))


@pytest.fixture
def set_evidence(recorded_set):
    return SetEvidence(
        recorded_set,
        SetInterpretation("working", "explicit", "user marked"),
        EvidenceClass.COMPARABLE,
        WorkingSlot(Attribution.CONFIRMED, 2),
    )


@pytest.mark.parametrize("phase", list(HistoricalPhase))
def test_source_and_upcoming_prescriptions_are_independent(upcoming, recorded_set, phase):
    context = HistoricalContext(
        phase,
        planned_exercise_id=12,
        position=replace(upcoming.position, version_id=2, preceding_exercise_ids=()),
        prescription=Prescription(2, 8, 12, target_rir=0),
        scheduled_date=PERFORMED,
    )
    execution = RecordedExecution(
        recorded_set.source.execution, (recorded_set,), context, Attribution.CONFIRMED
    )
    assert execution.context.phase is phase
    assert execution.source.actual_exercise_id == upcoming.actual_exercise_id
    assert execution.context.planned_exercise_id == upcoming.planned_exercise_id
    assert execution.context.position.version_id != upcoming.position.version_id
    assert execution.context.prescription != upcoming.prescription
    assert execution.context.prescription.target_rir == 0
    assert execution.context.position.preceding_exercise_ids == ()
    assert HistoricalContext().prescription is None
    assert replace(upcoming, phase=ScheduledPhase.NOT_STARTED).phase is ScheduledPhase.NOT_STARTED
    with pytest.raises(ValueError, match="historical phase"):
        replace(context, phase=ScheduledPhase.NOT_STARTED)


def test_context_preserves_lineage_and_unknown_order(upcoming):
    position = upcoming.position
    assert position != replace(position, history_key="another-position")
    assert ExercisePosition().preceding_exercise_ids is None
    assert ExercisePosition() != ExercisePosition(preceding_exercise_ids=())
    with pytest.raises(ValueError, match="tuple"):
        replace(position, preceding_exercise_ids=[4])
    with pytest.raises(ValueError, match="analysis date"):
        replace(upcoming, scheduled_date=PERFORMED)
    with pytest.raises(ValueError, match="timed prescription"):
        Prescription(3, 20, 30, MeasurementUnit.SECONDS, target_rir=0)


def test_set_identity_is_not_slot_attribution(recorded_set, set_evidence):
    assert recorded_set.source.set_id == 222
    assert recorded_set.source.recorded_ordinal == 3
    assert set_evidence.slot.number == 2
    assert set_evidence.observation.source.execution.occurrence_id == 30
    ambiguous = replace(
        set_evidence,
        slot=WorkingSlot(Attribution.AMBIGUOUS),
        classification=EvidenceClass.REFERENCE_ONLY,
    )
    assert ambiguous.slot.number is None
    assert ambiguous.observation.source == recorded_set.source
    with pytest.raises(ValueError, match="attribution"):
        WorkingSlot(Attribution.AMBIGUOUS, 3)
    with pytest.raises(ValueError, match="traceable"):
        replace(set_evidence, slot=WorkingSlot())
    ordinal_only = replace(recorded_set, source=replace(recorded_set.source, set_id=None))
    assert replace(set_evidence, observation=ordinal_only).observation.source.recorded_ordinal == 3


def test_incomplete_execution_preserves_an_independently_attributed_set(set_evidence):
    raw = set_evidence.observation
    event = RecordedExecution(
        raw.source.execution, (raw,), HistoricalContext(HistoricalPhase.NORMAL)
    )
    evidence = ExecutionEvidence(
        event,
        EvidenceClass.COMPARABLE,
        ExecutionCompleteness.INCOMPLETE,
        (set_evidence,),
        missing_slots=(1, 3),
    )
    assert evidence.sets[0].classification is EvidenceClass.COMPARABLE
    assert evidence.missing_slots == (1, 3)
    assert len(evidence.event.sets) == 1
    assert evidence == replace(evidence)
    assert hash(evidence) == hash(replace(evidence))
    with pytest.raises(ValueError, match="cannot also be missing"):
        replace(evidence, missing_slots=(2,))
    with pytest.raises(ValueError, match="Missing slots must be distinct"):
        replace(evidence, missing_slots=(1, 1))
    with pytest.raises(ValueError, match="Established working slots must be distinct"):
        replace(evidence, sets=(set_evidence, set_evidence))
    with pytest.raises(ValueError, match="tuple"):
        replace(event, sets=[raw])
    with pytest.raises(FrozenInstanceError):
        evidence.event.sets[0].source.execution.session_id = 101


def test_omission_is_an_event_with_no_performed_sets():
    source = ExecutionSource(101, PERFORMED)
    omission = ExerciseOmission(source, HistoricalContext(planned_exercise_id=12))
    evidence = ExecutionEvidence(
        omission, EvidenceClass.EXCLUDED, ExecutionCompleteness.INCOMPLETE, missing_slots=(1, 2)
    )
    assert evidence.event.source.actual_exercise_id is None
    assert evidence.sets == ()
    assert evidence.missing_slots == (1, 2)
    assert EvidenceRefs(executions=(source,)).sets == ()
    with pytest.raises(ValueError, match="omission"):
        replace(evidence, classification=EvidenceClass.COMPARABLE)


def test_legacy_and_invalid_observations_are_retained_without_fabrication(recorded_set):
    zero = RecordedLoad("legacy", weight_kg=0.0)
    assert zero != RecordedLoad("legacy")
    assert zero.body_mass_kg is None and zero.assistance_kg is None
    assert recorded_set.rir == 0 and replace(recorded_set, rir=None).rir is None
    invalid = replace(
        recorded_set, repetitions=-1, rir=True, load=RecordedLoad("legacy", weight_kg="invalid")
    )
    assessed = SetEvidence(
        invalid, SetInterpretation("invalid", "explicit", "invalid value"), EvidenceClass.EXCLUDED
    )
    execution = RecordedExecution(invalid.source.execution, (invalid,))
    excluded = ExecutionEvidence(
        execution, EvidenceClass.EXCLUDED, sets=(assessed,), reason_code="invalid"
    )
    assert excluded.event.sets[0].repetitions == -1
    assert excluded.event.sets[0].rir is True
    assert excluded.sets[0].observation.load.weight_kg == "invalid"
    assert execution.context.phase is HistoricalPhase.UNKNOWN
    with pytest.raises(ValueError, match="unknown-phase|Unknown-phase"):
        replace(excluded, classification=EvidenceClass.COMPARABLE)
    with pytest.raises(ValueError, match="immutable recorded scalar"):
        replace(invalid, repetitions=[10])


def test_verified_load_snapshot_and_equipment_capabilities_are_separate_values():
    load = SetLoad("assisted_bodyweight", 0, 80, 40)
    assert load.total_load_kg == 40
    assert replace(load, body_mass_kg=None).total_load_kg is None
    capabilities = EquipmentCapabilities(
        weight_increment_kg=2.5,
        available_weights_kg=frozenset({0.0, 2.5}),
    )
    assert capabilities.assistance_increment_kg is None
    assert capabilities.available_assistance_kg is None
    assert capabilities.programming_intent is LoadProgrammingIntent.UNKNOWN
    assisted = replace(
        capabilities,
        assistance_increment_kg=5,
        available_assistance_kg=frozenset({0.0, 5.0}),
        programming_intent=LoadProgrammingIntent.INCIDENTAL,
    )
    assert assisted.assistance_increment_kg != assisted.weight_increment_kg
    assert 0 in assisted.available_assistance_kg
    deliberate = replace(assisted, programming_intent=LoadProgrammingIntent.DELIBERATE_MIXED)
    assert deliberate != assisted
    assert replace(assisted, available_assistance_kg=frozenset()) != replace(
        assisted, available_assistance_kg=None
    )
    assert hash(assisted) == hash(replace(assisted))


@pytest.mark.parametrize(
    "fields",
    [
        {"weight_increment_kg": 0},
        {"assistance_increment_kg": True},
        {"available_weights_kg": frozenset({float("inf")})},
        {"available_assistance_kg": frozenset({-1})},
        {"available_weights_kg": frozenset({float("nan")})},
        {"available_assistance_kg": {0, 5}},
        {"programming_intent": "incidental"},
    ],
)
def test_equipment_rejects_invalid_or_mutable_capabilities(fields):
    with pytest.raises(ValueError):
        EquipmentCapabilities(**fields)


def test_assessments_can_retain_independent_signals_and_scope(set_evidence):
    raw = replace(set_evidence.observation, rir=3)
    set_evidence = replace(set_evidence, observation=raw)
    current = raw.source.execution
    earlier = replace(raw.source, execution=replace(current, session_id=98), set_id=200)
    baseline = EvidenceRefs(sets=(earlier,))
    window = EvidenceRefs(sets=(earlier, raw.source))
    set_stop = Restriction("load_unconfirmed", RestrictionScope.SET, window, working_slot=2)
    exercise_notice = Restriction(
        "common_load_requires_complete_execution",
        RestrictionScope.EXERCISE,
        EvidenceRefs((current,)),
    )
    signals = SetAssessment(
        set_evidence,
        baseline,
        window,
        rir_delta=1,
        estimated_capacity=12,
        trend=Trend.STABLE,
        regression=Regression.NONE,
        plateau=Plateau.POSSIBLE,
        at_ceiling=False,
        minimum_failure=False,
        restrictions=(set_stop,),
        eligible_paths=frozenset({ProgressionPath.REPS}),
    )
    event = RecordedExecution(current, (raw,), HistoricalContext(HistoricalPhase.NORMAL))
    evidence = ExecutionEvidence(event, EvidenceClass.COMPARABLE, sets=(set_evidence,))
    assessment = ExerciseAssessment(
        evidence, (signals,), baseline, window, Plateau.NONE, (exercise_notice,)
    )
    assert assessment.sets[0].baseline != assessment.sets[0].window
    assert signals.regression is Regression.NONE and signals.plateau is Plateau.POSSIBLE
    assert signals.trend is Trend.STABLE and signals.minimum_failure is False
    assert replace(signals, trend=Trend.AMBIGUOUS, plateau=Plateau.UNKNOWN).trend is Trend.AMBIGUOUS
    assert signals.restrictions[0].scope is RestrictionScope.SET
    assert assessment.restrictions[0].scope is RestrictionScope.EXERCISE
    assert signals.eligible_paths == frozenset({ProgressionPath.REPS})
    assert {item.value for item in Regression} == {
        "unknown",
        "none",
        "temporary",
        "persistent",
        "severe",
    }
    with pytest.raises(ValueError, match="immutable"):
        replace(signals, eligible_paths={ProgressionPath.REPS})
    with pytest.raises(ValueError, match="timed assessment"):
        replace(signals, duration_seconds=20)


def test_logical_actions_are_available_without_condition_calculation():
    assert {action.value for action in Action} == {
        "increase_reps",
        "increase_time",
        "increase_weight",
        "reduce_weight",
        "reduce_assistance",
        "increase_assistance",
        "equalize_weight",
        "maintain",
        "deload",
        "establish_baseline",
        "manual_review",
        "insufficient_data",
    }
    assert all(
        Decision(action, "reason", "Explanation.", Confidence.HIGH).action is action
        for action in Action
    )


def test_result_separates_sources_statuses_and_confidences(upcoming, recorded_set):
    evidence = EvidenceRefs(sets=(recorded_set.source,))
    older = EvidenceRefs(sets=(replace(recorded_set.source, set_id=220),))
    primary = Decision(
        Action.MANUAL_REVIEW, "review", "Review the evidence.", Confidence.HIGH, evidence
    )
    keep = Decision(Action.MAINTAIN, "maintain", "Keep the target.", Confidence.HIGH, evidence)
    fallback = replace(keep, reason_code="older", evidence=older)
    targets = (
        SetTarget(
            1,
            keep,
            TargetStatus.ESTABLISHED,
            Confidence.HIGH,
            SetGoal(60, 7, 8, "reps"),
            ReserveBand(3, 4),
        ),
        SetTarget(2, fallback, TargetStatus.PROVISIONAL, Confidence.LOW, SetGoal(0, 6, 8, "reps")),
        SetTarget(3, primary, TargetStatus.MANUAL, Confidence.LOW),
    )
    notice = Notice("history", "An older result remains visible.", older)
    result = ExerciseDecision(upcoming, primary, targets, notices=(notice,))
    assert result.primary.confidence is Confidence.HIGH
    assert result.target_confidence is Confidence.LOW
    assert result.targets[2].goal is None
    assert result.targets[1].goal.weight == 0
    assert result.targets[1].decision.evidence == result.notices[0].evidence == older
    assert result.primary.evidence == evidence
    assert result.policy.policy_id == "history-driven-vnext"
    assert result == replace(result) and hash(result) == hash(replace(result))
    with pytest.raises(ValueError, match="slot order"):
        replace(result, targets=targets[:2])
    with pytest.raises(ValueError, match="tuple"):
        replace(result, targets=list(targets))


def test_targets_validate_availability_units_and_conditional_confidence(upcoming):
    decision = Decision(Action.ESTABLISH_BASELINE, "start", "Choose a setting.", Confidence.MEDIUM)
    manual = SetTarget(
        1, decision, TargetStatus.MANUAL, Confidence.LOW, SetGoal(None, 6, 8, "reps")
    )
    assert manual.goal.weight is None
    with pytest.raises(ValueError, match="Manual / Low"):
        replace(manual, status=TargetStatus.PROVISIONAL)
    with pytest.raises(ValueError, match="Low target confidence"):
        replace(manual, target_confidence=Confidence.HIGH)
    with pytest.raises(ValueError, match="timed target"):
        replace(manual, goal=SetGoal(0, 20, 25, "seconds"), reserve=ReserveBand(0))
    conditional = SetTarget(
        1,
        decision,
        TargetStatus.ESTABLISHED,
        Confidence.MEDIUM,
        SetGoal(0, 6, 8, "reps", "assisted_bodyweight", 20),
        reference_body_mass_kg=80,
    )
    with pytest.raises(ValueError, match="at most Medium"):
        replace(conditional, target_confidence=Confidence.HIGH)
    one_set = replace(upcoming, prescription=replace(upcoming.prescription, set_count=1))
    assert (
        ExerciseDecision(one_set, decision, (conditional,)).target_confidence is Confidence.MEDIUM
    )


def test_timed_result_preserves_unit_and_weight_zero(upcoming, recorded_set):
    duration = replace(recorded_set, repetitions=None, rir=None, duration_seconds=30)
    evidence = SetEvidence(
        duration,
        SetInterpretation("timed", "duration", "recorded duration"),
        EvidenceClass.COMPARABLE,
        WorkingSlot(Attribution.UNAMBIGUOUS, 1),
    )
    assessment = SetAssessment(evidence, duration_seconds=30, minimum_failure=False)
    assert assessment.rir_delta is None
    timed = replace(upcoming, prescription=Prescription(1, 20, 40, MeasurementUnit.SECONDS))
    decision = Decision(Action.MAINTAIN, "maintain", "Keep this duration.", Confidence.HIGH)
    target = SetTarget(
        1, decision, TargetStatus.ESTABLISHED, Confidence.HIGH, SetGoal(0, 30, 30, "seconds")
    )
    assert ExerciseDecision(timed, decision, (target,)).target_confidence is Confidence.HIGH
    with pytest.raises(ValueError, match="units must agree"):
        ExerciseDecision(timed, decision, (replace(target, goal=SetGoal(0, 8, 8, "reps")),))


def test_deployed_constructors_and_defaults_stay_compatible():
    goal = SetGoal(60, 8, 8, "reps", "legacy", None)
    assert goal == SetGoal(weight=60, minimum=8, maximum=8, unit="reps")
    item = ExerciseRecommendation(
        10, 12, 18, UPCOMING_DATE, "maintain", (goal,), 2, "reason", "text"
    )
    assert item == ExerciseRecommendation(
        plan_exercise_id=10,
        planned_exercise_id=12,
        actual_exercise_id=18,
        scheduled_date=UPCOMING_DATE,
        action="maintain",
        goals=(goal,),
        target_rir=2,
        reason_code="reason",
        reason="text",
    )
    block = TrainingBlockPhase("normal")
    assert WorkoutRecommendation(block, (item,)) == WorkoutRecommendation(
        block=block, exercises=(item,)
    )
    assert ProgressionPolicy() == ProgressionPolicy(1, 21, 0.10, 4, 5)
    assert DeployedDeloadPolicy() == DeployedDeloadPolicy(1.0, 0.3, 0.4, 3, 1, 4)
    assert item.rules_version == LEGACY_RULES_VERSION == "double-progression-2026-11-v3"
    assert RULES_VERSION == "history-driven-2026-12-vnext"
    assert VNextPolicy.policy_id != RULES_VERSION
