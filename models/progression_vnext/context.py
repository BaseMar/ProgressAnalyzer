"""Prescription, training context and equipment inputs kept independent of storage."""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from models.progression_vnext._validation import instance, integer, items, number, text
from models.training_plan import ProgressionSettings


class MeasurementUnit(StrEnum):
    REPS = "reps"
    SECONDS = "seconds"


class HistoricalPhase(StrEnum):
    NORMAL = "normal"
    DELOAD = "deload"
    ORDINARY_UNCONFIGURED = "ordinary_unconfigured"
    UNKNOWN = "unknown"


class ScheduledPhase(StrEnum):
    NORMAL = "normal"
    DELOAD = "deload"
    UNCONFIGURED = "unconfigured"
    NOT_STARTED = "not_started"


class LoadProgrammingIntent(StrEnum):
    UNKNOWN = "unknown"
    INCIDENTAL = "incidental"
    DELIBERATE_MIXED = "deliberate_mixed"


@dataclass(frozen=True, slots=True)
class Prescription:
    set_count: int
    target_min: int
    target_max: int
    unit: MeasurementUnit = MeasurementUnit.REPS
    target_rir: int | None = None

    def __post_init__(self):
        integer(self.set_count, "set_count")
        integer(self.target_min, "target_min")
        integer(self.target_max, "target_max", minimum=self.target_min)
        instance(self.unit, MeasurementUnit, "measurement unit")
        if self.target_rir is not None:
            integer(self.target_rir, "target_rir", minimum=0)
            if self.unit is MeasurementUnit.SECONDS:
                raise ValueError("A timed prescription has no repetition-based RIR")


@dataclass(frozen=True, slots=True)
class ExercisePosition:
    plan_id: int | None = None
    plan_created_at: datetime | None = None
    version_id: int | None = None
    day_id: int | None = None
    workout_position: int | None = None
    plan_exercise_id: int | None = None
    exercise_position: int | None = None
    history_key: str | None = None
    preceding_exercise_ids: tuple[int, ...] | None = None

    def __post_init__(self):
        for field in (
            "plan_id",
            "version_id",
            "day_id",
            "workout_position",
            "plan_exercise_id",
            "exercise_position",
        ):
            value = getattr(self, field)
            if value is not None:
                integer(value, field)
        if self.plan_created_at is not None:
            instance(self.plan_created_at, datetime, "plan creation date")
        if self.history_key is not None:
            text(self.history_key, "history_key")
        if self.preceding_exercise_ids is not None:
            items(self.preceding_exercise_ids, int, "preceding_exercise_ids")
            for value in self.preceding_exercise_ids:
                integer(value, "preceding exercise ID")


@dataclass(frozen=True, slots=True)
class HistoricalContext:
    phase: HistoricalPhase = HistoricalPhase.UNKNOWN
    planned_exercise_id: int | None = None
    position: ExercisePosition | None = None
    prescription: Prescription | None = None
    scheduled_date: date | None = None
    block: ProgressionSettings | None = None

    def __post_init__(self):
        instance(self.phase, HistoricalPhase, "historical phase")
        if self.planned_exercise_id is not None:
            integer(self.planned_exercise_id, "planned_exercise_id")
        if self.position is not None:
            instance(self.position, ExercisePosition, "historical exercise position")
        if self.prescription is not None:
            instance(self.prescription, Prescription, "historical prescription")
        if self.scheduled_date is not None and type(self.scheduled_date) is not date:
            raise ValueError("The historical scheduled date must be a date")
        if self.block is not None:
            instance(self.block, ProgressionSettings, "historical source block")


@dataclass(frozen=True, slots=True)
class EquipmentCapabilities:
    """Verified in-memory inputs. None represents an unavailable capability."""

    weight_increment_kg: float | None = None
    assistance_increment_kg: float | None = None
    available_weights_kg: frozenset[float] | None = None
    available_assistance_kg: frozenset[float] | None = None
    programming_intent: LoadProgrammingIntent = LoadProgrammingIntent.UNKNOWN

    def __post_init__(self):
        instance(self.programming_intent, LoadProgrammingIntent, "load programming intent")
        for field in ("weight_increment_kg", "assistance_increment_kg"):
            value = getattr(self, field)
            if value is not None:
                number(value, field, positive=True)
        for field in ("available_weights_kg", "available_assistance_kg"):
            settings = getattr(self, field)
            if settings is not None:
                if type(settings) is not frozenset:
                    raise ValueError(f"{field} must be a frozenset of verified settings")
                for setting in settings:
                    number(setting, field)


@dataclass(frozen=True, slots=True)
class UpcomingContext:
    """The selected target snapshot and its evaluation dates."""

    actual_exercise_id: int
    planned_exercise_id: int
    position: ExercisePosition
    prescription: Prescription
    phase: ScheduledPhase
    as_of: date
    scheduled_date: date
    equipment: EquipmentCapabilities = EquipmentCapabilities()
    block: ProgressionSettings | None = None

    def __post_init__(self):
        integer(self.actual_exercise_id, "actual_exercise_id")
        integer(self.planned_exercise_id, "planned_exercise_id")
        instance(self.position, ExercisePosition, "upcoming exercise position")
        instance(self.prescription, Prescription, "upcoming prescription")
        instance(self.phase, ScheduledPhase, "scheduled phase")
        instance(self.equipment, EquipmentCapabilities, "equipment capabilities")
        if self.block is not None:
            instance(self.block, ProgressionSettings, "upcoming saved block")
        if type(self.as_of) is not date or type(self.scheduled_date) is not date:
            raise ValueError("Evaluation and scheduled dates must be dates")
        if self.scheduled_date < self.as_of:
            raise ValueError("The scheduled date cannot precede the analysis date")
