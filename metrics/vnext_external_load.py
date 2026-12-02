"""Ordinary one-step proposals backed by complete or independent set evidence."""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import chain, pairwise

from metrics.vnext_performance import measured_set_refs
from metrics.vnext_proposal_evidence import (
    combine_refs,
    high_rir_witnesses,
    recorded_rir,
    required_measurements,
)
from metrics.vnext_regression import source_of
from models.progression_vnext.assessment import Regression
from models.progression_vnext.context import LoadProgrammingIntent
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.history import HistoryReason
from models.progression_vnext.history_assessment import EstablishmentStatus
from models.progression_vnext.performance import MeasuredSet, SlotDay
from models.progression_vnext.proposal import ProposalLimit, ProposedChange, ProposedSet
from models.progression_vnext.recommendation import Action, TargetStatus
from models.set_load import SetLoad


def external_setting_available(weight, equipment):
    settings = equipment.available_weights_kg
    return settings is None or any(Fraction(str(kg)) == Fraction(str(weight)) for kg in settings)


def _step(weight, equipment, cap, direction):
    current = Fraction(str(weight))
    increment = equipment.weight_increment_kg
    if current <= 0:
        return None, "external_weight_nonpositive"
    if increment is None:
        return None, "external_weight_step_missing"
    if not external_setting_available(weight, equipment):
        return None, "current_external_weight_unavailable"
    step = Fraction(str(increment))
    proposed = current + direction * step
    if proposed <= 0:
        return None, "proposed_external_weight_nonpositive"
    if step > current * Fraction(str(cap)):
        return None, "external_weight_change_cap_exceeded"
    if not external_setting_available(proposed, equipment):
        return None, "proposed_external_weight_unavailable"
    try:
        kg = float(proposed)
    except OverflowError:
        return None, "external_weight_step_unrepresentable"
    if Fraction(str(kg)) != proposed:
        return None, "external_weight_step_unrepresentable"
    return kg, None


@dataclass(frozen=True, slots=True)
class _LoadDay:
    performed_on: date
    executions: tuple[tuple[MeasuredSet, ...], ...]

    @property
    def vector(self):
        return tuple(item.loading.external_weight_kg for item in self.executions[-1])

    def slot(self, number):
        return SlotDay(self.performed_on, tuple(items[number - 1] for items in self.executions))

    @property
    def refs(self):
        return measured_set_refs(chain.from_iterable(self.executions))


def _check_day(day, prescription):
    if day.barriers:
        return None, day.barriers[0].code, day.barriers[0].evidence
    executions = []
    for execution in day.executions:
        required = required_measurements(execution, prescription.set_count)
        if not required:
            return None, "load_requires_complete_execution", execution.refs
        if any(item.loading.load_type != "external" for item in required):
            return None, "convention_setting_change_deferred", measured_set_refs(required)
        if any(
            item.quantity < prescription.target_max
            or item.assessment.rir_delta is None
            or item.assessment.rir_delta < 0
            for item in required
        ):
            return None, "load_requires_ceiling_and_reserve", measured_set_refs(required)
        executions.append(required)
    current = _LoadDay(day.history.performed_on, tuple(executions))
    if any(
        tuple(item.loading.external_weight_kg for item in items) != current.vector
        for items in current.executions
    ):
        return None, "working_load_vector_changed", current.refs
    return current, None, current.refs


def _load_window(days, prescription, policy):
    selected = []
    count = 0
    stop = None
    for day in reversed(days):
        count += len(day.executions)
        if count > policy.history.max_executions:
            break
        current, code, evidence = _check_day(day, prescription)
        if current is None or (selected and current.vector != selected[-1].vector):
            stop = ProposalLimit(
                Action.INCREASE_WEIGHT, code or "working_load_vector_changed", evidence
            )
            break
        selected.append(current)
        if HistoryReason.CONSECUTIVE_GAP in day.history.boundaries:
            stop = ProposalLimit(Action.INCREASE_WEIGHT, "consecutive_gap", day.refs)
            break
    return tuple(reversed(selected)), stop


def _confirm_load(window, prescription, policy):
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
                # The full-window gate already checked ceiling, reserve and matching loads.
                sources = high_rir_witnesses(days[:index], lambda item: True, policy.repetitions)
                if not sources:
                    return {}, ProposalLimit(
                        Action.INCREASE_WEIGHT,
                        "high_rir_load_corroboration_missing",
                        measured_set_refs(
                            chain.from_iterable(day.observations for day in days[: index + 1])
                        ),
                        number,
                    )
                witnesses.extend(sources)
        verified[number] = combine_refs(measured_set_refs(witnesses))
    return verified, None


def _target(number, weight, context, reason, refs):
    return ProposedSet(
        number,
        context.prescription.target_min,
        SetLoad("external", weight),
        context.prescription.target_rir,
        TargetStatus.ESTABLISHED,
        reason,
        refs,
    )


