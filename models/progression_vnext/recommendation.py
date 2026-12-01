"""Immutable vNext results. Decisions and explanations are supplied by the caller."""

from dataclasses import dataclass
from enum import StrEnum

from models.progression import SetGoal
from models.progression_vnext._validation import instance, integer, items, number, text
from models.progression_vnext.assessment import Restriction
from models.progression_vnext.context import MeasurementUnit, UpcomingContext
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.policy import VNextPolicy


class Action(StrEnum):
    INCREASE_REPS = "increase_reps"
    INCREASE_TIME = "increase_time"
    INCREASE_WEIGHT = "increase_weight"
    REDUCE_WEIGHT = "reduce_weight"
    REDUCE_ASSISTANCE = "reduce_assistance"
    INCREASE_ASSISTANCE = "increase_assistance"
    EQUALIZE_WEIGHT = "equalize_weight"
    MAINTAIN = "maintain"
    DELOAD = "deload"
    ESTABLISH_BASELINE = "establish_baseline"
    MANUAL_REVIEW = "manual_review"
    INSUFFICIENT_DATA = "insufficient_data"


class TargetStatus(StrEnum):
    ESTABLISHED = "established"
    PROVISIONAL = "provisional"
    MANUAL = "manual"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass(frozen=True, slots=True)
class ReserveBand:
    minimum: int
    maximum: int | None = None

    def __post_init__(self):
        integer(self.minimum, "target RIR", minimum=0)
        if self.maximum is not None:
            integer(self.maximum, "maximum target RIR", minimum=self.minimum)


@dataclass(frozen=True, slots=True)
class Decision:
    action: Action
    reason_code: str
    explanation: str
    confidence: Confidence
    evidence: EvidenceRefs = EvidenceRefs()

    def __post_init__(self):
        instance(self.action, Action, "decision action")
        text(self.reason_code, "decision reason code")
        text(self.explanation, "decision explanation")
        instance(self.confidence, Confidence, "decision confidence")
        instance(self.evidence, EvidenceRefs, "decision evidence")


@dataclass(frozen=True, slots=True)
class Notice:
    code: str
    explanation: str
    evidence: EvidenceRefs = EvidenceRefs()

    def __post_init__(self):
        text(self.code, "notice code")
        text(self.explanation, "notice explanation")
        instance(self.evidence, EvidenceRefs, "notice evidence")


@dataclass(frozen=True, slots=True)
class SetTarget:
    slot: int
    decision: Decision
    status: TargetStatus
    target_confidence: Confidence
    goal: SetGoal | None = None
    reserve: ReserveBand | None = None
    reference_body_mass_kg: float | None = None

    def __post_init__(self):
        integer(self.slot, "target slot")
        instance(self.decision, Decision, "set decision")
        instance(self.status, TargetStatus, "set target status")
        instance(self.target_confidence, Confidence, "set target confidence")
        if self.reserve is not None:
            instance(self.reserve, ReserveBand, "reserve target")
        if self.reference_body_mass_kg is not None:
            number(self.reference_body_mass_kg, "reference body mass", positive=True)
            if self.target_confidence is Confidence.HIGH:
                raise ValueError(
                    "A target conditional on reference body mass is at most Medium confidence"
                )
        if self.goal is not None:
            self._validate_goal()
        if (
            self.goal is None
            or self.goal.weight is None
            or self.goal.load_type == "manual_bodyweight"
            or (self.goal.load_type == "assisted_bodyweight" and self.goal.assistance_kg is None)
        ):
            if self.status is not TargetStatus.MANUAL:
                raise ValueError("An unavailable required target must be Manual / Low")
        if (
            self.status is not TargetStatus.ESTABLISHED
            and self.target_confidence is not Confidence.LOW
        ):
            raise ValueError("Provisional and manual targets require Low target confidence")

    def _validate_goal(self):
        goal = self.goal
        instance(goal, SetGoal, "set goal")
        integer(goal.minimum, "minimum target quantity", minimum=0)
        integer(goal.maximum, "maximum target quantity", minimum=goal.minimum)
        if type(goal.unit) is not str and not isinstance(goal.unit, MeasurementUnit):
            raise ValueError("Invalid goal unit")
        if goal.unit not in (MeasurementUnit.REPS, MeasurementUnit.SECONDS):
            raise ValueError("Invalid goal unit")
        if goal.unit == MeasurementUnit.SECONDS and self.reserve is not None:
            raise ValueError("A timed target has no repetition-based RIR")
        text(goal.load_type, "goal load convention")
        if goal.load_type not in (
            "external",
            "bodyweight",
            "assisted_bodyweight",
            "legacy",
            "manual_bodyweight",
        ):
            raise ValueError("Invalid goal load convention")
        if goal.weight is not None:
            number(goal.weight, "target weight")
        if goal.assistance_kg is not None:
            number(goal.assistance_kg, "target assistance")
        if goal.load_type != "assisted_bodyweight" and goal.assistance_kg not in (None, 0):
            raise ValueError("Only an assisted target can specify positive assistance")


@dataclass(frozen=True, slots=True)
class ExerciseDecision:
    context: UpcomingContext
    primary: Decision
    targets: tuple[SetTarget, ...]
    restrictions: tuple[Restriction, ...] = ()
    notices: tuple[Notice, ...] = ()
    policy: VNextPolicy = VNextPolicy()

    def __post_init__(self):
        instance(self.context, UpcomingContext, "recommendation context")
        instance(self.primary, Decision, "exercise decision")
        instance(self.policy, VNextPolicy, "recommendation policy")
        items(self.targets, SetTarget, "required set targets")
        items(self.restrictions, Restriction, "recommendation restrictions")
        items(self.notices, Notice, "secondary notices")
        prescription = self.context.prescription
        if len(self.targets) != prescription.set_count or any(
            target.slot != slot for slot, target in enumerate(self.targets, 1)
        ):
            raise ValueError("Every required set must have one target entry in slot order")
        if any(
            target.goal is not None and target.goal.unit != prescription.unit
            for target in self.targets
        ):
            raise ValueError("Target units must agree with the prescription unit")
        if prescription.unit is MeasurementUnit.SECONDS and any(
            target.reserve is not None for target in self.targets
        ):
            raise ValueError("A timed exercise has no repetition-based RIR")

    @property
    def target_confidence(self) -> Confidence:
        for confidence in (Confidence.LOW, Confidence.MEDIUM, Confidence.HIGH):
            if any(target.target_confidence is confidence for target in self.targets):
                return confidence
        raise AssertionError("A recommendation must contain required set targets")
