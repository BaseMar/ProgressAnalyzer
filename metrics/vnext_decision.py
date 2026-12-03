"""Resolve isolated vNext proposals into exercise and set decisions."""

from dataclasses import replace
from fractions import Fraction

from metrics.vnext_adaptation import adapt_baseline, settings_available
from metrics.vnext_decision_text import MESSAGES, explanation, reason_text
from metrics.vnext_manual_preview import preview_scope
from metrics.vnext_ordinary_proposals import propose_ordinary_progression
from metrics.vnext_phase_proposals import propose_phase_progression
from metrics.vnext_proposal_evidence import combine_refs, required_measurements
from models.progression import SetGoal
from models.progression_vnext.assessment import Plateau, Regression, Restriction, RestrictionScope
from models.progression_vnext.context import MeasurementUnit, ScheduledPhase
from models.progression_vnext.evidence import EvidenceClass, EvidenceRefs
from models.progression_vnext.history_assessment import HistoryAnalysis
from models.progression_vnext.performance import MeasurementState
from models.progression_vnext.phase_proposal import DeloadReserveOverride, PhaseProposalKind
from models.progression_vnext.proposal import ProposalLimit, ProposalScope
from models.progression_vnext.recommendation import (
    Action,
    Confidence,
    Decision,
    DecisionEvidence,
    ExerciseDecision,
    Notice,
    PhaseEvidence,
    ReductionDimension,
    ReserveBand,
    SetTarget,
    TargetStatus,
)
from models.set_load import SetLoad

_CRITICAL = (
    "proposal_context_mismatch",
    "exercise_identity_unverified",
    "duplicate_conflict",
    "ambiguous_occurrence",
    "unattributed_occurrence",
    "observation_order_unresolved",
    "ordinary_source_order_unresolved",
    "unit_changed",
)
_SEVERE = ("unresolved_severe_regression", "severe_history_needs_baseline_review")
_REVIEW = ("expired", "continuation_gap_exceeded", "omission")
_UNKNOWN = ("no_history", "unknown_phase", "unknown_prescription", "order_unknown")
_QUANTITY = (Action.INCREASE_REPS, Action.INCREASE_TIME)
_LOAD = (Action.INCREASE_WEIGHT, Action.REDUCE_ASSISTANCE, Action.EQUALIZE_WEIGHT)
_REDUCTION = (Action.REDUCE_WEIGHT, Action.INCREASE_ASSISTANCE)
_UNAVAILABLE = (Action.MANUAL_REVIEW, Action.INSUFFICIENT_DATA, Action.ESTABLISH_BASELINE)


def _execution_key(source):
    return (
        source.performed_on,
        source.start_time is None,
        source.start_time.isoformat() if source.start_time is not None else "",
        source.session_id,
        source.occurrence_id or 0,
        source.actual_exercise_id or 0,
    )


def _evidence(*refs):
    combined = combine_refs(*refs)
    return EvidenceRefs(
        tuple(
            sorted(
                set(combined.executions).union(ref.execution for ref in combined.sets),
                key=_execution_key,
            )
        ),
        tuple(
            sorted(
                combined.sets,
                key=lambda source: (
                    _execution_key(source.execution),
                    source.recorded_ordinal or 0,
                    source.set_id or 0,
                ),
            )
        ),
    )


def _refs_for_slot(refs, number, records):
    sources = tuple(
        ref
        for ref in refs.sets
        if ref in records and records[ref].assessment.evidence.slot.number == number
    )
    return _evidence(EvidenceRefs(tuple(ref.execution for ref in sources), sources))


def _regression(slots, *, severe=False):
    drops = (
        (drop for slot in slots for drop in slot.severe.unresolved)
        if severe
        else (
            drop
            for slot in slots
            if slot.regression.status not in (Regression.UNKNOWN, Regression.NONE)
            for trial in slot.regression.trials
            for drop in (trial.shared if trial.persistent else (trial.single,))
        )
    )
    return DecisionEvidence(
        regression=tuple(dict.fromkeys(drops)),
        minimum_failures=_evidence(*(slot.regression.minimum_failure_evidence for slot in slots))
        if not severe
        else EvidenceRefs(),
    )


