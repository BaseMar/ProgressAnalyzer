"""Ordinary duration attempts from independent recorded slot histories."""

from fractions import Fraction

from metrics.vnext_performance import measured_set_refs
from metrics.vnext_proposal_evidence import combine_refs, non_decreasing_quantities, window_refs
from metrics.vnext_trend import compare_trend_window
from models.progression_vnext.assessment import Trend
from models.progression_vnext.context import MeasurementUnit, Prescription
from models.progression_vnext.evidence import EvidenceClass
from models.progression_vnext.history_assessment import SlotHistoryAnalysis
from models.progression_vnext.performance import SlotPerformance
from models.progression_vnext.policy import VNextPolicy
from models.progression_vnext.proposal import (
    ProposalLimit,
    ProposedChange,
    ProposedSet,
    TimedCandidate,
)
from models.progression_vnext.recommendation import Action, TargetStatus


def timed_candidate(
    slot: SlotHistoryAnalysis,
    measured: SlotPerformance,
    prescription: Prescription,
    policy: VNextPolicy,
    baseline: ProposedSet,
) -> tuple[TimedCandidate | None, ProposalLimit | None]:
    latest = measured.latest
    number = slot.working_slot

    def blocked(code, evidence):
        return None, ProposalLimit(Action.INCREASE_TIME, code, evidence, number)

    if latest is None or latest.assessment.evidence.classification is not EvidenceClass.COMPARABLE:
        return blocked("duration_requires_current_slot", baseline.evidence)
    current_refs = measured_set_refs((latest,))
    if latest.quantity >= prescription.target_max:
        return blocked("duration_ceiling_reached", current_refs)
    increment = min(
        policy.timed.max_increase_seconds,
        latest.quantity * Fraction(str(policy.timed.max_relative_increase)) // 1,
        prescription.target_max - latest.quantity,
    )
    if increment <= 0:
        return blocked("duration_increment_zero", current_refs)

    qualifying = slot.window[-policy.timed.confirmations :]
    refs = window_refs(qualifying)
    if len(qualifying) < policy.timed.confirmations:
        stop = measured.comparison_stop
        return blocked(
            "duration_confirmation_dates_insufficient",
            combine_refs(current_refs, refs, stop.evidence if stop is not None else current_refs),
        )
    if not non_decreasing_quantities(qualifying):
        return blocked("duration_sequence_not_non_decreasing", refs)
    if any(
        not latest.quantity <= item.quantity < prescription.target_max
        for item in qualifying[-1].observations
    ):
        return blocked("same_day_duration_support_disagrees", refs)

    comparisons = compare_trend_window(slot.window, MeasurementUnit.SECONDS, policy)
    if any(item.trend is Trend.DECLINING for item in comparisons):
        return blocked("duration_ranking_trend_not_supported", window_refs(slot.window))
    below_minimum = latest.quantity < prescription.target_min
    reason = (
        "controlled_below_minimum_duration_attempt"
        if below_minimum
        else "consecutive_non_decreasing_duration"
    )
    target = ProposedSet(
        number,
        latest.quantity + increment,
        latest.loading,
        None,
        TargetStatus.PROVISIONAL if below_minimum else TargetStatus.ESTABLISHED,
        reason,
        refs,
    )
    change = ProposedChange(Action.INCREASE_TIME, reason, (target,), refs)
    return TimedCandidate(change, increment, comparisons), None


def _outranks(left, right):
    """A rank is established only if every admissible comparison supports it."""
    for first, left_gain in zip(left.comparisons, left.relative_improvements, strict=True):
        for second, right_gain in zip(right.comparisons, right.relative_improvements, strict=True):
            if first.trend is not second.trend:
                if first.trend is not Trend.IMPROVING:
                    return False
            elif left_gain is None or right_gain is None:
                return False
            elif left_gain < right_gain or (
                left_gain == right_gain and left.change.affected_slots > right.change.affected_slots
            ):
                return False
    return True


def rank_timed_candidates(
    candidates: list[TimedCandidate],
) -> tuple[tuple[TimedCandidate, ...], ProposedChange | None, ProposalLimit | None]:
    """Preserve ambiguous alternatives and select only a uniquely supported leader."""
    ranks = sorted(
        (
            sum(_outranks(other, item) for other in candidates if other is not item),
            item.change.affected_slots,
            item,
        )
        for item in candidates
    )
    ordered = tuple(item for _, _, item in ranks)
    if not ordered:
        return ordered, None, None
    if len(ranks) == 1 or ranks[1][0] > 0:
        return ordered, ordered[0].change, None
    leaders = tuple(item for rank, _, item in ranks if rank == 0)
    evidence = combine_refs(
        *(item.change.evidence for item in leaders),
        *(
            refs
            for item in leaders
            for comparison in item.comparisons
            for refs in (comparison.earlier_evidence, comparison.later_evidence)
        ),
    )
    return (
        ordered,
        None,
        ProposalLimit(Action.INCREASE_TIME, "duration_ranking_unresolved", evidence),
    )
