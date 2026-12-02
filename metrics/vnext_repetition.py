"""Ordinary one-repetition attempts from independent recorded slot histories."""

from itertools import pairwise

from metrics.vnext_performance import measured_set_refs
from metrics.vnext_proposal_evidence import (
    combine_refs,
    high_rir_witnesses,
    recorded_rir,
    window_refs,
)
from metrics.vnext_trend import assess_trend
from models.progression_vnext.assessment import Trend
from models.progression_vnext.evidence import EvidenceClass
from models.progression_vnext.performance import SlotDay
from models.progression_vnext.proposal import (
    ProposalLimit,
    ProposedChange,
    ProposedSet,
    RepetitionCandidate,
)
from models.progression_vnext.recommendation import Action, TargetStatus


def _quantity_support(item, quantity, rir, additional):
    """Direct attainment or the same controlled one-rep attempt at verified reserve."""
    return (item.quantity >= quantity and recorded_rir(item) >= rir) or (
        item.quantity == quantity - 1 and recorded_rir(item) >= rir + additional
    )


def _non_decreasing(days):
    return all(
        max(item.quantity for item in older.observations)
        <= min(item.quantity for item in newer.observations)
        for older, newer in pairwise(days)
    )


def _candidate_window(slot, measured, performance, policy):
    if slot.window:
        return slot.window
    # Missing mass limits cross-execution comparisons, not a reliable single
    # quantity/reserve measurement at the same recorded added/assistance setting.
    stop = measured.comparison_stop
    if (
        stop is not None
        and stop.code == "body_mass_missing"
        and len(performance.measured_days[-1].executions) == 1
        and policy.history.baseline_executions == 1
    ):
        latest = measured.latest
        return (
            SlotDay(
                latest.assessment.evidence.observation.source.execution.performed_on, (latest,)
            ),
        )
    return ()


def repetition_candidate(slot, measured, performance, baseline):
    selection = performance.history
    prescription, policy = selection.context.prescription, selection.policy
    reps = policy.repetitions
    latest = measured.latest
    number = slot.working_slot

    def blocked(code, evidence):
        return None, ProposalLimit(Action.INCREASE_REPS, code, evidence, number)

    if latest is None or latest.assessment.evidence.classification is not EvidenceClass.COMPARABLE:
        return blocked("repetition_requires_current_slot", baseline.evidence)
    current_refs = measured_set_refs((latest,))
    if latest.quantity >= prescription.target_max:
        return blocked("repetition_ceiling_reached", current_refs)
    reserve = latest.assessment.rir_delta
    if reserve is None or reserve < 0:
        return blocked("repetition_requires_target_reserve", current_refs)

    below_floor = latest.quantity < prescription.target_min
    if below_floor or reserve > 0:
        if reserve < reps.additional_rir:
            return blocked("repetition_requires_additional_reserve", current_refs)
        count = (
            reps.below_minimum_confirmations if below_floor else policy.history.baseline_executions
        )
        reason = (
            "controlled_below_minimum_attempt" if below_floor else "verified_additional_reserve"
        )
    else:
        count, reason = reps.at_target_confirmations, "consecutive_target_reserve"

    window = _candidate_window(slot, measured, performance, policy)
    qualifying = window[-count:]
    refs = window_refs(qualifying)
    if len(qualifying) < count:
        stop = measured.comparison_stop
        return blocked(
            "repetition_confirmation_dates_insufficient",
            combine_refs(current_refs, refs, stop.evidence if stop is not None else current_refs),
        )
    if below_floor:
        trend = assess_trend(qualifying, prescription.unit, policy)
        if trend.status not in (Trend.STABLE, Trend.IMPROVING):
            return blocked("below_minimum_trend_not_supported", refs)
    elif reserve == 0 and (
        not _non_decreasing(qualifying)
        or any(item.assessment.rir_delta < 0 for day in qualifying for item in day.observations)
    ):
        return blocked("target_reserve_sequence_not_supported", refs)

    latest_date = qualifying[-1].observations
    needed = reps.additional_rir if reserve > 0 else 0
    if any(
        item.quantity < latest.quantity or item.assessment.rir_delta < needed
        for item in latest_date
    ):
        return blocked("same_day_repetition_support_disagrees", refs)

    quantity = latest.quantity + reps.max_reps_added
    if any(item.quantity >= prescription.target_max for item in latest_date):
        # A ceiling performance is useful as context, but no selecting an
        # easier same-day record to create headroom for an increase.
        return blocked("same_day_repetition_support_disagrees", refs)

    def supports(item):
        return _quantity_support(item, quantity, prescription.target_rir, reps.additional_rir)

    witnesses = []
    ranking_reserve = [
        item.assessment.rir_delta
        for item in latest_date
        if recorded_rir(item) <= reps.high_rir_threshold
    ]
    for index in range(len(window) - count, len(window)):
        if not any(
            recorded_rir(item) > reps.high_rir_threshold for item in window[index].observations
        ):
            continue
        supporting = high_rir_witnesses(window[:index], supports, reps)
        if not supporting:
            return blocked(
                "high_rir_repetition_corroboration_missing",
                combine_refs(current_refs, window_refs(window[:index])),
            )
        witnesses.extend(supporting)
        if index == len(window) - 1:
            ranking_reserve.extend(item.assessment.rir_delta for item in supporting)

    corroboration = combine_refs(measured_set_refs(witnesses))
    target = ProposedSet(
        number,
        quantity,
        latest.loading,
        prescription.target_rir,
        TargetStatus.PROVISIONAL if below_floor else TargetStatus.ESTABLISHED,
        reason,
        combine_refs(refs, corroboration),
    )
    return RepetitionCandidate(
        ProposedChange(Action.INCREASE_REPS, reason, (target,), refs, corroboration),
        min(ranking_reserve),
    ), None