def _first_limit(limits, codes):
    for code in codes:
        refs = tuple(item.evidence for item in limits if item.reason == code)
        if refs:
            return ProposalLimit(None, code, _evidence(*refs))
    return None


def _exercise_limits(analysis):
    return tuple(
        ProposalLimit(None, entry.code, entry.evidence)
        for entry in analysis.restrictions
        if entry.scope is RestrictionScope.EXERCISE
    )


def _make_decision(context, action, code, refs, confidence, details=DecisionEvidence(), **facts):
    refs = _evidence(refs)
    return Decision(
        action,
        str(code),
        explanation(code, context.prescription.unit, details, refs, **facts),
        confidence,
        refs,
        details,
    )


def _target_original(target, records):
    # The proposal attaches the usable source for this individual slot.
    eligible = [
        records[ref]
        for ref in _evidence(target.evidence).sets
        if ref in records
        and records[ref].assessment.evidence.slot.number == target.working_slot
        and records[ref].quantity_state is MeasurementState.VALID
    ]
    return eligible[-1] if eligible else None


def _target_supported(target, context, records, *, deload=False):
    if (
        type(target.quantity) is not int
        or not 0 <= target.quantity <= context.prescription.target_max
        or not isinstance(target.loading, SetLoad)
        or not settings_available(target.loading, context.equipment)
        or target.target_rir != (None if deload else context.prescription.target_rir)
        or target.status not in (TargetStatus.ESTABLISHED, TargetStatus.PROVISIONAL)
        or not target.evidence.sets
        or any(
            ref not in records
            or ref.execution.actual_exercise_id != context.actual_exercise_id
            or ref.execution.performed_on > context.as_of
            or records[ref].assessment.evidence.slot.number != target.working_slot
            for ref in target.evidence.sets
        )
    ):
        return False
    original = _target_original(target, records)
    conditional = target.conditional_loading
    return (
        original is not None
        and original.setting is not None
        and original.loading.load_type == target.loading.load_type
        and original.assessment.evidence.classification is not EvidenceClass.EXCLUDED
        and (
            conditional is None
            or (
                conditional.reference_source in target.evidence.sets
                and records[conditional.reference_source].loading == conditional.original_loading
            )
        )
    )


def _setting(load):
    return load.load_type, load.external_weight_kg, load.assistance_kg


def _supported_baseline(target, context, records):
    if not _target_supported(target, context, records):
        return False
    original = _target_original(target, records)
    return _setting(target.loading) == original.setting and target.quantity <= original.quantity


def _target(
    context, proposed, action, records, details=DecisionEvidence(), *, reserve=None, reduction=None
):
    original = _target_original(proposed, records)
    conditional = proposed.conditional_loading
    inference = any(
        records[ref].assessment.evidence.interpretation.source not in ("explicit", "duration")
        for ref in proposed.evidence.sets
    )
    reserve_uncertainty = (
        action is Action.MAINTAIN
        and original.assessment.rir_delta is not None
        and original.assessment.rir_delta < 0
    )
    confidence = (
        Confidence.MEDIUM
        if conditional is not None
        or inference
        or reserve_uncertainty
        or proposed.reason == "verified_additional_reserve"
        else Confidence.HIGH
    )
    loading = proposed.loading
    goal = SetGoal(
        loading.external_weight_kg,
        proposed.quantity,
        proposed.quantity,
        context.prescription.unit.value,
        loading.load_type,
        loading.assistance_kg,
    )
    if reserve is None and proposed.target_rir is not None:
        reserve = ReserveBand(proposed.target_rir)
    if proposed.status is TargetStatus.PROVISIONAL and action not in (
        *_QUANTITY,
        *_LOAD,
        *_REDUCTION,
    ):
        details = replace(details, provisional_source=_evidence(proposed.evidence))
    if proposed.reason == "prior_compatible_missing_slot_source":
        action = Action.ESTABLISH_BASELINE
    decision = _make_decision(
        context,
        action,
        proposed.reason,
        proposed.evidence,
        confidence,
        details,
        goal=goal,
        reserve=reserve,
        original=original,
        conditional=conditional,
        reduction=reduction,
    )
    return SetTarget(
        proposed.working_slot,
        decision,
        proposed.status,
        Confidence.LOW if proposed.status is TargetStatus.PROVISIONAL else confidence,
        goal=goal,
        reserve=reserve,
        reference_body_mass_kg=conditional.reference_body_mass_kg
        if conditional is not None
        else None,
        reduction_dimension=reduction[0] if reduction is not None else None,
        relative_reduction=reduction[1] if reduction is not None else None,
    )


