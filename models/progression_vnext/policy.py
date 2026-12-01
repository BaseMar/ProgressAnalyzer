"""Validated policy parameters for independently testable vNext rules."""

from dataclasses import dataclass
from typing import ClassVar

from models.progression_vnext._validation import fraction, instance, integer, number


@dataclass(frozen=True, slots=True)
class HistoryPolicy:
    max_executions: int = 5
    max_age_days: int = 56
    max_consecutive_gap_days: int = 21
    max_continuation_gap_days: int = 21
    baseline_executions: int = 1
    trend_executions: int = 3

    max_confirmations_per_date: ClassVar[int] = 1
    provisional_fallback_requires_compatible_in_window_evidence: ClassVar[bool] = True

    def __post_init__(self):
        for field in (
            "max_executions",
            "max_age_days",
            "max_consecutive_gap_days",
            "max_continuation_gap_days",
            "baseline_executions",
        ):
            integer(getattr(self, field), field)
        integer(self.trend_executions, "trend_executions", minimum=3)
        if not self.baseline_executions <= self.trend_executions <= self.max_executions <= 5:
            raise ValueError("History counts must fit an analytical window of at most five")


@dataclass(frozen=True, slots=True)
class RepetitionPolicy:
    additional_rir: int = 1
    at_target_confirmations: int = 3
    high_rir_threshold: int = 5
    high_rir_corroborating_executions: int = 2
    below_minimum_confirmations: int = 3

    max_reps_added: ClassVar[int] = 1

    def __post_init__(self):
        integer(self.additional_rir, "additional_rir")
        integer(self.at_target_confirmations, "at_target_confirmations", minimum=3)
        integer(self.high_rir_threshold, "high_rir_threshold", minimum=1)
        integer(
            self.high_rir_corroborating_executions, "high_rir_corroborating_executions", minimum=2
        )
        integer(self.below_minimum_confirmations, "below_minimum_confirmations", minimum=3)


@dataclass(frozen=True, slots=True)
class LoadPolicy:
    confirmations: int = 2
    max_relative_increase: float = 0.10
    max_relative_reduction: float = 0.10
    body_mass_relative_tolerance: float = 0.01
    body_mass_tolerance_cap_kg: float = 1.0

    max_equipment_steps: ClassVar[int] = 1
    max_equalized_sets: ClassVar[int] = 1
    conditional_assistance_progression: ClassVar[bool] = True
    automatic_variant_changes: ClassVar[bool] = False
    automatic_bodyweight_equalization: ClassVar[bool] = False

    def __post_init__(self):
        integer(self.confirmations, "load confirmations", minimum=2)
        fraction(self.max_relative_increase, "max_relative_increase")
        fraction(self.max_relative_reduction, "max_relative_reduction", include_one=False)
        fraction(self.body_mass_relative_tolerance, "body_mass_relative_tolerance")
        number(self.body_mass_tolerance_cap_kg, "body_mass_tolerance_cap_kg", positive=True)


@dataclass(frozen=True, slots=True)
class RegressionPolicy:
    capacity_drop: int = 2
    severe_capacity_drop: int = 4
    severe_relative_drop: float = 0.25
    baseline_observations: int = 2
    persistent_confirmations: int = 2
    starting_failure_confirmations: int = 2

    def __post_init__(self):
        integer(self.capacity_drop, "capacity_drop")
        integer(self.severe_capacity_drop, "severe_capacity_drop", minimum=self.capacity_drop)
        fraction(self.severe_relative_drop, "severe_relative_drop")
        integer(self.baseline_observations, "regression baseline observations", minimum=2)
        integer(self.persistent_confirmations, "persistent regression confirmations", minimum=2)
        integer(self.starting_failure_confirmations, "starting failure confirmations", minimum=2)


