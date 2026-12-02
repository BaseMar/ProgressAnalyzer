"""Complete ordinary setting confirmations from actual grouped executions."""

from dataclasses import dataclass
from datetime import date
from itertools import chain

from metrics.vnext_performance import measured_set_refs, slot_settings_problem
from metrics.vnext_proposal_evidence import (
    combine_refs,
    high_rir_witnesses,
    recorded_rir,
    required_measurements,
)
from models.progression_vnext.context import MeasurementUnit
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.performance import MeasuredSet, SlotDay
from models.progression_vnext.proposal import ProposalLimit


@dataclass(frozen=True, slots=True)
class CompleteLoadDay:
    performed_on: date
    executions: tuple[tuple[MeasuredSet, ...], ...]

    @property
    def vector(self):
        return tuple(item.setting for item in self.executions[-1])

    def slot(self, number):
        return SlotDay(self.performed_on, tuple(items[number - 1] for items in self.executions))

    @property
    def refs(self):
        return measured_set_refs(chain.from_iterable(self.executions))


def _check_day(day, prescription, convention):
    if day.barriers:
        return None, day.barriers[0].code, day.barriers[0].evidence
    executions = []
    timed = prescription.unit is MeasurementUnit.SECONDS
    for execution in day.executions:
        required = required_measurements(execution, prescription.set_count)
        if not required:
            if convention != "external":
                for number in range(1, prescription.set_count + 1):
                    item = execution.slot(number)
                    if item is None or item.loading is None or item.loading.load_type != convention:
                        continue
                    if item.loading.assistance_kg is None:
                        return None, "assistance_setting_unknown", measured_set_refs((item,))
                    if item.loading.body_mass_kg is None:
                        return None, "body_mass_missing", measured_set_refs((item,))
            return None, "load_requires_complete_execution", execution.refs
        refs = measured_set_refs(required)
        if any(item.loading.load_type != convention for item in required):
            return None, "working_load_convention_changed", refs
        if timed:
            if any(item.quantity < prescription.target_max for item in required):
                return None, "timed_load_requires_ceiling", refs
        elif any(
            item.quantity < prescription.target_max
            or item.assessment.rir_delta is None
            or item.assessment.rir_delta < 0
            for item in required
        ):
            return None, "load_requires_ceiling_and_reserve", refs
        if (timed or convention != "external") and len({item.setting for item in required}) != 1:
            code = "unequal_timed_working_loads" if timed else "unequal_bodyweight_settings"
            return None, code, refs
        if convention != "external":
            if any(item.nominal_load_kg <= 0 for item in required):
                return None, "current_nominal_load_nonpositive", refs
        executions.append(required)
    current = CompleteLoadDay(day.history.performed_on, tuple(executions))
    if any(tuple(item.setting for item in items) != current.vector for items in current.executions):
        return None, "working_load_vector_changed", current.refs
    return current, None, current.refs


def _mass_problem(window, policy):
    latest = window[-1].executions[-1]
    for number, item in enumerate(latest, 1):
        records = tuple(chain.from_iterable(day.slot(number).observations for day in window))
        problem = slot_settings_problem(item, records, policy)
        if problem is not None:
            return problem, measured_set_refs(records)
    return None, EvidenceRefs()


def _load_window(days, prescription, policy, convention, action):
    selected = []
    count = 0
    stop = None
    for day in reversed(days):
        count += len(day.executions)
        if count > policy.history.max_executions:
            break
        current, code, evidence = _check_day(day, prescription, convention)
        if current is None or (selected and current.vector != selected[-1].vector):
            stop = ProposalLimit(action, code or "working_load_vector_changed", evidence)
            break
        if convention != "external":
            problem, evidence = _mass_problem((current, *reversed(selected)), policy)
            if problem is not None:
                stop = ProposalLimit(action, problem, evidence)
                break
        selected.append(current)
        if HistoryReason.CONSECUTIVE_GAP in day.history.boundaries:
            stop = ProposalLimit(action, "consecutive_gap", day.refs)
            break
    return tuple(reversed(selected)), stop


def _confirm_load(window, prescription, policy, action):
    first = len(window) - policy.load.confirmations
    verified = {}
    for number in range(1, prescription.set_count + 1):
        days = tuple(day.slot(number) for day in window)
        witnesses = []
        for index in range(first, len(days)):
            observations = days[index].observations
            if any(
                recorded_rir(item) > policy.repetitions.high_rir_threshold for item in observations
            ):
                # The full-window gate already checked ceiling, reserve, settings and masses.
                sources = high_rir_witnesses(days[:index], lambda item: True, policy.repetitions)
                if not sources:
                    return {}, ProposalLimit(
                        action,
                        "high_rir_load_corroboration_missing",
                        measured_set_refs(
                            chain.from_iterable(day.observations for day in days[: index + 1])
                        ),
                        number,
                    )
                witnesses.extend(sources)
        verified[number] = combine_refs(measured_set_refs(witnesses))
    return verified, None


def complete_load_confirmation(performance, convention, action):
    """Return qualifying actual date groups and separate high-reserve witnesses."""
    context, policy = performance.history.context, performance.history.policy
    window, stop = _load_window(
        performance.measured_days, context.prescription, policy, convention, action
    )
    if len(window) < policy.load.confirmations:
        refs = combine_refs(*(day.refs for day in window))
        limit = ProposalLimit(action, "load_confirmation_dates_insufficient", refs)
        return (), {}, (limit, stop) if stop is not None else (limit,)
    if context.prescription.unit is MeasurementUnit.SECONDS:
        witnesses = {
            number: EvidenceRefs() for number in range(1, context.prescription.set_count + 1)
        }
        return window[-policy.load.confirmations :], witnesses, ()
    witnesses, limitation = _confirm_load(window, context.prescription, policy, action)
    if limitation is not None:
        # A clipped mass window can explain why corroboration was unavailable.
        if stop is not None and stop.reason == "body_mass_spread_exceeded":
            return (), {}, (limitation, stop)
        return (), {}, (limitation,)
    return window[-policy.load.confirmations :], witnesses, ()
