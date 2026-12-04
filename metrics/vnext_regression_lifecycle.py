"""Baseline establishment and C21 safety across direct-comparison resets."""

from dataclasses import dataclass, replace
from itertools import chain

from metrics.vnext_performance import (
    measured_set_refs,
    slot_comparison_problem,
    slot_comparison_window,
    slot_settings_problem,
)
from metrics.vnext_regression import assess_regression, drop_from, source_of
from models.progression_vnext.assessment import Regression, Restriction, RestrictionScope
from models.progression_vnext.context import HistoricalPhase, MeasurementUnit
from models.progression_vnext.evidence import EvidenceClass, EvidenceRefs
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.history_assessment import (
    BaselineDrop,
    EstablishmentAnalysis,
    EstablishmentStatus,
    ManualSettingChange,
    SevereAnalysis,
    SevereStatus,
)
from models.progression_vnext.performance import MeasuredSet, MeasurementState, SlotDay


def _slot_limit(code, slot, refs):
    return Restriction(code, RestrictionScope.SET, refs, slot)


def _ordinary_sets(day, slot, policy, *, reference_reason=None):
    reference = (
        reference_reason is not None
        and bool(day.barriers)
        and all(reason.code == reference_reason for reason in day.barriers)
    )
    if day.barriers and not reference:
        return ()
    records = tuple(item.slot(slot) for item in day.executions)
    for item in records:
        if item is None:
            return ()
        problem = slot_comparison_problem(item)
        if problem is None:
            continue
        evidence = item.assessment.evidence
        source = evidence.observation.source
        if not (
            reference
            and problem == "set_evidence_not_comparable"
            and evidence.classification is EvidenceClass.REFERENCE_ONLY
            and evidence.interpretation.kind in ("working", "timed")
            and (
                source.set_id is not None
                or (
                    source.execution.occurrence_id is not None
                    and source.recorded_ordinal is not None
                )
            )
            and (item.loading.load_type == "external" or item.loading.body_mass_kg is not None)
        ):
            return ()
    return () if slot_settings_problem(records[-1], records, policy) else records


def _expired_severe_coverage_needs_review(days, slot, latest, timed, policy):
    """Screen for a lost severe baseline without confirming regression from old records."""
    for end, day in enumerate(days):
        records = _ordinary_sets(day, slot, policy, reference_reason=HistoryReason.EXPIRED)
        if not records:
            continue
        considered = records
        predecessors = 0
        includes_expired = bool(day.barriers)
        newest = day.history.performed_on
        oldest = newest
        start = max(0, end - policy.history.max_executions + 1)
        for earlier, following in zip(
            reversed(days[start:end]), reversed(days[start + 1 : end + 1]), strict=True
        ):
            if HistoryReason.DELOAD_RESET in following.history.boundaries:
                break
            earlier_date = earlier.history.performed_on
            if (oldest - earlier_date).days > policy.history.max_consecutive_gap_days or (
                newest - earlier_date
            ).days > policy.history.max_age_days:
                break
            before = _ordinary_sets(earlier, slot, policy, reference_reason=HistoryReason.EXPIRED)
            combined = (*before, *considered)
            if (
                not before
                or len(combined) > policy.history.max_executions
                or slot_settings_problem(records[-1], combined, policy)
            ):
                break
            predecessors += 1
            includes_expired |= bool(earlier.barriers)
            considered, oldest = combined, earlier_date
        if not includes_expired or predecessors < policy.regression.baseline_observations:
            continue
        # A maximum bounds any eligible median, including a shared baseline.
        # It can flag uncertainty, but cannot establish a historical incident.
        upper_bound = max(
            item.assessment.duration_seconds if timed else item.assessment.estimated_capacity
            for item in considered[: -len(records)]
        )
        if not any(drop_from(upper_bound, item, timed, policy)[-1] for item in records):
            continue
        if (
            not latest
            or slot_settings_problem(latest[-1], (*considered, *latest), policy)
            or any(drop_from(upper_bound, item, timed, policy)[-1] for item in latest)
        ):
            return True
    return False


def _prior_prescription_comparisons(days, slot, policy):
    """Replay the latest intact prior prescription with a bounded window at each date."""
    history = []
    context = None
    for day in reversed(days):
        records = _ordinary_sets(
            day, slot, policy, reference_reason=HistoryReason.PRESCRIPTION_CHANGED
        )
        if not records:
            break
        contexts = {
            replace(item.observation.evidence.event.context, scheduled_date=None)
            for item in day.executions
        }
        if len(contexts) != 1:
            break
        (source,) = contexts
        if context is not None and context != source:
            break
        context = source
        history.append(SlotDay(day.history.performed_on, records))
        if day.history.comparison_boundary is not None:
            break
    history.reverse()
    for end, day in enumerate(history, 1):
        window = []
        measurements = ()
        for earlier in reversed(history[max(0, end - policy.history.max_executions) : end]):
            combined = (*earlier.observations, *measurements)
            if len(combined) > policy.history.max_executions or slot_settings_problem(
                combined[-1], combined, policy
            ):
                break
            measurements = combined
            window.append(earlier)
        yield day.observations, tuple(reversed(window))


