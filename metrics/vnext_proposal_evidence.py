"""Shared evidence mechanics for ordinary progression proposals."""

from fractions import Fraction
from itertools import chain, pairwise

from metrics.vnext_performance import measured_set_refs, slot_comparison_problem
from metrics.vnext_regression import source_of
from models.progression_vnext.evidence import EvidenceRefs, ExecutionCompleteness
from models.progression_vnext.history_assessment import EstablishmentStatus


def window_refs(window):
    return measured_set_refs(chain.from_iterable(day.observations for day in window))


def non_decreasing_quantities(days):
    """Require the sequence to hold for every genuine observation on each date."""
    return all(
        max(item.quantity for item in older.observations)
        <= min(item.quantity for item in newer.observations)
        for older, newer in pairwise(days)
    )


def combine_refs(*refs):
    return EvidenceRefs(
        tuple(dict.fromkeys(source for ref in refs for source in ref.executions)),
        tuple(dict.fromkeys(source for ref in refs for source in ref.sets)),
    )


def recorded_rir(item):
    return item.assessment.evidence.observation.rir


def required_measurements(execution, count, *, require_body_mass=True):
    """Keep actual same-occurrence coverage, including the structural extra-set guard."""
    if execution.observation.evidence.completeness is not ExecutionCompleteness.COMPLETE:
        return ()
    required = tuple(execution.slot(number) for number in range(1, count + 1))
    if any(
        item is None
        or slot_comparison_problem(item, require_body_mass=require_body_mass) is not None
        for item in required
    ):
        return ()
    return required


def high_rir_witnesses(earlier_days, supports, policy):
    """Use only independent dates that could support this same step.

    A supportive high-RIR date can remain in the chain, but contributes no
    independent evidence. A contradictory date interrupts corroboration.
    """
    selected = []
    for day in reversed(earlier_days):
        if not all(supports(item) for item in day.observations):
            break
        if all(recorded_rir(item) <= policy.high_rir_threshold for item in day.observations):
            selected.append(day)
            if len(selected) == policy.high_rir_corroborating_executions:
                return tuple(chain.from_iterable(item.observations for item in reversed(selected)))
    return ()


def setting_available(value, settings):
    return settings is None or any(Fraction(str(kg)) == Fraction(str(value)) for kg in settings)


def representable_setting(value):
    try:
        kg = float(value)
    except OverflowError:
        return None
    return kg if Fraction(str(kg)) == value else None


def reduction_refs(slot):
    return combine_refs(
        *(trial.shared[0].baseline for trial in slot.regression.trials if trial.shared),
        slot.regression.minimum_failure_evidence,
    )


def reduction_problem(slot, policy, baseline_reason):
    if slot.regression.repeated_minimum_failures is not True:
        return "repeated_minimum_failure_not_confirmed"
    attained = {
        source_of(item)
        for day in slot.window
        for item in day.observations
        if item.minimum_attained is True
    }
    if (
        slot.establishment.status is not EstablishmentStatus.ESTABLISHED
        or not slot.regression.trials
        or not all(
            trial.persistent
            and len(trial.shared) == policy.regression.persistent_confirmations
            and all(not item.severe for item in trial.shared)
            and attained.intersection(trial.shared[0].baseline.sets)
            for trial in slot.regression.trials
        )
    ):
        return baseline_reason
    return None
