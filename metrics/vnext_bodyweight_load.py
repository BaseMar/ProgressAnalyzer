"""Conditional setting changes at each slot's recorded reference mass."""

from fractions import Fraction
from itertools import chain

from metrics.vnext_load_confirmation import complete_load_confirmation
from metrics.vnext_performance import measured_set_refs
from metrics.vnext_proposal_evidence import (
    combine_refs,
    reduction_problem,
    reduction_refs,
    representable_setting,
    setting_available,
)
from metrics.vnext_regression import source_of
from models.progression_vnext.assessment import Regression
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.proposal import (
    ConditionalLoading,
    ProposalLimit,
    ProposedChange,
    ProposedSet,
)
from models.progression_vnext.recommendation import Action, TargetStatus
from models.set_load import SetLoad

BODYWEIGHT_CONVENTIONS = frozenset(("bodyweight", "assisted_bodyweight"))


def _conditional_target(item, context, reason, refs, cap, direction):
    observed = item.loading
    mass = observed.body_mass_kg
    if mass is None:
        return None, "body_mass_missing"
    if observed.assistance_kg is None:
        return None, "assistance_setting_unknown"
    added = Fraction(str(observed.external_weight_kg))
    assistance = Fraction(str(observed.assistance_kg))
    nominal = Fraction(str(mass)) + added - assistance
    if nominal <= 0:
        return None, "current_nominal_load_nonpositive"

    equipped = context.equipment
    assisted = observed.load_type == "assisted_bodyweight"
    if assisted:
        increment, settings = equipped.assistance_increment_kg, equipped.available_assistance_kg
        current, equipment_direction, label = assistance, -direction, "assistance"
    else:
        if direction > 0 and added == 0:
            return None, "unweighted_transition_requires_manual_confirmation"
        increment, settings = equipped.weight_increment_kg, equipped.available_weights_kg
        current, equipment_direction, label = added, direction, "added_weight"
    if increment is None:
        return None, f"{label}_step_missing"
    if not setting_available(current, settings):
        return None, f"current_{label}_unavailable"
    step = Fraction(str(increment))
    proposed = current + equipment_direction * step
    if proposed < 0:
        return None, f"proposed_{label}_negative"
    if assisted and proposed == 0:
        return None, "zero_assistance_requires_manual_confirmation"
    proposed_nominal = nominal + direction * step
    if proposed_nominal <= 0:
        return None, "proposed_nominal_load_nonpositive"
    if step > nominal * Fraction(str(cap)):
        return None, "nominal_load_change_cap_exceeded"
    if not setting_available(proposed, settings):
        return None, f"proposed_{label}_unavailable"
    kg = representable_setting(proposed)
    if kg is None:
        return None, f"{label}_step_unrepresentable"

    target_loading = SetLoad(
        observed.load_type,
        observed.external_weight_kg if assisted else kg,
        assistance_kg=kg if assisted else 0,
    )
    return ProposedSet(
        item.assessment.evidence.slot.number,
        context.prescription.target_min,
        target_loading,
        context.prescription.target_rir,
        TargetStatus.ESTABLISHED,
        reason,
        refs,
        ConditionalLoading(observed, source_of(item), nominal, proposed_nominal),
    ), None


def bodyweight_increase(history, convention, blocked_slots):
    selection = history.performance.history
    context, policy = selection.context, selection.policy
    assisted = convention == "assisted_bodyweight"
    action = Action.REDUCE_ASSISTANCE if assisted else Action.INCREASE_WEIGHT
    confirming, witnesses, limits = complete_load_confirmation(
        history.performance, convention, action
    )
    if not confirming:
        return None, EvidenceRefs(), limits
    refs = combine_refs(*(day.refs for day in confirming))
    if blocked_slots:
        return None, refs, (ProposalLimit(action, "required_slot_increase_restricted", refs),)
    reason = (
        "complete_assisted_load_confirmation"
        if assisted
        else "complete_weighted_bodyweight_confirmation"
    )
    targets = []
    for number, item in enumerate(confirming[-1].executions[-1], 1):
        slot_refs = measured_set_refs(
            chain.from_iterable(day.slot(number).observations for day in confirming)
        )
        evidence = combine_refs(slot_refs, witnesses[number])
        target, problem = _conditional_target(
            item, context, reason, evidence, policy.load.max_relative_increase, 1
        )
        if problem is not None:
            return None, refs, (ProposalLimit(action, problem, evidence, number),)
        targets.append(target)
    return (
        ProposedChange(action, reason, tuple(targets), refs, combine_refs(*witnesses.values())),
        refs,
        (),
    )


def bodyweight_reductions(history):
    selection = history.performance.history
    context, policy = selection.context, selection.policy
    targets = {}
    limits = []
    for slot, measured in zip(history.slots, history.performance.slots, strict=True):
        item = measured.latest
        if (
            slot.regression.status is not Regression.PERSISTENT
            or item is None
            or item.loading is None
            or item.loading.load_type not in BODYWEIGHT_CONVENTIONS
        ):
            continue
        assisted = item.loading.load_type == "assisted_bodyweight"
        action = Action.INCREASE_ASSISTANCE if assisted else Action.REDUCE_WEIGHT
        reason = (
            "persistent_assisted_regression"
            if assisted
            else "persistent_weighted_bodyweight_regression"
        )
        refs = reduction_refs(slot)
        problem = reduction_problem(slot, policy, "bodyweight_reduction_baseline_not_established")
        if problem is None:
            required_sources = set(refs.sets)
            if any(
                measure.nominal_load_kg is None or measure.nominal_load_kg <= 0
                for day in slot.window
                for measure in day.observations
                if source_of(measure) in required_sources
            ):
                problem = "regression_nominal_load_unverified"
            else:
                target, problem = _conditional_target(
                    item, context, reason, refs, policy.load.max_relative_reduction, -1
                )
        if problem is not None:
            limits.append(ProposalLimit(action, problem, refs, slot.working_slot))
            continue
        targets.setdefault(action, []).append(target)
    return tuple(
        ProposedChange(
            action, items[0].reason, tuple(items), combine_refs(*(t.evidence for t in items))
        )
        for action, items in targets.items()
    ), tuple(limits)
