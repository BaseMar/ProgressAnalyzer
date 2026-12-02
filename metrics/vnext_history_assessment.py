"""Pure vNext trend, regression, baseline and plateau assessment entry point."""

from dataclasses import replace
from itertools import chain

from metrics.vnext_performance import measured_set_refs
from metrics.vnext_regression import assess_regression, consensus
from metrics.vnext_regression_lifecycle import assess_establishment, assess_severe
from metrics.vnext_trend import assess_plateau_window, assess_trend
from models.progression_vnext.assessment import Plateau, Regression, Restriction, RestrictionScope
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.history_assessment import (
    EstablishmentStatus,
    HistoryAnalysis,
    ManualSettingChange,
    SevereStatus,
    SlotHistoryAnalysis,
)
from models.progression_vnext.performance import PerformanceAnalysis


def _merge_refs(refs):
    refs = tuple(refs)
    return EvidenceRefs(
        tuple(dict.fromkeys(source for entry in refs for source in entry.executions)),
        tuple(dict.fromkeys(source for entry in refs for source in entry.sets)),
    )


def _drop_refs(drop):
    return _merge_refs((drop.baseline, EvidenceRefs((drop.latest.execution,), (drop.latest,))))


def _ceiling(window):
    if not window:
        return None
    states = (
        None
        if item.assessment.at_ceiling is None or item.minimum_attained is None
        else item.assessment.at_ceiling and item.minimum_attained
        for item in window[-1].observations
    )
    return consensus(states)


def _plateau_status(ceiling, regression, possible, persistent):
    if ceiling is True or regression not in (Regression.NONE, Regression.UNKNOWN):
        return Plateau.NONE
    if persistent.plateau_established is True:
        return Plateau.PERSISTENT
    if possible.plateau_established is True:
        return Plateau.POSSIBLE
    if possible.plateau_established is False or persistent.plateau_established is False:
        return Plateau.NONE
    return Plateau.UNKNOWN


def _slot_analysis(performance, slot, changes):
    policy = performance.history.policy
    unit = performance.history.context.prescription.unit
    number = slot.working_slot
    window = slot.comparison_window
    regression = assess_regression(window, unit, policy)
    trend = assess_trend(window, unit, policy)
    establishment = assess_establishment(performance.measured_days, number, policy, changes)
    severe = assess_severe(
        performance.measured_days, number, unit, policy, changes, regression.status
    )
    ceiling = _ceiling(window)
    plateau_gate = (
        Regression.SEVERE if severe.status is SevereStatus.UNRESOLVED else regression.status
    )
    possible = assess_plateau_window(
        window,
        policy.plateau.possible_executions,
        policy.plateau.possible_span_days,
        plateau_gate,
        ceiling,
        unit,
        policy,
    )
    persistent = assess_plateau_window(
        window,
        policy.plateau.persistent_executions,
        policy.plateau.persistent_span_days,
        plateau_gate,
        ceiling,
        unit,
        policy,
    )
    plateau = _plateau_status(ceiling, plateau_gate, possible, persistent)
    restrictions = list(slot.restrictions)
    if establishment.status is EstablishmentStatus.REPEATED_FAILURE:
        restrictions.append(
            Restriction(
                "manual_baseline_review", RestrictionScope.SET, establishment.failures, number
            )
        )
    if plateau is Plateau.PERSISTENT:
        restrictions.append(
            Restriction("persistent_set_plateau", RestrictionScope.SET, persistent.evidence, number)
        )
    assessment = None
    if slot.latest is not None:
        assessment = replace(
            slot.latest.assessment,
            trend=trend.status,
            regression=regression.status,
            plateau=plateau,
            baseline=_merge_refs(trial.applicable_latest.baseline for trial in regression.trials),
            restrictions=tuple(restrictions),
        )
    return SlotHistoryAnalysis(
        number,
        assessment,
        window,
        regression,
        trend,
        establishment,
        severe,
        plateau,
        possible,
        persistent,
        ceiling,
        tuple(restrictions),
    )


def _exercise_plateau(slots):
    remaining = tuple(slot for slot in slots if slot.ceiling_only is not True)
    if not remaining:
        return Plateau.NONE, measured_set_refs(
            item for slot in slots for item in slot.window[-1].observations
        )
    if any(slot.ceiling_only is None or slot.plateau is Plateau.UNKNOWN for slot in remaining):
        return Plateau.UNKNOWN, EvidenceRefs()
    if any(slot.plateau is Plateau.NONE for slot in remaining):
        return Plateau.NONE, EvidenceRefs()
    status = (
        Plateau.PERSISTENT
        if all(slot.plateau is Plateau.PERSISTENT for slot in remaining)
        else Plateau.POSSIBLE
    )
    evidence = _merge_refs(
        (
            slot.persistent_window if slot.plateau is Plateau.PERSISTENT else slot.possible_window
        ).evidence
        for slot in remaining
    )
    return status, evidence


def _exercise_restrictions(performance, slots, plateau, plateau_evidence):
    restrictions = list(performance.exercise_restrictions)
    severe = tuple(chain.from_iterable(slot.severe.unresolved for slot in slots))
    if severe:
        restrictions.append(
            Restriction(
                "unresolved_severe_regression",
                RestrictionScope.EXERCISE,
                _merge_refs(map(_drop_refs, severe)),
            )
        )
    review = tuple(
        finding.evidence
        for slot in slots
        if slot.severe.status is SevereStatus.BASELINE_REVIEW
        for finding in slot.severe.limitations
    )
    if review:
        restrictions.append(
            Restriction(
                "severe_history_needs_baseline_review",
                RestrictionScope.EXERCISE,
                _merge_refs(review),
            )
        )
    regression = tuple(
        _drop_refs(drop)
        for slot in slots
        if slot.regression.status not in (Regression.UNKNOWN, Regression.NONE)
        for trial in slot.regression.trials
        for drop in (trial.shared if trial.persistent else (trial.single,))
    )
    if regression:
        restrictions.append(
            Restriction(
                "confirmed_regression_no_increase",
                RestrictionScope.EXERCISE,
                _merge_refs(regression),
            )
        )
    if plateau is Plateau.PERSISTENT:
        restrictions.append(
            Restriction("persistent_exercise_plateau", RestrictionScope.EXERCISE, plateau_evidence)
        )
    return tuple(restrictions)


def analyze_set_history(
    performance: PerformanceAnalysis,
    *,
    manual_setting_changes: frozenset[ManualSettingChange] = frozenset(),
) -> HistoryAnalysis:
    """Assess historical signals and restrictions without resolving a target."""
    if type(manual_setting_changes) is not frozenset or not all(
        isinstance(item, ManualSettingChange) for item in manual_setting_changes
    ):
        raise ValueError("Manual setting changes must be an immutable set of recorded transitions")
    slots = tuple(
        _slot_analysis(performance, slot, manual_setting_changes) for slot in performance.slots
    )
    plateau, evidence = _exercise_plateau(slots)
    return HistoryAnalysis(
        performance,
        slots,
        plateau,
        evidence,
        _exercise_restrictions(performance, slots, plateau, evidence),
    )