def external_increase(history, blocked_slots):
    selection = history.performance.history
    context, policy = selection.context, selection.policy
    window, stop = _load_window(history.performance.measured_days, context.prescription, policy)
    refs = combine_refs(*(day.refs for day in window))
    if len(window) < policy.load.confirmations:
        limit = ProposalLimit(Action.INCREASE_WEIGHT, "load_confirmation_dates_insufficient", refs)
        return None, EvidenceRefs(), (limit, stop) if stop is not None else (limit,)
    witnesses, limitation = _confirm_load(window, context.prescription, policy)
    if limitation is not None:
        return None, EvidenceRefs(), (limitation,)

    confirming = window[-policy.load.confirmations :]
    refs = combine_refs(*(day.refs for day in confirming))
    vector = confirming[-1].vector
    if len(set(vector)) == 1:
        action, reason = Action.INCREASE_WEIGHT, "complete_external_load_confirmation"
        candidates = tuple(range(1, len(vector) + 1))
        if blocked_slots:
            return None, refs, (ProposalLimit(action, "required_slot_increase_restricted", refs),)
    else:
        action, reason = Action.EQUALIZE_WEIGHT, "incidental_external_load_equalization"
        if any(current > previous for previous, current in pairwise(vector)):
            return None, refs, (ProposalLimit(action, "ascending_working_loads", refs),)
        if context.equipment.programming_intent is not LoadProgrammingIntent.INCIDENTAL:
            return (
                None,
                refs,
                (ProposalLimit(action, "incidental_mixed_load_intent_unverified", refs),),
            )
        candidates = tuple(number for number, weight in enumerate(vector, 1) if weight < vector[0])

    limits = []
    targets = []
    for number in candidates:
        slot_refs = measured_set_refs(
            chain.from_iterable(day.slot(number).observations for day in confirming)
        )
        weight, blocked = _step(
            vector[number - 1], context.equipment, policy.load.max_relative_increase, 1
        )
        if number in blocked_slots:
            blocked = "required_slot_increase_restricted"
        elif weight is not None and action is Action.EQUALIZE_WEIGHT and weight > vector[0]:
            blocked = "equalization_first_slot_anchor_exceeded"
        if blocked is not None:
            limits.append(ProposalLimit(action, blocked, slot_refs, number))
            if action is Action.INCREASE_WEIGHT:
                return None, refs, tuple(limits)
            continue
        targets.append(
            _target(number, weight, context, reason, combine_refs(slot_refs, witnesses[number]))
        )
        if action is Action.EQUALIZE_WEIGHT:
            break
    corroboration = combine_refs(*(witnesses[item.working_slot] for item in targets))
    change = (
        ProposedChange(action, reason, tuple(targets), refs, corroboration) if targets else None
    )
    return change, refs, tuple(limits)


def _reduction_baseline(slot, policy):
    attained = {
        source_of(item)
        for day in slot.window
        for item in day.observations
        if item.minimum_attained is True
    }
    return (
        slot.establishment.status is EstablishmentStatus.ESTABLISHED
        and all(
            trial.persistent
            and len(trial.shared) == policy.regression.persistent_confirmations
            and all(not item.severe for item in trial.shared)
            and attained.intersection(trial.shared[0].baseline.sets)
            for trial in slot.regression.trials
        )
        and bool(slot.regression.trials)
    )


def external_reduction(history):
    selection = history.performance.history
    context, policy = selection.context, selection.policy
    action = Action.REDUCE_WEIGHT
    targets = []
    limits = []
    for slot, measured in zip(history.slots, history.performance.slots, strict=True):
        if slot.regression.status is not Regression.PERSISTENT:
            continue
        refs = combine_refs(
            *(trial.shared[0].baseline for trial in slot.regression.trials if trial.shared),
            slot.regression.minimum_failure_evidence,
        )
        latest = measured.latest
        if latest is None or latest.setting is None or latest.loading.load_type != "external":
            code = "convention_setting_change_deferred"
        elif slot.regression.repeated_minimum_failures is not True:
            code = "repeated_minimum_failure_not_confirmed"
        elif not _reduction_baseline(slot, policy):
            code = "external_reduction_baseline_not_established"
        else:
            weight, code = _step(
                latest.loading.external_weight_kg,
                context.equipment,
                policy.load.max_relative_reduction,
                -1,
            )
        if code is not None:
            limits.append(ProposalLimit(action, code, refs, slot.working_slot))
            continue
        targets.append(
            _target(slot.working_slot, weight, context, "persistent_external_regression", refs)
        )
    if not targets:
        return None, tuple(limits)
    refs = combine_refs(*(target.evidence for target in targets))
    return ProposedChange(action, "persistent_external_regression", tuple(targets), refs), tuple(
        limits
    )