def _missing(context, number, action, code, refs, confidence, details=DecisionEvidence()):
    return SetTarget(
        number,
        _make_decision(context, action, code, refs, confidence, details),
        TargetStatus.MANUAL,
        Confidence.LOW,
    )


def _blocked(context, action, limit, *, details=DecisionEvidence()):
    confidence = Confidence.LOW if action is Action.INSUFFICIENT_DATA else Confidence.HIGH
    primary = _make_decision(context, action, limit.reason, limit.evidence, confidence, details)
    targets = tuple(
        _missing(context, number, action, limit.reason, limit.evidence, confidence)
        for number in range(1, context.prescription.set_count + 1)
    )
    return primary, targets


def _phase_metadata(phase):
    if phase.phase is None and phase.boundary is None and phase.kind is PhaseProposalKind.NONE:
        return None
    source = phase.source.observation.evidence.event if phase.source is not None else None
    return PhaseEvidence(
        phase.phase,
        phase.boundary,
        source.source if source else None,
        source.context if source else None,
        phase.source_cycle,
        _evidence(phase.fresh_baseline),
        phase.reserve_source,
        phase.source_age_days,
        phase.source_continuation_gap_days,
    )


def _phase_target_supported(item, context, phase, records):
    target = item.target
    if phase.kind is PhaseProposalKind.RETURN:
        return (
            target.status is TargetStatus.PROVISIONAL
            and item.reduction_dimension is None
            and item.relative_reduction is None
            and _supported_baseline(target, context, records)
        )
    if not _target_supported(target, context, records, deload=True):
        return False
    original = _target_original(target, records)
    policy = phase.history.performance.history.policy.deload
    if not isinstance(item.relative_reduction, Fraction) or not (
        Fraction(str(policy.min_reduction))
        <= item.relative_reduction
        <= Fraction(str(policy.max_reduction))
    ):
        return False
    if (
        context.prescription.unit is MeasurementUnit.REPS
        and original.loading.load_type == "external"
    ):
        recorded_weight = Fraction(str(original.loading.external_weight_kg))
        proposed_weight = Fraction(str(target.loading.external_weight_kg))
        return (
            item.reduction_dimension is ReductionDimension.WEIGHT
            and 0 < proposed_weight < recorded_weight
            and proposed_weight == recorded_weight * (1 - item.relative_reduction)
            and target.quantity <= original.quantity
        )
    dimension = (
        ReductionDimension.TIME
        if context.prescription.unit is MeasurementUnit.SECONDS
        else ReductionDimension.REPS
    )
    return (
        item.reduction_dimension is dimension
        and _setting(target.loading) == original.setting
        and 0 < target.quantity < original.quantity
        and target.quantity == original.quantity * (1 - item.relative_reduction)
    )