@dataclass(frozen=True, slots=True)
class PlateauPolicy:
    possible_executions: int = 4
    possible_span_days: int = 14
    persistent_executions: int = 5
    persistent_span_days: int = 21
    repetition_improvement: int = 1
    capacity_improvement: int = 1

    def __post_init__(self):
        integer(self.possible_executions, "possible plateau executions", minimum=4)
        integer(
            self.persistent_executions,
            "persistent plateau executions",
            minimum=self.possible_executions + 1,
        )
        integer(
            self.possible_span_days, "possible plateau span", minimum=self.possible_executions - 1
        )
        integer(
            self.persistent_span_days,
            "persistent plateau span",
            minimum=max(self.possible_span_days + 1, self.persistent_executions - 1),
        )
        integer(self.repetition_improvement, "repetition_improvement")
        integer(self.capacity_improvement, "capacity_improvement")


@dataclass(frozen=True, slots=True)
class TimedPolicy:
    confirmations: int = 3
    max_increase_seconds: int = 5
    max_relative_increase: float = 0.20
    regression_drop_seconds: int = 5
    regression_relative_drop: float = 0.10
    severe_drop_seconds: int = 10
    severe_relative_drop: float = 0.25
    plateau_improvement_seconds: int = 2

    def __post_init__(self):
        integer(self.confirmations, "timed confirmations", minimum=3)
        integer(self.max_increase_seconds, "max_increase_seconds")
        fraction(self.max_relative_increase, "max_relative_increase")
        integer(self.regression_drop_seconds, "regression_drop_seconds")
        integer(
            self.severe_drop_seconds, "severe_drop_seconds", minimum=self.regression_drop_seconds
        )
        fraction(self.regression_relative_drop, "regression_relative_drop")
        fraction(self.severe_relative_drop, "severe_relative_drop")
        if self.severe_relative_drop < self.regression_relative_drop:
            raise ValueError("The severe timed relative threshold cannot be below regression")
        integer(self.plateau_improvement_seconds, "plateau_improvement_seconds")


@dataclass(frozen=True, slots=True)
class DeloadPolicy:
    min_reduction: float = 0.30
    max_reduction: float = 0.40
    min_rir: int = 3
    max_rir: int = 4

    retained_set_fraction: ClassVar[float] = 1.0
    automatic_scheduling: ClassVar[bool] = False
    reset_confirmations: ClassVar[bool] = True

    def __post_init__(self):
        fraction(self.min_reduction, "min_reduction", include_one=False)
        fraction(self.max_reduction, "max_reduction", include_one=False)
        if self.min_reduction > self.max_reduction:
            raise ValueError("The deload reduction interval must be ordered")
        integer(self.min_rir, "min_rir", minimum=0)
        integer(self.max_rir, "max_rir", minimum=self.min_rir)


@dataclass(frozen=True, slots=True)
class VNextPolicy:
    history: HistoryPolicy = HistoryPolicy()
    repetitions: RepetitionPolicy = RepetitionPolicy()
    load: LoadPolicy = LoadPolicy()
    regression: RegressionPolicy = RegressionPolicy()
    plateau: PlateauPolicy = PlateauPolicy()
    timed: TimedPolicy = TimedPolicy()
    deload: DeloadPolicy = DeloadPolicy()

    policy_id: ClassVar[str] = "history-driven-vnext"

    def __post_init__(self):
        for name, kind in (
            ("history", HistoryPolicy),
            ("repetitions", RepetitionPolicy),
            ("load", LoadPolicy),
            ("regression", RegressionPolicy),
            ("plateau", PlateauPolicy),
            ("timed", TimedPolicy),
            ("deload", DeloadPolicy),
        ):
            instance(getattr(self, name), kind, name)
        counts = (
            self.repetitions.at_target_confirmations,
            self.repetitions.high_rir_corroborating_executions + 1,
            self.repetitions.below_minimum_confirmations,
            self.load.confirmations,
            self.regression.baseline_observations + self.regression.persistent_confirmations,
            self.regression.starting_failure_confirmations,
            self.plateau.persistent_executions,
            self.timed.confirmations,
        )
        if max(counts) > self.history.max_executions:
            raise ValueError("Confirmation requirements must fit the analytical history window")
        for count, span in (
            (self.plateau.possible_executions, self.plateau.possible_span_days),
            (self.plateau.persistent_executions, self.plateau.persistent_span_days),
        ):
            if span > min(
                self.history.max_age_days, (count - 1) * self.history.max_consecutive_gap_days
            ):
                raise ValueError(
                    "The plateau span is unreachable within the configured history gaps"
                )
