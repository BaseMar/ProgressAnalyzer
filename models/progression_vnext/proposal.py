"""Intermediate proposals with recorded sources and no final decision or confidence."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction

from models.progression_vnext._validation import items
from models.progression_vnext.context import UpcomingContext
from models.progression_vnext.evidence import EvidenceRefs, SetSource
from models.progression_vnext.history_assessment import HistoryAnalysis, TrendComparison
from models.progression_vnext.performance import MeasuredSet
from models.progression_vnext.policy import VNextPolicy
from models.progression_vnext.recommendation import Action, TargetStatus
from models.set_load import SetLoad


class ProposalScope(StrEnum):
    ORDINARY = "ordinary"
    BASELINE_REVIEW = "baseline_review"
    ADAPTATION_DEFERRED = "adaptation_deferred"
    PHASE_DEFERRED = "phase_deferred"
    DELOAD_DEFERRED = "deload_deferred"
    RETURN_DEFERRED = "return_deferred"
    TIMED_DEFERRED = "timed_deferred"


@dataclass(frozen=True, slots=True)
class ProposalLimit:
    action: Action | None
    reason: str
    evidence: EvidenceRefs = EvidenceRefs()
    working_slot: int | None = None


@dataclass(frozen=True, slots=True)
class ConditionalLoading:
    """Setting arithmetic at a recorded mass. The target carries no future mass."""

    original_loading: SetLoad
    reference_source: SetSource
    original_nominal_kg: Fraction
    proposed_nominal_kg: Fraction

    def __post_init__(self):
        if (
            self.original_loading.load_type == "external"
            or self.original_loading.body_mass_kg is None
            or self.original_loading.assistance_kg is None
            or self.original_nominal_kg <= 0
            or self.proposed_nominal_kg <= 0
        ):
            raise ValueError(
                "Conditional loading requires recorded components and positive nominal loads"
            )

    @property
    def reference_body_mass_kg(self) -> float | None:
        return self.original_loading.body_mass_kg

    @property
    def nominal_difference_kg(self) -> Fraction:
        return self.proposed_nominal_kg - self.original_nominal_kg

    @property
    def relative_nominal_change(self) -> Fraction:
        return self.nominal_difference_kg / self.original_nominal_kg


@dataclass(frozen=True, slots=True)
class ProposedSet:
    working_slot: int
    quantity: int
    loading: SetLoad
    target_rir: int | None
    status: TargetStatus
    reason: str
    evidence: EvidenceRefs
    conditional_loading: ConditionalLoading | None = None


@dataclass(frozen=True, slots=True)
class SlotProposal:
    working_slot: int
    actual: MeasuredSet | None
    baseline: ProposedSet | None


@dataclass(frozen=True, slots=True)
class ProposedChange:
    action: Action
    reason: str
    targets: tuple[ProposedSet, ...]
    evidence: EvidenceRefs
    corroboration: EvidenceRefs = EvidenceRefs()

    def __post_init__(self):
        items(self.targets, ProposedSet, "affected set proposals")

    @property
    def affected_slots(self) -> tuple[int, ...]:
        return tuple(target.working_slot for target in self.targets)


@dataclass(frozen=True, slots=True)
class RepetitionCandidate:
    change: ProposedChange
    reliable_additional_reserve: int


@dataclass(frozen=True, slots=True)
class TimedCandidate:
    change: ProposedChange
    increment_seconds: int
    comparisons: tuple[TrendComparison, ...]

    def __post_init__(self):
        items(self.comparisons, TrendComparison, "timed duration comparisons")

    @property
    def relative_improvements(self) -> tuple[Fraction | None, ...]:
        return tuple(
            (item.later.quantity - item.earlier.quantity) / item.earlier.quantity
            if item.earlier.quantity > 0
            else None
            for item in self.comparisons
        )


@dataclass(frozen=True, slots=True)
class OrdinaryProposals:
    history: HistoryAnalysis
    scope: ProposalScope
    slots: tuple[SlotProposal, ...]
    change: ProposedChange | None
    repetition_candidates: tuple[RepetitionCandidate, ...] = ()
    load_confirmation: EvidenceRefs = EvidenceRefs()
    limits: tuple[ProposalLimit, ...] = ()
    timed_candidates: tuple[TimedCandidate, ...] = ()

    def __post_init__(self):
        items(self.slots, SlotProposal, "required working slots")
        items(self.repetition_candidates, RepetitionCandidate, "alternative repetition candidates")
        items(self.limits, ProposalLimit, "proposal restrictions")
        items(self.timed_candidates, TimedCandidate, "alternative timed candidates")

    @property
    def context(self) -> UpcomingContext:
        return self.history.performance.history.context

    @property
    def policy(self) -> VNextPolicy:
        return self.history.performance.history.policy

    @property
    def proposed_targets(self) -> tuple[ProposedSet | None, ...]:
        changed = (
            {target.working_slot: target for target in self.change.targets}
            if self.change is not None
            else {}
        )
        return tuple(changed.get(slot.working_slot, slot.baseline) for slot in self.slots)

    @property
    def load_confirmation_dates(self) -> tuple[date, ...]:
        return tuple(
            dict.fromkeys(source.performed_on for source in self.load_confirmation.executions)
        )