def _resolve_phase(context, phase, records):
    if not phase.targets or phase.limits:
        limit = (
            phase.limits[0]
            if phase.limits
            else ProposalLimit(None, "upcoming_phase_context_unverified")
        )
        action = (
            Action.INSUFFICIENT_DATA
            if limit.reason == "no_ordinary_source_in_cycle"
            else Action.MANUAL_REVIEW
        )
        return _blocked(context, action, limit)
    deload = phase.kind is PhaseProposalKind.DELOAD
    action = Action.DELOAD if deload else Action.ESTABLISH_BASELINE
    code = "supported_deload_source" if deload else "first_ordinary_baseline"
    expected = tuple(range(1, context.prescription.set_count + 1))
    if (
        tuple(item.target.working_slot for item in phase.targets) != expected
        or phase.source is None
        or phase.phase is None
        or phase.source_cycle is None
        or any(not _phase_target_supported(item, context, phase, records) for item in phase.targets)
        or any(
            ref.execution != phase.source.observation.evidence.event.source
            for item in phase.targets
            for ref in item.target.evidence.sets
        )
        or (phase.reserve is not None)
        != (deload and context.prescription.unit is MeasurementUnit.REPS)
        or (
            phase.reserve is not None
            and (
                context.prescription.target_rir is None
                or phase.reserve.minimum < context.prescription.target_rir
                or phase.reserve.maximum is None
            )
        )
    ):
        return _blocked(
            context, Action.MANUAL_REVIEW, ProposalLimit(None, "invalid_proposal_target")
        )
    targets = tuple(
        _target(
            context,
            item.target,
            action,
            records,
            reserve=phase.reserve,
            reduction=(item.reduction_dimension, item.relative_reduction) if deload else None,
        )
        for item in phase.targets
    )
    refs = _evidence(*(item.decision.evidence for item in targets))
    return _make_decision(context, action, code, refs, _supported_confidence(targets)), targets


def _supported_confidence(targets):
    return (
        Confidence.MEDIUM
        if any(
            item.decision.confidence is Confidence.MEDIUM
            for item in targets
            if item.goal is not None
        )
        else Confidence.HIGH
    )


def _specific_slot_limit(analysis, number, limits):
    slot = analysis.slots[number - 1]
    all_limits = (
        *(ProposalLimit(None, item.code, item.evidence, number) for item in slot.restrictions),
        *(item for item in limits if item.working_slot == number),
    )
    known = _first_limit(
        all_limits,
        (
            "manual_baseline_review",
            "new_required_set",
            "quantity_invalid",
            "quantity_missing",
            "load_setting_invalid",
            "load_setting_missing",
            "load_setting_unverified",
            "current_external_weight_unavailable",
            "working_slot_unresolved",
            "required_slot_missing",
            "adaptation_quantity_unverified",
            "adaptation_setting_unverified",
            "adaptation_higher_range_unverified",
            "adaptation_reserve_unverified",
            "recorded_target_unsupported",
            "required_slot_unresolved",
        ),
    )
    return known if known is not None else ProposalLimit(None, "required_slot_unresolved")


def _baseline_targets(analysis, context, proposals, limits, records, *, adapting=False):
    by_slot = {item.working_slot: item for item in proposals}
    targets = []
    for number in range(1, context.prescription.set_count + 1):
        proposed = by_slot.get(number)
        if proposed is not None and _supported_baseline(proposed, context, records):
            action = Action.ESTABLISH_BASELINE if adapting else Action.MAINTAIN
            targets.append(_target(context, proposed, action, records))
            continue
        limit = (
            _specific_slot_limit(analysis, number, limits)
            if proposed is None
            else ProposalLimit(None, "invalid_proposal_target", proposed.evidence, number)
        )
        action = (
            Action.ESTABLISH_BASELINE
            if limit.reason
            in ("new_required_set", "required_slot_missing", "required_slot_unresolved")
            else Action.MANUAL_REVIEW
        )
        targets.append(
            _missing(
                context,
                number,
                action,
                limit.reason,
                limit.evidence,
                Confidence.HIGH if limit.evidence.executions else Confidence.LOW,
            )
        )
    return tuple(targets)


