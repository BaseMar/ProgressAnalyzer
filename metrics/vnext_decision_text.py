"""Stable reason vocabulary and deterministic, evidence-only explanations."""

from fractions import Fraction

from metrics.utils.recommendation_text import goal_load, goal_quantity
from models.progression_vnext.context import MeasurementUnit

# Builder reasons keep their existing identifiers. Resolver reasons distinguish
# a missing baseline, a known blocker and supported maintenance.
MESSAGES = {
    "proposal_context_mismatch": "The proposal and recorded exercise context do not agree.",
    "exercise_identity_unverified": "The selected exercise could not be matched reliably to the recorded evidence.",
    "invalid_proposal_target": "The proposed target could not be verified against its set evidence.",
    "incomplete_common_load_evidence": "A common setting change needs complete recorded confirmations for all required sets.",
    "duplicate_conflict": "Conflicting records refer to the same workout occurrence. Review the source records.",
    "ambiguous_occurrence": "The recorded exercise occurrence cannot be assigned reliably to this position.",
    "unattributed_occurrence": "The recorded occurrence is missing a reliable exercise-position assignment.",
    "observation_order_unresolved": "The actual order of the recorded workouts is uncertain.",
    "ordinary_source_order_unresolved": "The actual order of the candidate ordinary workouts is uncertain.",
    "unit_changed": "The recorded quantity uses a different measurement unit. Establish a baseline in the current unit.",
    "order_unknown": "The historical exercise order is unknown.",
    "order_changed": "The exercise order changed and needs fresh verification.",
    "prescription_changed": "The prescription changed and needs a fresh baseline.",
    "no_history": "There is no recorded baseline for this exercise.",
    "omission": "The latest relevant workout omitted this exercise. Establish a recorded baseline before progressing.",
    "expired": "The recorded evidence is outside the permitted history age.",
    "continuation_gap_exceeded": "The gap from the latest ordinary execution to the scheduled workout exceeds the continuation limit.",
    "unknown_phase": "The historical training phase could not be verified.",
    "unknown_prescription": "The historical prescription is unavailable.",
    "adaptation_context_unverified": "The earlier context cannot establish corresponding targets for this prescription.",
    "adaptation_quantity_unverified": "The earlier set does not establish a reliable quantity for this slot.",
    "adaptation_setting_unverified": "The earlier set does not establish a currently supported setting.",
    "adaptation_higher_range_unverified": "The recorded quantity does not demonstrate the higher planned minimum.",
    "adaptation_reserve_unverified": "The recorded set does not demonstrate the current required reserve.",
    "adapted_prescription_baseline": "Use the supported recorded setting and quantity provisionally under the changed prescription. Verify them in ordinary training.",
    "new_required_set": "This additional required set needs a starting target.",
    "required_slot_missing": "The required set was missing from the recorded workout.",
    "required_slot_unresolved": "There is no supported target for this required set.",
    "working_slot_unresolved": "The recorded set cannot be assigned reliably to this slot.",
    "recorded_target_unsupported": "The recorded set does not support a reliable quantity and setting.",
    "quantity_invalid": "The recorded quantity is invalid.",
    "quantity_missing": "The recorded quantity is missing.",
    "load_setting_missing": "A required recorded loading value is unknown.",
    "load_setting_invalid": "The recorded loading values are invalid.",
    "load_setting_unverified": "The recorded load convention or setting is unverified.",
    "current_external_weight_unavailable": "The recorded external weight is outside the verified equipment settings.",
    "reserve_missing": "The actual reserve was not recorded for this set.",
    "reserve_invalid": "The recorded actual reserve is invalid.",
    "reserve_below_target": "The recorded reserve was below the target.",
    "target_reserve_missing": "The prescription does not establish a target reserve.",
    "manual_baseline_review": "Repeated minimum failures without an established baseline require manual review.",
    "prior_compatible_missing_slot_source": "Use an earlier compatible set for this missing slot provisionally. It supplies no new confirmation.",
    "recorded_below_minimum": "Retain the recorded quantity provisionally below the planned minimum.",
    "recorded_target_reserve_unresolved": "The recorded quantity and setting support a provisional target. Reserve remains unverified.",
    "recorded_quantity_capped_at_ceiling": "The recorded result exceeded the plan maximum. The proposed quantity is capped at that maximum.",
    "supported_recorded_maintenance": "Keep the supported recorded setting and quantity.",
    "provisional_maintenance": "Use the available provisional targets and verify them in ordinary training.",
    "unresolved_severe_regression": "A recorded decline meets the severe regression rule and recovery is unverified. Review the baseline before using automatic targets.",
    "severe_history_needs_baseline_review": "The available evidence cannot establish recovery from the earlier severe-history concern. Review the baseline.",
    "confirmed_regression_no_increase": "The recorded decline blocks automatic difficulty increases.",
    "persistent_regression_without_reduction": "The recorded decline persisted. No supported automatic reduction is available.",
    "temporary_regression_maintain": "The recorded decline blocks increases. Keep any independently supported settings and quantities.",
    "mixed_reduction_actions_require_manual_review": "The qualifying sets require incompatible reduction actions. Review those settings together.",
    "repeated_minimum_failure_not_confirmed": "The required repeated failures at the planned minimum were not confirmed.",
    "external_reduction_baseline_not_established": "The required compatible working baseline for external-load reduction was not established.",
    "persistent_external_regression": "Reduce external weight for the qualifying set after persistent regression and repeated minimum failures.",
    "persistent_weight_regression": "Reduce weight for the qualifying sets after persistent regression and repeated minimum failures.",
    "persistent_weighted_bodyweight_regression": "Reduce added weight for the qualifying set after persistent regression and repeated minimum failures.",
    "persistent_assisted_regression": "Increase assistance for the qualifying set after persistent regression and repeated minimum failures.",
    "possible_exercise_plateau": "The exercise has evidence of a possible plateau.",
    "possible_set_plateau": "The set has evidence of a possible plateau.",
    "persistent_exercise_plateau": "A persistent exercise plateau blocks automatic difficulty increases.",
    "persistent_set_plateau": "A persistent plateau blocks automatic progression for this set.",
    "complete_external_load_confirmation": "Increase the common external weight after complete ceiling confirmations.",
    "complete_weighted_bodyweight_confirmation": "Increase the common added weight after complete ceiling confirmations.",
    "complete_assisted_load_confirmation": "Reduce the common assistance after complete ceiling confirmations.",
    "incidental_external_load_equalization": "Bring one lighter working set closer to the first set after complete confirmations of incidental mixed loading.",
    "verified_additional_reserve": "The recorded additional reserve supports a controlled repetition attempt.",
    "consecutive_target_reserve": "Consecutive compatible performances at or above target reserve support the repetition attempt.",
    "controlled_below_minimum_attempt": "Compatible recorded performances support a controlled repetition attempt toward the minimum.",
    "consecutive_non_decreasing_duration": "Consecutive compatible recorded durations support the time increase.",
    "controlled_below_minimum_duration_attempt": "Compatible recorded durations support a controlled attempt toward the minimum.",
    "duration_ranking_unresolved": "The recorded comparisons do not establish which timed set should progress.",
    "high_rir_repetition_corroboration_missing": "The high recorded reserve lacks independent support for the proposed repetition step.",
    "high_rir_load_corroboration_missing": "The high recorded reserve lacks independent support for the proposed setting change.",
    "external_weight_step_missing": "A verified external-weight increment is unavailable.",
    "added_weight_step_missing": "A verified added-weight increment is unavailable.",
    "assistance_step_missing": "A verified assistance increment is unavailable.",
    "proposed_external_weight_unavailable": "The next external setting is unavailable.",
    "proposed_added_weight_unavailable": "The next added-weight setting is unavailable.",
    "proposed_assistance_unavailable": "The next assistance setting is unavailable.",
    "external_weight_change_cap_exceeded": "The equipment step exceeds the permitted relative external-weight change.",
    "nominal_load_change_cap_exceeded": "The equipment step exceeds the nominal-load limit at the recorded reference mass.",
    "body_mass_missing": "Recorded body mass is unavailable for the comparison.",
    "body_mass_spread_exceeded": "The recorded body-mass spread exceeds the allowed comparison tolerance.",
    "assistance_setting_unknown": "The recorded assistance setting is unknown.",
    "zero_assistance_requires_manual_confirmation": "The next step reaches zero assistance and needs manual confirmation.",
    "unweighted_transition_requires_manual_confirmation": "Adding weight from the unweighted setting needs manual confirmation.",
    "unequal_timed_working_loads": "The timed sets have unequal loading settings, so a common increase is unavailable.",
    "mixed_load_conventions": "The required sets do not share one verified load convention.",
    "body_mass_conditional": "This setting change depends on the recorded reference body mass.",
    "supported_deload_source": "Use the supported deload targets from the same recorded ordinary execution.",
    "first_ordinary_baseline": "Restore the last supported ordinary setting and quantity provisionally. Fresh recorded work must establish the baseline.",
    "not_started": "The configured training block has not started.",
    "upcoming_phase_context_unverified": "The upcoming phase cannot be verified against the saved block.",
    "deload_boundary_unverified": "The deload boundary cannot be verified from the recorded source cycle.",
    "ordinary_source_boundary_unverified": "Recorded work around the phase boundary cannot be assigned reliably to an ordinary source.",
    "ordinary_return_baseline_unestablished": "The recorded return attempt did not establish the required ordinary baseline.",
    "no_ordinary_source_in_cycle": "No recorded ordinary source is available in the applicable cycle.",
    "latest_ordinary_source_omitted": "The latest relevant ordinary workout omitted this exercise.",
    "ordinary_source_expired": "The ordinary source is older than the permitted history age.",
    "ordinary_source_continuation_gap_exceeded": "The ordinary source is too far from the scheduled workout for automatic targets.",
    "ordinary_source_phase_unverified": "The ordinary source phase cannot be verified.",
    "ordinary_source_cycle_unverified": "The source workout cannot be assigned reliably to this cycle.",
    "ordinary_source_adaptation_required": "The ordinary source needs adaptation for the current exercise context.",
    "ordinary_source_context_unverified": "The ordinary source lacks a verified prescription or order.",
    "explicit_deload_reserve_required": "The ordinary reserve requires a verified explicit deload reserve band.",
    "ordinary_reserve_unknown": "The ordinary reserve target is unknown.",
    "deload_reserve_below_ordinary": "The supplied deload reserve band would require less reserve than the ordinary prescription.",
    "phase_source_incomplete": "The ordinary source did not establish every required working set.",
    "phase_source_slot_unresolved": "A required set has no reliable ordinary source.",
    "phase_source_quantity_nonpositive": "The recorded quantity cannot support a positive phase target.",
    "phase_source_weight_unavailable": "The recorded ordinary weight is outside the verified equipment settings.",
    "phase_source_assistance_unavailable": "The recorded ordinary assistance is outside the verified equipment settings.",
    "deload_weight_step_missing": "A verified equipment step is required for the deload weight.",
    "deload_weight_reduction_infeasible": "No supported positive weight fits the deload reduction interval.",
    "deload_quantity_reduction_infeasible": "No positive whole-number quantity fits the deload reduction interval and current ceiling.",
    "manual_preview_selected": "Use the selected value for this preview and record actual ordinary work to establish the baseline.",
}


