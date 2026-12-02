"""Shared evidence mechanics for ordinary progression proposals."""

from itertools import chain

from metrics.vnext_performance import measured_set_refs, slot_comparison_problem
from models.progression_vnext.evidence import EvidenceRefs, ExecutionCompleteness


def window_refs(window):
    return measured_set_refs(chain.from_iterable(day.observations for day in window))


def combine_refs(*refs):
    return EvidenceRefs(
        tuple(dict.fromkeys(source for ref in refs for source in ref.executions)),
        tuple(dict.fromkeys(source for ref in refs for source in ref.sets)),
    )


def recorded_rir(item):
    return item.assessment.evidence.observation.rir


def required_measurements(execution, count):
    """Keep actual same-occurrence coverage, including the structural extra-set guard."""
    if execution.observation.evidence.completeness is not ExecutionCompleteness.COMPLETE:
        return ()
    required = tuple(execution.slot(number) for number in range(1, count + 1))
    if any(item is None or slot_comparison_problem(item) is not None for item in required):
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