def _context_outcome(analysis, ordinary, context, limits, records):
    review = _first_limit(limits, _REVIEW)
    if review is not None:
        return _blocked(context, Action.ESTABLISH_BASELINE, review)
    unknown = _first_limit(limits, _UNKNOWN)
    if unknown is not None:
        return _blocked(context, Action.INSUFFICIENT_DATA, unknown)
    if ordinary.scope is not ProposalScope.ADAPTATION_DEFERRED:
        limit = next((item for item in limits if item.reason in MESSAGES), None)
        return _blocked(
            context,
            Action.MANUAL_REVIEW,
            limit or ProposalLimit(None, "adaptation_context_unverified"),
        )
    proposals, adaptation_limits = adapt_baseline(analysis.performance)
    global_limit = next((item for item in adaptation_limits if item.working_slot is None), None)
    if global_limit is not None:
        return _blocked(context, Action.MANUAL_REVIEW, global_limit)
    targets = _baseline_targets(
        analysis, context, proposals, adaptation_limits, records, adapting=True
    )
    supported = tuple(item for item in targets if item.goal is not None)
    if supported:
        refs = _evidence(*(item.decision.evidence for item in supported))
        primary = _make_decision(
            context,
            Action.ESTABLISH_BASELINE,
            "adapted_prescription_baseline",
            refs,
            _supported_confidence(supported),
        )
    else:
        primary = targets[0].decision
    return primary, targets


def _complete_load(ordinary, change, executions):
    history = ordinary.history.performance.history
    refs = ordinary.load_confirmation
    if len(ordinary.load_confirmation_dates) != history.policy.load.confirmations or _evidence(
        change.evidence
    ) != _evidence(refs):
        return False
    latest = history.policy.load.confirmations
    days = ordinary.history.performance.measured_days[-latest:]
    if any(day.barriers or not day.order_known for day in days):
        return False
    if set(refs.executions) != {
        event.observation.evidence.event.source for day in days for event in day.executions
    }:
        return False
    expected = set()
    for source in refs.executions:
        event = executions.get(source)
        if event is None:
            return False
        records = required_measurements(event, history.context.prescription.set_count)
        if not records:
            return False
        expected.update(item.assessment.evidence.observation.source for item in records)
    return expected == set(refs.sets)


def _change_matches_slot(action, target, measured, context):
    """Validate change direction and source without recomputing the proposed step."""
    original = measured.latest
    if original is None:
        return False
    source = original.assessment.evidence.observation.source
    if (
        source not in target.evidence.sets
        or original.setting is None
        or original.assessment.evidence.classification is not EvidenceClass.COMPARABLE
    ):
        return False
    if action in _QUANTITY:
        return (
            original.quantity_state is MeasurementState.VALID
            and _setting(target.loading) == original.setting
            and target.quantity > original.quantity
        )
    if target.quantity != context.prescription.target_min:
        return False
    before, after = original.loading, target.loading
    if action in (Action.REDUCE_ASSISTANCE, Action.INCREASE_ASSISTANCE):
        if (
            before.load_type != "assisted_bodyweight"
            or before.external_weight_kg != after.external_weight_kg
        ):
            return False
        return (
            after.assistance_kg < before.assistance_kg
            if action is Action.REDUCE_ASSISTANCE
            else after.assistance_kg > before.assistance_kg
        )
    if (
        before.load_type == "assisted_bodyweight"
        or (action is Action.EQUALIZE_WEIGHT and before.load_type != "external")
        or after.assistance_kg != before.assistance_kg
    ):
        return False
    return (
        after.external_weight_kg < before.external_weight_kg
        if action is Action.REDUCE_WEIGHT
        else after.external_weight_kg > before.external_weight_kg
    )


