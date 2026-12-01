"""Verify vNext defaults and policy construction without an engine."""

from dataclasses import FrozenInstanceError, asdict, replace

import pytest

from models.progression_vnext.policy import (
    DeloadPolicy,
    HistoryPolicy,
    LoadPolicy,
    PlateauPolicy,
    RegressionPolicy,
    RepetitionPolicy,
    TimedPolicy,
    VNextPolicy,
)


def test_approved_policy_defaults():
    policy = VNextPolicy()
    assert asdict(policy) == {
        "history": {
            "max_executions": 5,
            "max_age_days": 56,
            "max_consecutive_gap_days": 21,
            "max_continuation_gap_days": 21,
            "baseline_executions": 1,
            "trend_executions": 3,
        },
        "repetitions": {
            "additional_rir": 1,
            "at_target_confirmations": 3,
            "high_rir_threshold": 5,
            "high_rir_corroborating_executions": 2,
            "below_minimum_confirmations": 3,
        },
        "load": {
            "confirmations": 2,
            "max_relative_increase": 0.10,
            "max_relative_reduction": 0.10,
            "body_mass_relative_tolerance": 0.01,
            "body_mass_tolerance_cap_kg": 1.0,
        },
        "regression": {
            "capacity_drop": 2,
            "severe_capacity_drop": 4,
            "severe_relative_drop": 0.25,
            "baseline_observations": 2,
            "persistent_confirmations": 2,
            "starting_failure_confirmations": 2,
        },
        "plateau": {
            "possible_executions": 4,
            "possible_span_days": 14,
            "persistent_executions": 5,
            "persistent_span_days": 21,
            "repetition_improvement": 1,
            "capacity_improvement": 1,
        },
        "timed": {
            "confirmations": 3,
            "max_increase_seconds": 5,
            "max_relative_increase": 0.20,
            "regression_drop_seconds": 5,
            "regression_relative_drop": 0.10,
            "severe_drop_seconds": 10,
            "severe_relative_drop": 0.25,
            "plateau_improvement_seconds": 2,
        },
        "deload": {"min_reduction": 0.30, "max_reduction": 0.40, "min_rir": 3, "max_rir": 4},
    }
    assert policy.history.max_confirmations_per_date == 1
    assert policy.history.provisional_fallback_requires_compatible_in_window_evidence
    assert policy.repetitions.max_reps_added == 1
    assert policy.load.max_equipment_steps == policy.load.max_equalized_sets == 1
    assert policy.load.conditional_assistance_progression
    assert not policy.load.automatic_variant_changes
    assert not policy.load.automatic_bodyweight_equalization
    assert policy.deload.retained_set_fraction == 1.0
    assert not policy.deload.automatic_scheduling
    assert policy.deload.reset_confirmations


@pytest.mark.parametrize(
    ("policy", "arguments"),
    [
        (HistoryPolicy, {"max_executions": True}),
        (HistoryPolicy, {"max_age_days": 56.0}),
        (HistoryPolicy, {"max_consecutive_gap_days": 0}),
        (HistoryPolicy, {"max_continuation_gap_days": -1}),
        (HistoryPolicy, {"baseline_executions": 4}),
        (HistoryPolicy, {"trend_executions": 2}),
        (HistoryPolicy, {"max_executions": 6}),
        (RepetitionPolicy, {"additional_rir": False}),
        (RepetitionPolicy, {"at_target_confirmations": 2}),
        (RepetitionPolicy, {"high_rir_threshold": -1}),
        (RepetitionPolicy, {"high_rir_corroborating_executions": 1}),
        (RepetitionPolicy, {"below_minimum_confirmations": 2}),
        (LoadPolicy, {"confirmations": 1}),
        (LoadPolicy, {"max_relative_increase": float("nan")}),
        (LoadPolicy, {"max_relative_reduction": 1}),
        (LoadPolicy, {"body_mass_relative_tolerance": True}),
        (LoadPolicy, {"body_mass_tolerance_cap_kg": float("inf")}),
        (RegressionPolicy, {"capacity_drop": 0}),
        (RegressionPolicy, {"severe_capacity_drop": 1}),
        (RegressionPolicy, {"severe_relative_drop": 1.01}),
        (RegressionPolicy, {"baseline_observations": 1}),
        (RegressionPolicy, {"persistent_confirmations": 1}),
        (RegressionPolicy, {"starting_failure_confirmations": 1}),
        (PlateauPolicy, {"persistent_executions": 4}),
        (PlateauPolicy, {"possible_span_days": 2}),
        (PlateauPolicy, {"persistent_span_days": 14}),
        (PlateauPolicy, {"capacity_improvement": 0}),
        (TimedPolicy, {"confirmations": 2}),
        (TimedPolicy, {"max_relative_increase": 0}),
        (TimedPolicy, {"severe_drop_seconds": 4}),
        (TimedPolicy, {"severe_relative_drop": 0.09}),
        (TimedPolicy, {"regression_relative_drop": float("-inf")}),
        (TimedPolicy, {"plateau_improvement_seconds": 0}),
        (DeloadPolicy, {"min_reduction": 0.41}),
        (DeloadPolicy, {"max_reduction": 1}),
        (DeloadPolicy, {"min_rir": -1}),
        (DeloadPolicy, {"max_rir": 2}),
    ],
)
def test_policy_rejects_invalid_values(policy, arguments):
    with pytest.raises(ValueError):
        policy(**arguments)


@pytest.mark.parametrize(
    "arguments",
    [
        {"history": HistoryPolicy(max_executions=4)},
        {"repetitions": RepetitionPolicy(high_rir_corroborating_executions=5)},
        {"load": LoadPolicy(confirmations=6)},
        {"regression": RegressionPolicy(baseline_observations=4)},
        {"regression": RegressionPolicy(starting_failure_confirmations=6)},
        {"timed": TimedPolicy(confirmations=6)},
        {"history": HistoryPolicy(max_age_days=20)},
        {"history": HistoryPolicy(max_consecutive_gap_days=5)},
        {"history": {"max_executions": 5}},
    ],
)
def test_configured_rules_must_fit_the_history_window(arguments):
    with pytest.raises(ValueError):
        VNextPolicy(**arguments)


def test_equal_inclusive_limits_are_valid_and_policies_have_value_semantics():
    policy = VNextPolicy(
        history=HistoryPolicy(max_age_days=21, max_consecutive_gap_days=6),
        repetitions=RepetitionPolicy(high_rir_corroborating_executions=4),
        regression=RegressionPolicy(baseline_observations=3),
        deload=DeloadPolicy(min_reduction=0.3, max_reduction=0.3, min_rir=4, max_rir=4),
    )
    assert policy == replace(policy)
    assert hash(policy) == hash(replace(policy))
    assert policy != VNextPolicy()
    with pytest.raises(FrozenInstanceError):
        policy.history = HistoryPolicy()
    with pytest.raises(FrozenInstanceError):
        policy.history.max_age_days = 7
