"""Ordinary one-step proposals backed by complete or independent set evidence."""

from fractions import Fraction
from itertools import chain, pairwise

from metrics.vnext_load_confirmation import complete_load_confirmation
from metrics.vnext_performance import measured_set_refs
from metrics.vnext_proposal_evidence import (
    combine_refs,
    reduction_problem,
    reduction_refs,
    representable_setting,
    setting_available,
)
from models.progression_vnext.assessment import Regression
from models.progression_vnext.context import LoadProgrammingIntent
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.proposal import ProposalLimit, ProposedChange, ProposedSet
from models.progression_vnext.recommendation import Action, TargetStatus
from models.set_load import SetLoad


def external_setting_available(weight, equipment):
    return setting_available(weight, equipment.available_weights_kg)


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
    kg = representable_setting(proposed)
    return (kg, None) if kg is not None else (None, "external_weight_step_unrepresentable")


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
    confirming, witnesses, limits = complete_load_confirmation(
        history.performance, "external", Action.INCREASE_WEIGHT
    )
    if not confirming:
        return None, EvidenceRefs(), limits
    refs = combine_refs(*(day.refs for day in confirming))
    vector = tuple(setting[1] for setting in confirming[-1].vector)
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


def external_reduction(history):
    selection = history.performance.history
    context, policy = selection.context, selection.policy
    action = Action.REDUCE_WEIGHT
    targets = []
    limits = []
    for slot, measured in zip(history.slots, history.performance.slots, strict=True):
        if slot.regression.status is not Regression.PERSISTENT:
            continue
        latest = measured.latest
        if (
            latest is not None
            and latest.loading is not None
            and latest.loading.load_type != "external"
        ):
            continue
        refs = reduction_refs(slot)
        if latest is None or latest.setting is None:
            code = "convention_setting_change_deferred"
        else:
            code = reduction_problem(slot, policy, "external_reduction_baseline_not_established")
            if code is None:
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
