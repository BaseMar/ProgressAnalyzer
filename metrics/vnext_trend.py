"""Trend signals and the approved designated plateau windows."""

from itertools import chain, pairwise

from metrics.vnext_performance import measured_set_refs
from metrics.vnext_regression import comparisons_by_date, consensus, exact_median
from models.progression_vnext.assessment import Regression, Trend
from models.progression_vnext.context import MeasurementUnit
from models.progression_vnext.history_assessment import (
    PerformanceMedian,
    PlateauWindow,
    TrendAnalysis,
    TrendComparison,
)


def _medians(samples, timed):
    return PerformanceMedian(
        exact_median(item.quantity for item in samples),
        None
        if timed
        else exact_median(item.assessment.evidence.observation.rir for item in samples),
        None if timed else exact_median(item.assessment.estimated_capacity for item in samples),
    )


def _direction(change):
    if change > 0:
        return Trend.IMPROVING
    if change < 0:
        return Trend.DECLINING
    return Trend.STABLE


def _repetition_signal(samples, later, earlier_stats, later_stats, policy):
    reps = later_stats.quantity - earlier_stats.quantity
    reserve = later_stats.reserve - earlier_stats.reserve
    capacity = later_stats.capacity - earlier_stats.capacity
    minimum_capacity_gain = policy.plateau.capacity_improvement
    if reps * reserve < 0 or any(
        (item.quantity - earlier_stats.quantity)
        * (item.assessment.evidence.observation.rir - earlier_stats.reserve)
        < 0
        for item in later
    ):
        corroborated = len(later) == 2 and all(
            item.assessment.estimated_capacity - earlier_stats.capacity >= minimum_capacity_gain
            and item.assessment.rir_delta is not None
            and item.assessment.rir_delta >= 0
            for item in later
        )
        return (Trend.IMPROVING, True) if corroborated else (Trend.AMBIGUOUS, None)
    if len(samples) == 3:
        # Short repetition histories have no approved plateau split. Report
        # direction only when the observed changes agree across those dates.
        directions = {
            _direction(new - old)
            for first, last in pairwise(samples)
            for old, new in (
                (first.quantity, last.quantity),
                (
                    first.assessment.evidence.observation.rir,
                    last.assessment.evidence.observation.rir,
                ),
            )
        } - {Trend.STABLE}
        return (consensus(directions, Trend.AMBIGUOUS) if directions else Trend.STABLE), None
    improved = (
        reps >= policy.plateau.repetition_improvement and reserve >= 0
    ) or capacity >= minimum_capacity_gain
    return _direction(capacity), improved


def _comparison(samples, timed, policy):
    shorter = len(samples) == 3
    earlier = samples[:1] if timed and shorter else samples[:2]
    later = samples[-1:] if shorter else samples[-2:]
    first, last = _medians(earlier, timed), _medians(later, timed)
    if timed:
        increase = last.quantity - first.quantity
        trend = _direction(increase)
        improved = increase >= policy.timed.plateau_improvement_seconds if not shorter else None
    else:
        trend, improved = _repetition_signal(samples, later, first, last, policy)
    return TrendComparison(
        first,
        last,
        measured_set_refs(earlier),
        measured_set_refs(later),
        trend,
        improved,
    )


def compare_trend_window(window, unit, policy):
    """Compare the designated groups of a window with at least three dates."""
    return tuple(
        _comparison(samples, unit is MeasurementUnit.SECONDS, policy)
        for samples in comparisons_by_date(window)
    )


def assess_trend(window, unit, policy):
    if len(window) < policy.history.trend_executions:
        return TrendAnalysis(Trend.UNKNOWN)
    comparisons = compare_trend_window(window, unit, policy)
    trend = consensus((item.trend for item in comparisons), Trend.AMBIGUOUS)
    improvement = consensus(item.plateau_improvement for item in comparisons)
    return TrendAnalysis(trend, comparisons, improvement)


def assess_plateau_window(window, count, minimum_span, regression, ceiling, unit, policy):
    designated = window[-count:]
    span = (designated[-1].performed_on - designated[0].performed_on).days if designated else None
    refs = measured_set_refs(chain.from_iterable(day.observations for day in designated))
    established = None
    trend = TrendAnalysis(Trend.UNKNOWN)
    if len(designated) == count and span >= minimum_span:
        trend = assess_trend(designated, unit, policy)
        if ceiling is True or regression not in (Regression.NONE, Regression.UNKNOWN):
            established = False
        elif (
            ceiling is False
            and regression is Regression.NONE
            and trend.status not in (Trend.UNKNOWN, Trend.AMBIGUOUS)
        ):
            if trend.plateau_improvement is not None:
                established = not trend.plateau_improvement
    return PlateauWindow(count, minimum_span, len(designated), span, refs, trend, established)