def _manual_change(older, newer, changes):
    before, after = older[-1], newer[0]
    return (
        before.loading.load_type == after.loading.load_type
        and before.setting != after.setting
        and ManualSettingChange(source_of(before), source_of(after)) in changes
    )


def assess_establishment(days, slot, policy, changes):
    failures = []
    blocked = None
    have_measurement = False
    consecutive = True
    previous = ()
    setting_run = ()
    count = 0
    for day in reversed(days):
        count += len(day.executions)
        if count > policy.history.max_executions:
            break
        records = _ordinary_sets(day, slot, policy)
        if not records:
            blocked = _slot_limit("establishment_evidence_interrupted", slot, day.refs)
            break
        if previous and records[-1].setting != previous[0].setting:
            if not _manual_change(records, previous, changes):
                blocked = _slot_limit(
                    "establishment_setting_change_unverified",
                    slot,
                    measured_set_refs((*records, *previous)),
                )
                break
            setting_run = ()
        combined = (*records, *setting_run)
        if slot_settings_problem(combined[-1], combined, policy):
            blocked = _slot_limit(
                "establishment_loading_context_changed", slot, measured_set_refs(combined)
            )
            break
        setting_run, previous = combined, records
        have_measurement = True
        flags = {item.assessment.minimum_failure for item in records}
        attained = {item.minimum_attained for item in records}
        if attained == {True}:
            return EstablishmentAnalysis(
                EstablishmentStatus.ESTABLISHED,
                measured_set_refs(records),
                measured_set_refs(chain.from_iterable(reversed(failures))),
            )
        if None in flags or None in attained or len(flags) > 1 or len(attained) > 1:
            blocked = _slot_limit(
                "establishment_minimum_unresolved", slot, measured_set_refs(records)
            )
            break
        if consecutive and flags == {True}:
            failures.append(records)
        else:
            consecutive = False
        if HistoryReason.DELOAD_RESET in day.history.boundaries:
            break
        if HistoryReason.CONSECUTIVE_GAP in day.history.boundaries:
            blocked = _slot_limit("establishment_gap", slot, day.refs)
            break
    if blocked is not None:
        status = EstablishmentStatus.UNRESOLVED
    elif len(failures) >= policy.regression.starting_failure_confirmations:
        status = EstablishmentStatus.REPEATED_FAILURE
    elif failures:
        status = EstablishmentStatus.ONE_FAILURE
    else:
        status = (
            EstablishmentStatus.NO_BASELINE if have_measurement else EstablishmentStatus.UNKNOWN
        )
    return EstablishmentAnalysis(
        status,
        failures=measured_set_refs(chain.from_iterable(reversed(failures))),
        limitation=blocked,
    )


@dataclass(frozen=True, slots=True)
class _Incident:
    drop: BaselineDrop
    original: tuple[MeasuredSet, ...]
    onset: tuple[MeasuredSet, ...]
    last_trusted: tuple[MeasuredSet, ...]
    confirmed: bool


def _recover(incident, records, previous, timed, policy, changes):
    if not records:
        return incident
    last = source_of(incident.last_trusted[-1]).execution.performed_on
    current = source_of(records[0]).execution.performed_on
    if (current - last).days > policy.history.max_consecutive_gap_days:
        return incident
    same = records[-1].setting == incident.original[-1].setting
    if same:
        if len(incident.original) + len(records) > policy.history.max_executions:
            return incident
        if slot_settings_problem(records[-1], (*incident.original, *records), policy):
            return incident
        recovered = all(
            item.minimum_attained is True
            and not drop_from(incident.drop.baseline_median, item, timed, policy)[-1]
            for item in records
        )
    else:
        old = incident.last_trusted
        already_trusted = old[-1].setting == records[-1].setting and not slot_settings_problem(
            records[-1], (*old, *records), policy
        )
        observed_transition = previous == old and _manual_change(old, records, changes)
        if not already_trusted and not observed_transition:
            return incident
        recovered = all(item.minimum_attained is True for item in records)
    return None if recovered else replace(incident, last_trusted=records)


def _unavailable_boundary(day, slot):
    """Keep lost context visible without using its measurements as a baseline."""
    for execution in day.executions:
        relevant = any(
            reason in execution.observation.reasons
            for reason in (
                HistoryReason.EXPIRED,
                HistoryReason.ORDER_CHANGED,
                HistoryReason.PRESCRIPTION_CHANGED,
                HistoryReason.UNIT_CHANGED,
            )
        )
        item = execution.slot(slot)
        if (
            relevant
            and item is not None
            and item.quantity_state is MeasurementState.VALID
            and item.reserve_state in (MeasurementState.VALID, MeasurementState.NOT_APPLICABLE)
            and item.setting is not None
            and execution.observation.evidence.event.context.phase
            in (HistoricalPhase.NORMAL, HistoricalPhase.ORDINARY_UNCONFIGURED)
        ):
            return True
    return False


