"""Exact median comparisons of the independent, compatible set windows."""

from fractions import Fraction
from itertools import chain, product

from metrics.vnext_performance import measured_set_refs
from models.progression_vnext.assessment import Regression
from models.progression_vnext.context import MeasurementUnit
from models.progression_vnext.history_assessment import (
    BaselineDrop,
    RegressionAnalysis,
    RegressionTrial,
)


def source_of(measurement):
    return measurement.assessment.evidence.observation.source


def exact_median(values):
    ordered = sorted(values)
    size = len(ordered)
    return (Fraction(ordered[(size - 1) // 2]) + ordered[size // 2]) / 2


def consensus(values, default=None):
    alternatives = set(values)
    return next(iter(alternatives)) if len(alternatives) == 1 else default


def comparisons_by_date(window):
    """Keep every actual observation. No choice from a date gets extra weight."""
    return product(*(day.observations for day in window))


def drop_from(baseline, latest, timed, policy):
    observed = latest.assessment.duration_seconds if timed else latest.assessment.estimated_capacity
    absolute = baseline - observed
    relative = absolute / baseline if baseline > 0 else None
    if timed:
        regressed = (
            absolute >= policy.timed.regression_drop_seconds
            and relative is not None
            and relative >= Fraction(str(policy.timed.regression_relative_drop))
        )
        severe = (
            absolute >= policy.timed.severe_drop_seconds
            and relative is not None
            and relative >= Fraction(str(policy.timed.severe_relative_drop))
        )
    else:
        regressed = absolute >= policy.regression.capacity_drop
        severe = (
            absolute >= policy.regression.severe_capacity_drop
            and relative is not None
            and relative >= Fraction(str(policy.regression.severe_relative_drop))
        )
    return observed, absolute, relative, regressed, severe


def _compare(predecessors, latest, timed, policy):
    baseline = exact_median(
        item.assessment.duration_seconds if timed else item.assessment.estimated_capacity
        for item in predecessors
    )
    refs = measured_set_refs(predecessors)
    comparisons = []
    for item in latest:
        observed, absolute, relative, regressed, severe = drop_from(baseline, item, timed, policy)
        comparisons.append(
            BaselineDrop(
                baseline, observed, absolute, relative, refs, source_of(item), regressed, severe
            )
        )
    return tuple(comparisons)


def _trial(samples, timed, policy):
    single = _compare(samples[:-1], samples[-1:], timed, policy)[0]
    required = policy.regression.persistent_confirmations
    shared = ()
    if len(samples) >= required + policy.regression.baseline_observations:
        shared = _compare(samples[:-required], samples[-required:], timed, policy)
    persistent = bool(shared) and all(item.regressed for item in shared)
    if single.severe or (persistent and shared[-1].severe):
        status = Regression.SEVERE
    elif persistent:
        status = Regression.PERSISTENT
    else:
        status = Regression.TEMPORARY if single.regressed else Regression.NONE
    return RegressionTrial(single, shared, status)


def _failure_pair(samples):
    flags = tuple(item.assessment.minimum_failure for item in samples)
    if None in flags:
        return None
    return all(flags)


def assess_regression(window, unit, policy):
    timed = unit is MeasurementUnit.SECONDS
    pair = window[-policy.regression.persistent_confirmations :]
    repeated = None
    if len(pair) == policy.regression.persistent_confirmations:
        repeated = consensus(_failure_pair(samples) for samples in comparisons_by_date(pair))
    failures = measured_set_refs(
        item
        for item in chain.from_iterable(day.observations for day in pair)
        if item.assessment.minimum_failure is True
    )
    trials = ()
    if len(window) > policy.regression.baseline_observations:
        trials = tuple(_trial(samples, timed, policy) for samples in comparisons_by_date(window))
    status = consensus((trial.status for trial in trials), Regression.UNKNOWN)
    return RegressionAnalysis(
        status, trials, repeated, failures, bool(trials) and status is Regression.UNKNOWN
    )
