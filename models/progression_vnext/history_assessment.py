"""Immutable evidence for historical restrictions, before target selection."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from models.progression_vnext._validation import instance, items
from models.progression_vnext.assessment import (
    Plateau,
    Regression,
    Restriction,
    SetAssessment,
    Trend,
)
from models.progression_vnext.evidence import EvidenceRefs, SetSource
from models.progression_vnext.performance import PerformanceAnalysis, SlotDay


@dataclass(frozen=True, slots=True)
class ManualSettingChange:
    """Caller-confirmed intent for a transition between two actual recorded sets."""

    before: SetSource
    after: SetSource

    def __post_init__(self):
        instance(self.before, SetSource, "setting-change source")
        instance(self.after, SetSource, "setting-change observation")
        if (
            self.before == self.after
            or self.before.execution.actual_exercise_id != self.after.execution.actual_exercise_id
            or self.before.execution.performed_on > self.after.execution.performed_on
        ):
            raise ValueError(
                "A setting change must join distinct recorded sets of the same exercise"
            )


@dataclass(frozen=True, slots=True)
class BaselineDrop:
    baseline_median: Fraction
    observed: int
    absolute_drop: Fraction
    relative_drop: Fraction | None
    baseline: EvidenceRefs
    latest: SetSource
    regressed: bool
    severe: bool


@dataclass(frozen=True, slots=True)
class RegressionTrial:
    single: BaselineDrop
    shared: tuple[BaselineDrop, ...]
    status: Regression

    def __post_init__(self):
        items(self.shared, BaselineDrop, "shared-baseline comparisons")

    @property
    def persistent(self) -> bool:
        return bool(self.shared) and all(item.regressed for item in self.shared)

    @property
    def applicable_latest(self) -> BaselineDrop:
        return self.shared[-1] if self.persistent else self.single


@dataclass(frozen=True, slots=True)
class RegressionAnalysis:
    status: Regression
    trials: tuple[RegressionTrial, ...]
    repeated_minimum_failures: bool | None
    minimum_failure_evidence: EvidenceRefs
    same_day_disagreement: bool

    def __post_init__(self):
        items(self.trials, RegressionTrial, "regression comparisons")


@dataclass(frozen=True, slots=True)
class PerformanceMedian:
    quantity: Fraction
    reserve: Fraction | None
    capacity: Fraction | None


@dataclass(frozen=True, slots=True)
class TrendComparison:
    earlier: PerformanceMedian
    later: PerformanceMedian
    earlier_evidence: EvidenceRefs
    later_evidence: EvidenceRefs
    trend: Trend
    plateau_improvement: bool | None


@dataclass(frozen=True, slots=True)
class TrendAnalysis:
    status: Trend
    comparisons: tuple[TrendComparison, ...] = ()
    plateau_improvement: bool | None = None

    def __post_init__(self):
        items(self.comparisons, TrendComparison, "trend comparisons")


@dataclass(frozen=True, slots=True)
class PlateauWindow:
    required_dates: int
    required_span_days: int
    observed_dates: int
    span_days: int | None
    evidence: EvidenceRefs
    trend: TrendAnalysis
    plateau_established: bool | None


class EstablishmentStatus(StrEnum):
    UNKNOWN = "unknown"
    NO_BASELINE = "no_baseline"
    ONE_FAILURE = "one_failure"
    REPEATED_FAILURE = "repeated_failure"
    ESTABLISHED = "established"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class EstablishmentAnalysis:
    status: EstablishmentStatus
    baseline: EvidenceRefs = EvidenceRefs()
    failures: EvidenceRefs = EvidenceRefs()
    limitation: Restriction | None = None


class SevereStatus(StrEnum):
    UNKNOWN = "unknown"
    NOT_ESTABLISHED = "not_established"
    UNRESOLVED = "unresolved"
    RECOVERED = "recovered"
    BASELINE_REVIEW = "baseline_review"


@dataclass(frozen=True, slots=True)
class SevereAnalysis:
    status: SevereStatus
    unresolved: tuple[BaselineDrop, ...] = ()
    resolved: tuple[BaselineDrop, ...] = ()
    recovery: EvidenceRefs = EvidenceRefs()
    limitations: tuple[Restriction, ...] = ()

    def __post_init__(self):
        items(self.unresolved, BaselineDrop, "unresolved severe comparisons")
        items(self.resolved, BaselineDrop, "resolved severe comparisons")
        items(self.limitations, Restriction, "severe history limitations")


@dataclass(frozen=True, slots=True)
class SlotHistoryAnalysis:
    working_slot: int
    assessment: SetAssessment | None
    window: tuple[SlotDay, ...]
    regression: RegressionAnalysis
    trend: TrendAnalysis
    establishment: EstablishmentAnalysis
    severe: SevereAnalysis
    plateau: Plateau
    possible_window: PlateauWindow
    persistent_window: PlateauWindow
    ceiling_only: bool | None
    restrictions: tuple[Restriction, ...]

    def __post_init__(self):
        items(self.window, SlotDay, "comparison days")
        items(self.restrictions, Restriction, "slot history restrictions")


@dataclass(frozen=True, slots=True)
class HistoryAnalysis:
    performance: PerformanceAnalysis
    slots: tuple[SlotHistoryAnalysis, ...]
    plateau: Plateau
    plateau_evidence: EvidenceRefs
    restrictions: tuple[Restriction, ...]

    def __post_init__(self):
        items(self.slots, SlotHistoryAnalysis, "slot history analyses")
        items(self.restrictions, Restriction, "exercise history restrictions")