def _change_problem(analysis, ordinary, context, records, executions):
    change = ordinary.change
    affected = change.affected_slots
    action = change.action
    if (
        action not in (*_QUANTITY, *_LOAD, *_REDUCTION)
        or not affected
        or affected != tuple(sorted(set(affected)))
        or any(
            type(number) is not int or not 1 <= number <= context.prescription.set_count
            for number in affected
        )
        or any(not _target_supported(item, context, records) for item in change.targets)
        or any(
            not _change_matches_slot(
                action, item, analysis.performance.slots[item.working_slot - 1], context
            )
            for item in change.targets
        )
        or any(ref not in records for ref in change.corroboration.sets)
        or (action in (*_QUANTITY, Action.EQUALIZE_WEIGHT) and len(affected) != 1)
        or (
            action is Action.INCREASE_TIME
            and context.prescription.unit is not MeasurementUnit.SECONDS
        )
        or (
            action is Action.INCREASE_REPS and context.prescription.unit is not MeasurementUnit.REPS
        )
        or (
            action is Action.EQUALIZE_WEIGHT
            and context.prescription.unit is MeasurementUnit.SECONDS
        )
    ):
        return "invalid_proposal_target"
    if action in _LOAD:
        if action is not Action.EQUALIZE_WEIGHT and len(affected) != context.prescription.set_count:
            return "incomplete_common_load_evidence"
        if not _complete_load(ordinary, change, executions):
            return "incomplete_common_load_evidence"
    if (
        any(
            entry.code in ("manual_baseline_review", "persistent_set_plateau")
            for number in affected
            for entry in analysis.slots[number - 1].restrictions
        )
        and action not in _REDUCTION
    ):
        return "invalid_proposal_target"
    if action in _REDUCTION and any(
        analysis.slots[number - 1].regression.status is not Regression.PERSISTENT
        or analysis.slots[number - 1].regression.repeated_minimum_failures is not True
        for number in affected
    ):
        return "invalid_proposal_target"
    return None


def _progression(analysis, ordinary, context, records, targets):
    change = ordinary.change
    changed = {item.working_slot: item for item in change.targets}
    ranking = next(
        (item.comparisons for item in ordinary.timed_candidates if item.change is change), ()
    )
    details = (
        _regression(tuple(analysis.slots[n - 1] for n in changed))
        if change.action in _REDUCTION
        else DecisionEvidence()
    )
    details = replace(
        details,
        complete_load=_evidence(ordinary.load_confirmation)
        if change.action in _LOAD
        else EvidenceRefs(),
        corroboration=_evidence(change.corroboration),
        timed_ranking=ranking,
    )
    result = []
    for item in targets:
        proposed = changed.get(item.slot)
        if proposed is None:
            result.append(item)
            continue
        own = (
            _regression((analysis.slots[item.slot - 1],))
            if change.action in _REDUCTION
            else DecisionEvidence()
        )
        own = replace(
            own,
            complete_load=_refs_for_slot(details.complete_load, item.slot, records),
            corroboration=_refs_for_slot(details.corroboration, item.slot, records),
            timed_ranking=ranking,
        )
        result.append(_target(context, proposed, change.action, records, own))
    selected = tuple(item for item in result if item.slot in changed)
    primary = _make_decision(
        context,
        change.action,
        change.reason,
        change.evidence,
        _supported_confidence(selected),
        details,
    )
    return primary, tuple(result)