def reason_text(code):
    return MESSAGES.get(code, "The available evidence could not support an automatic change.")


def _number(value):
    if value.denominator == 1:
        return str(value.numerator)
    if value.denominator == 2:
        return f"{value.numerator // 2}.5"
    return f"{float(value):.2f}".rstrip("0").rstrip(".")


def explanation(
    code,
    unit,
    details,
    refs,
    *,
    goal=None,
    reserve=None,
    original=None,
    conditional=None,
    reduction=None,
):
    sentences = [reason_text(code)]
    qualifying = details.complete_load
    if not qualifying.executions and code in (
        "consecutive_target_reserve",
        "consecutive_non_decreasing_duration",
        "controlled_below_minimum_duration_attempt",
        "controlled_below_minimum_attempt",
    ):
        qualifying = refs
    dates = {source.performed_on for source in qualifying.executions}
    if dates:
        sentences.append(f"The qualifying evidence spans {len(dates)} independent recorded dates.")
    if details.corroboration.executions:
        dates = {source.performed_on for source in details.corroboration.executions}
        sentences.append(f"Earlier records on {len(dates)} independent dates corroborate the step.")
    if details.timed_ranking:
        medians = {(item.earlier.quantity, item.later.quantity) for item in details.timed_ranking}
        if len(medians) == 1:
            earlier, later = next(iter(medians))
            sentences.append(
                f"The ranking compared medians of {_number(earlier)} and {_number(later)} seconds."
            )
        else:
            sentences.append("The ranking accounts for the admissible same-day comparisons.")
    if details.regression:
        comparisons = {(drop.baseline_median, drop.observed) for drop in details.regression}
        measure = (
            "duration in seconds"
            if unit is MeasurementUnit.SECONDS
            else "repetitions plus recorded reserve"
        )
        if len(comparisons) == 1:
            baseline, observed = next(iter(comparisons))
            sentences.append(
                f"The comparison used {observed} against a historical median of {_number(baseline)} for {measure}."
            )
        else:
            sentences.append(f"The comparisons used historical medians for {measure}.")
    if details.minimum_failures.executions:
        dates = {source.performed_on for source in details.minimum_failures.executions}
        sentences.append(f"Minimum failures were recorded on {len(dates)} independent dates.")
    if details.provisional_source.executions and code == "prior_compatible_missing_slot_source":
        source = details.provisional_source.executions[-1]
        sentences.append(f"The source set was recorded on {source.performed_on.isoformat()}.")
    if original is not None:
        label = "seconds" if unit is MeasurementUnit.SECONDS else "reps"
        sentences.append(f"The recorded result was {original.quantity} {label}.")
        if goal is not None and conditional is None and goal.load_type == "external":
            before = original.loading.external_weight_kg
            after = goal.weight
            if before != after:
                change = f"The external setting changes from {before:g} kg to {after:g} kg"
                if before > 0 and reduction is None:
                    relative = Fraction(str(after)) / Fraction(str(before)) - 1
                    change += f" ({float(relative):+.2%})"
                sentences.append(change + ".")
    if conditional is not None:
        sentences.append(
            f"At the recorded reference mass of {conditional.reference_body_mass_kg:g} kg, "
            f"the nominal load changes from {_number(conditional.original_nominal_kg)} kg "
            f"to {_number(conditional.proposed_nominal_kg)} kg "
            f"({float(conditional.relative_nominal_change):+.2%})."
        )
    if reduction is not None:
        dimension, relative = reduction
        label = {"weight": "weight", "reps": "repetition", "time": "duration"}[dimension]
        sentences.append(f"The {label} reduction is {float(relative):.2%}.")
    if goal is not None:
        target = f"Target {goal_quantity(goal)} at {goal_load(goal)}"
        if reserve is not None:
            band = str(reserve.minimum)
            if reserve.maximum is not None:
                band = f"{band}–{reserve.maximum}"
            target += f" with RIR {band}"
        sentences.append(target + ".")
    return " ".join(sentences)
