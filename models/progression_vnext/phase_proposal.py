"""Phase-specific proposals and their recorded source evidence."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from models.progression import TrainingBlockPhase
from models.progression_vnext._validation import instance, items, text
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.history import ReturnBoundary
from models.progression_vnext.history_assessment import HistoryAnalysis
from models.progression_vnext.performance import MeasuredExecution
from models.progression_vnext.proposal import ProposalLimit, ProposedSet
from models.progression_vnext.recommendation import ReserveBand


class PhaseProposalKind(StrEnum):
    NONE = "none"
    DELOAD = "deload"
    RETURN = "return"


class ReductionDimension(StrEnum):
    WEIGHT = "weight"
    REPS = "reps"
    TIME = "time"


@dataclass(frozen=True, slots=True)
class DeloadReserveOverride:
    band: ReserveBand
    source: str

    def __post_init__(self):
        instance(self.band, ReserveBand, "explicit deload reserve band")
        text(self.source, "explicit deload reserve source")
        if self.band.maximum is None:
            raise ValueError("An explicit deload reserve band needs both bounds")


@dataclass(frozen=True, slots=True)
class PhaseSetProposal:
    target: ProposedSet
    reduction_dimension: ReductionDimension | None = None
    relative_reduction: Fraction | None = None


@dataclass(frozen=True, slots=True)
class PhaseProposals:
    history: HistoryAnalysis
    kind: PhaseProposalKind
    phase: TrainingBlockPhase | None
    boundary: ReturnBoundary | None = None
    source: MeasuredExecution | None = None
    source_cycle: TrainingBlockPhase | None = None
    source_age_days: int | None = None
    source_continuation_gap_days: int | None = None
    targets: tuple[PhaseSetProposal, ...] = ()
    reserve: ReserveBand | None = None
    reserve_source: str | None = None
    fresh_baseline: EvidenceRefs = EvidenceRefs()
    limits: tuple[ProposalLimit, ...] = ()

    def __post_init__(self):
        items(self.targets, PhaseSetProposal, "phase targets")
        items(self.limits, ProposalLimit, "phase limitations")

    @property
    def requires_ordinary_return(self) -> bool:
        return self.kind is PhaseProposalKind.RETURN and not self.fresh_baseline.executions
