"""Independent assessment observations and restrictions supplied by later analyzers."""

from dataclasses import dataclass
from enum import StrEnum

from models.progression_vnext._validation import instance, integer, items, text
from models.progression_vnext.evidence import EvidenceRefs, ExecutionEvidence, SetEvidence


class Trend(StrEnum):
    UNKNOWN = "unknown"
    AMBIGUOUS = "ambiguous"
    STABLE = "stable"
    IMPROVING = "improving"
    DECLINING = "declining"


class Regression(StrEnum):
    UNKNOWN = "unknown"
    NONE = "none"
    TEMPORARY = "temporary"
    PERSISTENT = "persistent"
    SEVERE = "severe"


class Plateau(StrEnum):
    UNKNOWN = "unknown"
    NONE = "none"
    POSSIBLE = "possible"
    PERSISTENT = "persistent"


class RestrictionScope(StrEnum):
    SET = "set"
    EXERCISE = "exercise"


class ProgressionPath(StrEnum):
    REPS = "reps"
    TIME = "time"
    LOAD = "load"
    ASSISTANCE = "assistance"
    EQUALIZATION = "equalization"


@dataclass(frozen=True, slots=True)
class Restriction:
    code: str
    scope: RestrictionScope
    evidence: EvidenceRefs = EvidenceRefs()
    working_slot: int | None = None

    def __post_init__(self):
        text(self.code, "restriction code")
        instance(self.scope, RestrictionScope, "restriction scope")
        instance(self.evidence, EvidenceRefs, "restriction evidence")
        if self.working_slot is not None:
            integer(self.working_slot, "restricted working slot")
            if self.scope is RestrictionScope.EXERCISE:
                raise ValueError("An exercise-wide restriction cannot name an individual slot")


@dataclass(frozen=True, slots=True)
class SetAssessment:
    evidence: SetEvidence
    baseline: EvidenceRefs = EvidenceRefs()
    window: EvidenceRefs = EvidenceRefs()
    rir_delta: int | None = None
    estimated_capacity: int | None = None
    duration_seconds: int | None = None
    trend: Trend = Trend.UNKNOWN
    regression: Regression = Regression.UNKNOWN
    plateau: Plateau = Plateau.UNKNOWN
    at_ceiling: bool | None = None
    minimum_failure: bool | None = None
    restrictions: tuple[Restriction, ...] = ()
    eligible_paths: frozenset[ProgressionPath] = frozenset()

    def __post_init__(self):
        instance(self.evidence, SetEvidence, "assessed set evidence")
        instance(self.baseline, EvidenceRefs, "baseline evidence")
        instance(self.window, EvidenceRefs, "comparison-window evidence")
        instance(self.trend, Trend, "trend")
        instance(self.regression, Regression, "regression")
        instance(self.plateau, Plateau, "plateau")
        if self.rir_delta is not None and type(self.rir_delta) is not int:
            raise ValueError("RIR delta must be an integer or None")
        if self.estimated_capacity is not None:
            integer(self.estimated_capacity, "estimated capacity", minimum=0)
        if self.duration_seconds is not None:
            integer(self.duration_seconds, "duration", minimum=0)
            if self.estimated_capacity is not None or self.rir_delta is not None:
                raise ValueError("A timed assessment cannot include repetition capacity or RIR")
        for field in ("at_ceiling", "minimum_failure"):
            value = getattr(self, field)
            if value is not None and type(value) is not bool:
                raise ValueError(f"{field} must be a boolean or None")
        items(self.restrictions, Restriction, "set restrictions")
        if type(self.eligible_paths) is not frozenset or not all(
            isinstance(path, ProgressionPath) for path in self.eligible_paths
        ):
            raise ValueError("Eligible paths must be an immutable set of progression paths")


@dataclass(frozen=True, slots=True)
class ExerciseAssessment:
    evidence: ExecutionEvidence
    sets: tuple[SetAssessment, ...] = ()
    baseline: EvidenceRefs = EvidenceRefs()
    window: EvidenceRefs = EvidenceRefs()
    plateau: Plateau = Plateau.UNKNOWN
    restrictions: tuple[Restriction, ...] = ()

    def __post_init__(self):
        instance(self.evidence, ExecutionEvidence, "assessed execution evidence")
        items(self.sets, SetAssessment, "assessed sets")
        instance(self.baseline, EvidenceRefs, "baseline evidence")
        instance(self.window, EvidenceRefs, "comparison-window evidence")
        instance(self.plateau, Plateau, "exercise plateau")
        items(self.restrictions, Restriction, "exercise assessment restrictions")
        if any(assessment.evidence not in self.evidence.sets for assessment in self.sets):
            raise ValueError("Assessed sets must belong to this execution evidence")