def _severe_by_date(finding):
    """Assess both declines against the shared baseline on persistent trials."""
    trials = [
        tuple(
            drop for drop in (trial.shared if trial.persistent else (trial.single,)) if drop.severe
        )
        for trial in finding.trials
    ]
    dates = sorted({drop.latest.execution.performed_on for trial in trials for drop in trial})
    for day in dates:
        alternatives = [
            tuple(drop for drop in trial if drop.latest.execution.performed_on == day)
            for trial in trials
        ]
        confirmed = all(alternatives)
        for drop in dict.fromkeys(chain.from_iterable(alternatives)):
            yield drop, confirmed


def _track_severe(comparisons, unit, policy, changes):
    incidents = []
    resolved = []
    recoveries = []
    previous = ()
    seen = {}
    timed = unit is MeasurementUnit.SECONDS
    for records, window in comparisons:
        if not records:
            previous = ()
            continue
        finding = assess_regression(window, unit, policy)
        by_date = {group.performed_on: group.observations for group in window}
        for drop, confirmed in _severe_by_date(finding):
            if drop in seen and (seen[drop] or not confirmed):
                continue
            seen[drop] = confirmed
            incidents = [item for item in incidents if item.drop != drop]
            baseline_dates = {source.execution.performed_on for source in drop.baseline.sets}
            original = tuple(
                item
                for date_group in window
                if date_group.performed_on in baseline_dates
                for item in date_group.observations
            )
            onset = by_date[drop.latest.execution.performed_on]
            incidents.append(_Incident(drop, original, onset, onset, confirmed))
        remaining = []
        current_date = source_of(records[0]).execution.performed_on
        for incident in incidents:
            if incident.drop.latest.execution.performed_on == current_date:
                remaining.append(incident)
                continue
            checked = _recover(incident, records, previous, timed, policy, changes)
            if checked is None:
                if incident.confirmed:
                    resolved.append(incident.drop)
                    recoveries.extend(records)
            else:
                remaining.append(checked)
        incidents = remaining
        previous = records
    return incidents, resolved, recoveries, previous


def _ordinary_comparisons(days, records_by_day, slot, policy):
    for index, (day, records) in enumerate(zip(days, records_by_day, strict=True), 1):
        if records:
            window, _ = slot_comparison_window(days[:index], slot, policy)
            yield records, window
        # A deload neither confirms recovery nor establishes a new ordinary load.
        elif not day.barriers or any(item.code != HistoryReason.DELOAD for item in day.barriers):
            yield (), ()


def assess_severe(days, slot, unit, policy, changes, latest_regression):
    records_by_day = tuple(_ordinary_sets(day, slot, policy) for day in days)
    incidents, resolved, recoveries, previous = _track_severe(
        _ordinary_comparisons(days, records_by_day, slot, policy), unit, policy, changes
    )
    unavailable = tuple(
        day
        for day, records in zip(days, records_by_day, strict=True)
        if not records and _unavailable_boundary(day, slot)
    )
    known_dates = sum(bool(records) for records in records_by_day)

    confirmed = tuple(item.drop for item in incidents if item.confirmed)
    uncertain = tuple(item for item in incidents if not item.confirmed)
    limits = []
    if uncertain:
        limits.append(
            _slot_limit(
                "severe_same_day_evidence_disagrees",
                slot,
                measured_set_refs(
                    dict.fromkeys(
                        measurement
                        for item in uncertain
                        for measurement in (*item.original, *item.onset)
                    )
                ),
            )
        )
    # Expired or revised history is a coverage limitation, never a new diagnosis.
    # A mature current window alone cannot prove recovery from lost evidence.
    if unavailable and len(unavailable) + known_dates > policy.regression.baseline_observations:
        refs = EvidenceRefs(tuple(source for day in unavailable for source in day.refs.executions))
        limits.append(_slot_limit("severe_history_outside_comparable_context", slot, refs))
    if confirmed:
        status = SevereStatus.UNRESOLVED
    elif uncertain:
        status = SevereStatus.BASELINE_REVIEW
    elif resolved:
        status = SevereStatus.RECOVERED
    elif limits and (
        _expired_severe_coverage_needs_review(
            days,
            slot,
            previous
            if latest_regression is not Regression.UNKNOWN
            and all(item.minimum_attained is True for item in previous)
            else (),
            unit is MeasurementUnit.SECONDS,
            policy,
        )
        or (
            not previous
            and _track_severe(
                _prior_prescription_comparisons(days, slot, policy), unit, policy, changes
            )[0]
        )
    ):
        status = SevereStatus.BASELINE_REVIEW
    elif latest_regression is Regression.UNKNOWN:
        status = SevereStatus.UNKNOWN
    else:
        status = SevereStatus.NOT_ESTABLISHED
    return SevereAnalysis(
        status,
        confirmed,
        tuple(resolved),
        measured_set_refs(dict.fromkeys(recoveries)),
        tuple(limits),
    )
