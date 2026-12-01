"""Measured set signals and evidence windows, before any progression decision."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from models.progression_vnext._validation import items
from models.progression_vnext.assessment import ExerciseAssessment, Restriction, SetAssessment
from models.progression_vnext.evidence import EvidenceRefs
from models.progression_vnext.history import HistoryDay, HistoryObservation, HistorySelection
from models.set_load import SetLoad


class MeasurementState(StrEnum):
    VALID = "valid"
    MISSING = "missing"
    INVALID = "invalid"
    UNVERIFIED = "unverified"
    NOT_APPLICABLE = "not_applicable"


class ReservePosition(StrEnum):
    ABOVE = "above"
    AT_TARGET = "at_target"
    BELOW = "below"
    UNAVAILABLE = "unavailable"


class RangePosition(StrEnum):
    BELOW = "below"
    WITHIN = "within"
    AT_CEILING = "at_ceiling"
    ABOVE = "above"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class MeasuredSet:
    assessment: SetAssessment
    quantity: int | None
    quantity_state: MeasurementState
    reserve_state: MeasurementState
    reserve_position: ReservePosition
    range_position: RangePosition
    minimum_attained: bool | None
    loading: SetLoad | None
    setting_state: MeasurementState
    nominal_load_kg: Decimal | None
    quantity_history_required: int | None

    @property
    def setting(self) -> tuple[str, float, float] | None:
        load = self.loading
        if load is None or load.assistance_kg is None:
            return None
        return load.load_type, load.external_weight_kg, load.assistance_kg


@dataclass(frozen=True, slots=True)
class SlotDay:
    """All relevant measured observations for one possible confirmation date."""

    performed_on: date
    observations: tuple[MeasuredSet, ...]

    def __post_init__(self):
        items(self.observations, MeasuredSet, "slot-day observations")


@dataclass(frozen=True, slots=True)
class SlotPerformance:
    working_slot: int
    latest: MeasuredSet | None
    comparison_window: tuple[SlotDay, ...]
    comparison_stop: Restriction | None
    provisional_source: MeasuredSet | None
    high_rir_corroboration: EvidenceRefs
    potential_high_rir_support: bool | None
    restrictions: tuple[Restriction, ...]

    def __post_init__(self):
        items(self.comparison_window, SlotDay, "slot comparison days")
        items(self.restrictions, Restriction, "slot restrictions")


@dataclass(frozen=True, slots=True)
class MeasuredExecution:
    observation: HistoryObservation
    measurements: tuple[MeasuredSet, ...]

    def __post_init__(self):
        items(self.measurements, MeasuredSet, "recorded set measurements")

    def slot(self, number: int) -> MeasuredSet | None:
        return next(
            (item for item in self.measurements if item.assessment.evidence.slot.number == number),
            None,
        )

    @property
    def refs(self) -> EvidenceRefs:
        return EvidenceRefs((self.observation.evidence.event.source,))


@dataclass(frozen=True, slots=True)
class MeasuredDay:
    history: HistoryDay
    executions: tuple[MeasuredExecution, ...]
    barriers: tuple[Restriction, ...]
    order_known: bool

    def __post_init__(self):
        items(self.executions, MeasuredExecution, "measured executions")
        items(self.barriers, Restriction, "chronology barriers")

    @property
    def refs(self) -> EvidenceRefs:
        return EvidenceRefs(
            tuple(item.observation.evidence.event.source for item in self.executions)
        )


@dataclass(frozen=True, slots=True)
class PerformanceAnalysis:
    history: HistorySelection
    measured_days: tuple[MeasuredDay, ...]
    latest_day: HistoryDay | None
    latest: ExerciseAssessment | None
    latest_measurements: tuple[MeasuredSet, ...]
    slots: tuple[SlotPerformance, ...]
    analytically_complete: bool | None
    exercise_restrictions: tuple[Restriction, ...]
    common_load_restrictions: tuple[Restriction, ...]

    def __post_init__(self):
        items(self.measured_days, MeasuredDay, "measured history days")
        items(self.latest_measurements, MeasuredSet, "latest set measurements")
        items(self.slots, SlotPerformance, "required slot assessments")
        items(self.exercise_restrictions, Restriction, "exercise restrictions")
        items(self.common_load_restrictions, Restriction, "common-load restrictions")