def _resolve_ordinary(analysis, ordinary, context, records, executions):
    targets = _baseline_targets(
        analysis,
        context,
        tuple(slot.baseline for slot in ordinary.slots if slot.baseline is not None),
        ordinary.limits,
        records,
    )
    change = ordinary.change
    limits = (*_exercise_limits(analysis), *ordinary.limits)
    regression = _first_limit(limits, ("confirmed_regression_no_increase",))
    plateau = _first_limit(limits, ("persistent_exercise_plateau",))
    mixed = _first_limit(ordinary.limits, ("mixed_reduction_actions_require_manual_review",))
    if (
        change is not None
        and mixed is None
        and (change.action in _REDUCTION or not (regression or plateau))
    ):
        problem = _change_problem(analysis, ordinary, context, records, executions)
        if problem is None:
            return _progression(analysis, ordinary, context, records, targets)
        refs = _evidence(
            *(
                execution.refs
                for execution in executions.values()
                if execution.observation.evidence.event.source in change.evidence.executions
            )
        )
        return _make_decision(
            context, Action.MANUAL_REVIEW, problem, refs, Confidence.HIGH
        ), targets
    if mixed is not None:
        primary = _make_decision(
            context, Action.MANUAL_REVIEW, mixed.reason, mixed.evidence, Confidence.HIGH
        )
        result = []
        for item, slot in zip(targets, analysis.slots, strict=True):
            if set(slot.regression.minimum_failure_evidence.sets).intersection(mixed.evidence.sets):
                result.append(
                    _missing(
                        context,
                        item.slot,
                        Action.MANUAL_REVIEW,
                        mixed.reason,
                        _refs_for_slot(mixed.evidence, item.slot, records),
                        Confidence.HIGH,
                        _regression((slot,)),
                    )
                )
            else:
                result.append(item)
        return primary, tuple(result)
    supported = tuple(item for item in targets if item.goal is not None)
    if regression is not None:
        code = (
            "persistent_regression_without_reduction"
            if any(slot.regression.status is Regression.PERSISTENT for slot in analysis.slots)
            else "temporary_regression_maintain"
        )
        action = Action.MAINTAIN if supported else Action.MANUAL_REVIEW
        return _make_decision(
            context, action, code, regression.evidence, Confidence.HIGH, _regression(analysis.slots)
        ), targets
    if plateau is not None and supported:
        return _make_decision(
            context,
            Action.MAINTAIN,
            plateau.reason,
            plateau.evidence,
            Confidence.HIGH,
            DecisionEvidence(plateau=plateau.evidence),
        ), targets
    unresolved = _first_limit(ordinary.limits, ("duration_ranking_unresolved",))
    if unresolved is not None and supported:
        return _make_decision(
            context, Action.MAINTAIN, unresolved.reason, unresolved.evidence, Confidence.HIGH
        ), targets
    if supported:
        code = (
            "provisional_maintenance"
            if all(item.status is TargetStatus.PROVISIONAL for item in supported)
            else "supported_recorded_maintenance"
        )
        refs = _evidence(*(item.decision.evidence for item in supported))
        return _make_decision(
            context, Action.MAINTAIN, code, refs, _supported_confidence(supported)
        ), targets
    manual = next((item for item in targets if item.decision.action is Action.MANUAL_REVIEW), None)
    return (manual or targets[0]).decision, targets


def _secondary(analysis, ordinary, phase, primary, targets):
    restrictions = tuple(
        dict.fromkeys(
            (
                *analysis.restrictions,
                *(entry for slot in analysis.slots for entry in slot.restrictions),
            )
        )
    )
    if (
        primary.action in _UNAVAILABLE
        and any(item.goal is None for item in targets)
        and not any(entry.code == primary.reason_code for entry in restrictions)
    ):
        restrictions = (
            *restrictions,
            Restriction(primary.reason_code, RestrictionScope.EXERCISE, primary.evidence),
        )
    findings = [(item.code, item.working_slot, item.evidence) for item in restrictions]
    findings.extend(
        (item.reason, item.working_slot, item.evidence)
        for item in (*ordinary.limits, *phase.limits)
    )
    if analysis.plateau is Plateau.POSSIBLE:
        findings.append(("possible_exercise_plateau", None, analysis.plateau_evidence))
    for slot in analysis.slots:
        if slot.plateau is Plateau.POSSIBLE:
            findings.append(
                ("possible_set_plateau", slot.working_slot, slot.possible_window.evidence)
            )
    for item in targets:
        if item.decision.reason_code == "prior_compatible_missing_slot_source":
            findings.append((item.decision.reason_code, item.slot, item.decision.evidence))
        if item.reference_body_mass_kg is not None:
            findings.append(("body_mass_conditional", item.slot, item.decision.evidence))
    notices = []
    historical_deloads = {
        item.evidence.event.source for item in analysis.performance.history.deload_observations
    }
    unique = dict.fromkeys((str(code), number, _evidence(refs)) for code, number, refs in findings)
    for code, number, refs in sorted(
        unique,
        key=lambda item: (
            item[1] or 0,
            item[0],
            tuple(map(_execution_key, item[2].executions)),
            tuple((ref.set_id or 0, ref.recorded_ordinal or 0) for ref in item[2].sets),
        ),
    ):
        if code not in MESSAGES or (code == primary.reason_code and refs == primary.evidence):
            continue
        message = reason_text(code)
        if (
            code == "target_reserve_missing"
            and refs.executions
            and historical_deloads.issuperset(refs.executions)
        ):
            message = "The target reserve for this historical deload could not be verified."
        text = f"Set {number}. " if number is not None else ""
        notices.append(Notice(code, text + message, refs))
    return restrictions, tuple(notices)


def _context_mismatch(history):
    primary, targets = _blocked(
        history.context, Action.MANUAL_REVIEW, ProposalLimit(None, "proposal_context_mismatch")
    )
    restriction = Restriction(primary.reason_code, RestrictionScope.EXERCISE)
    return ExerciseDecision(
        history.context, primary, targets, (restriction,), policy=history.policy
    )


def _resolve_proposals(analysis, ordinary, phase):
    history = analysis.performance.history
    context = history.context
    numbers = tuple(range(1, context.prescription.set_count + 1))
    expected_phase = (
        PhaseProposalKind.DELOAD
        if context.phase is ScheduledPhase.DELOAD
        else PhaseProposalKind.RETURN
        if history.return_boundary is not None
        else PhaseProposalKind.NONE
    )
    if (
        ordinary.history is not analysis
        or phase.history is not analysis
        or phase.kind is not expected_phase
        or phase.boundary != history.return_boundary
        or any(
            tuple(item.working_slot for item in collection) != numbers
            for collection in (analysis.slots, analysis.performance.slots, ordinary.slots)
        )
    ):
        return _context_mismatch(history)
    executions = {
        item.observation.evidence.event.source: item
        for day in analysis.performance.measured_days
        for item in day.executions
    }
    records = {
        item.assessment.evidence.observation.source: item
        for execution in executions.values()
        for item in execution.measurements
    }
    limits = (*_exercise_limits(analysis), *ordinary.limits, *phase.limits)
    wrong_identity = tuple(
        source
        for source in executions
        if source.actual_exercise_id not in (None, context.actual_exercise_id)
    )
    critical = _first_limit(limits, _CRITICAL)
    if wrong_identity:
        critical = ProposalLimit(None, "exercise_identity_unverified", EvidenceRefs(wrong_identity))
    severe = _first_limit(limits, _SEVERE)
    if critical is not None:
        primary, targets = _blocked(context, Action.MANUAL_REVIEW, critical)
    elif severe is not None:
        primary, targets = _blocked(
            context, Action.MANUAL_REVIEW, severe, details=_regression(analysis.slots, severe=True)
        )
    elif context.phase is ScheduledPhase.NOT_STARTED:
        primary, targets = _blocked(
            context, Action.ESTABLISH_BASELINE, ProposalLimit(None, "not_started")
        )
    elif phase.kind is PhaseProposalKind.DELOAD or phase.requires_ordinary_return:
        primary, targets = _resolve_phase(context, phase, records)
    elif phase.kind is PhaseProposalKind.NONE and phase.limits:
        primary, targets = _blocked(context, Action.MANUAL_REVIEW, phase.limits[0])
    elif ordinary.scope is not ProposalScope.ORDINARY:
        primary, targets = _context_outcome(analysis, ordinary, context, limits, records)
    else:
        primary, targets = _resolve_ordinary(analysis, ordinary, context, records, executions)
    restrictions, notices = _secondary(analysis, ordinary, phase, primary, targets)
    return ExerciseDecision(
        context, primary, targets, restrictions, notices, history.policy, _phase_metadata(phase)
    )


def resolve_exercise(
    analysis: HistoryAnalysis, *, reserve_override: DeloadReserveOverride | None = None
) -> ExerciseDecision:
    """Evaluate the internal exercise contract without writes or deployed routing."""
    history = analysis.performance.history
    expected = tuple(range(1, history.context.prescription.set_count + 1))
    if any(
        tuple(item.working_slot for item in collection) != expected
        for collection in (analysis.slots, analysis.performance.slots)
    ):
        return _context_mismatch(history)
    phase = propose_phase_progression(analysis, reserve_override=reserve_override)
    ordinary = propose_ordinary_progression(analysis)
    decision = _resolve_proposals(analysis, ordinary, phase)
    return replace(decision, manual_preview=preview_scope(analysis, decision, phase))
