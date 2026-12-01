"""Recorded observations and explicitly attributed recommendation evidence."""

from dataclasses import dataclass
from datetime import date, time
from enum import StrEnum

from models.progression_vnext._validation import instance, integer, items, text
from models.progression_vnext.context import HistoricalContext, HistoricalPhase
from models.set_interpretation import SetInterpretation
from models.set_load import SetLoad

# These are raw scalars. Negative, non-finite, boolean and malformed values can
# survive import and must be representable before an analyzer grades them.
RecordedValue = int | float | str | bool | None


def _raw_value(value, name):
    if value is not None and type(value) not in (int, float, str, bool):
        raise ValueError(f"{name} must be an immutable recorded scalar or None")


class EvidenceClass(StrEnum):
    COMPARABLE = "comparable"
    REFERENCE_ONLY = "reference_only"
    EXCLUDED = "excluded"


class Attribution(StrEnum):
    CONFIRMED = "confirmed"
    UNAMBIGUOUS = "unambiguous"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


class ExecutionCompleteness(StrEnum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ExecutionSource:
    session_id: int
    performed_on: date
    actual_exercise_id: int | None = None
    occurrence_id: int | None = None
    start_time: time | None = None

    def __post_init__(self):
        integer(self.session_id, "session_id")
        if type(self.performed_on) is not date:
            raise ValueError("The actual execution date must be a date")
        if self.actual_exercise_id is not None:
            integer(self.actual_exercise_id, "actual_exercise_id")
        if self.occurrence_id is not None:
            integer(self.occurrence_id, "occurrence_id")
            if self.actual_exercise_id is None:
                raise ValueError("An occurrence requires its actual exercise ID")
        if self.start_time is not None:
            instance(self.start_time, time, "execution start time")


@dataclass(frozen=True, slots=True)
class SetSource:
    execution: ExecutionSource
    set_id: int | None = None
    recorded_ordinal: int | None = None

    def __post_init__(self):
        instance(self.execution, ExecutionSource, "set execution source")
        if self.execution.actual_exercise_id is None:
            raise ValueError("A performed set requires an actual exercise")
        if self.set_id is not None:
            integer(self.set_id, "set_id")
        if self.recorded_ordinal is not None:
            integer(self.recorded_ordinal, "recorded_ordinal")


@dataclass(frozen=True, slots=True)
class EvidenceRefs:
    executions: tuple[ExecutionSource, ...] = ()
    sets: tuple[SetSource, ...] = ()

    def __post_init__(self):
        items(self.executions, ExecutionSource, "execution evidence")
        items(self.sets, SetSource, "set evidence")


@dataclass(frozen=True, slots=True)
class RecordedLoad:
    """Unresolved or invalid load inputs. Verified snapshots can use SetLoad."""

    convention: str | None = None
    weight_kg: RecordedValue = None
    body_mass_kg: RecordedValue = None
    assistance_kg: RecordedValue = None

    def __post_init__(self):
        if self.convention is not None and type(self.convention) is not str:
            raise ValueError("The recorded convention must be text or None")
        for field in ("weight_kg", "body_mass_kg", "assistance_kg"):
            _raw_value(getattr(self, field), field)


@dataclass(frozen=True, slots=True)
class WorkingSlot:
    attribution: Attribution = Attribution.UNKNOWN
    number: int | None = None

    def __post_init__(self):
        instance(self.attribution, Attribution, "slot attribution")
        assigned = self.attribution in (Attribution.CONFIRMED, Attribution.UNAMBIGUOUS)
        if assigned != (self.number is not None):
            raise ValueError("Only an established working-slot attribution may have a slot number")
        if self.number is not None:
            integer(self.number, "working slot")


@dataclass(frozen=True, slots=True)
class RecordedSet:
    source: SetSource
    repetitions: RecordedValue = None
    duration_seconds: RecordedValue = None
    rir: RecordedValue = None
    is_warmup: bool | None = None
    load: SetLoad | RecordedLoad | None = None
    # Optional independent position evidence. The raw database adapter has none.
    slot_hint: WorkingSlot = WorkingSlot()

    def __post_init__(self):
        instance(self.source, SetSource, "recorded set source")
        for field in ("repetitions", "duration_seconds", "rir"):
            _raw_value(getattr(self, field), field)
        if self.is_warmup is not None and type(self.is_warmup) is not bool:
            raise ValueError("The explicit warm-up flag must be a boolean or None")
        if self.load is not None:
            instance(self.load, (SetLoad, RecordedLoad), "recorded load")
        instance(self.slot_hint, WorkingSlot, "recorded slot hint")


@dataclass(frozen=True, slots=True)
class RecordedExecution:
    source: ExecutionSource
    sets: tuple[RecordedSet, ...]
    context: HistoricalContext = HistoricalContext()
    attribution: Attribution = Attribution.UNKNOWN

    def __post_init__(self):
        instance(self.source, ExecutionSource, "recorded execution source")
        if self.source.actual_exercise_id is None:
            raise ValueError("A recorded execution requires its actual exercise ID")
        instance(self.context, HistoricalContext, "source context")
        instance(self.attribution, Attribution, "execution attribution")
        items(self.sets, RecordedSet, "recorded sets")
        if any(record.source.execution != self.source for record in self.sets):
            raise ValueError("Recorded sets must belong to this execution")


@dataclass(frozen=True, slots=True)
class ExerciseOmission:
    """A scheduled position with no attributable performed occurrence."""

    source: ExecutionSource
    context: HistoricalContext
    attribution: Attribution = Attribution.UNAMBIGUOUS

    def __post_init__(self):
        instance(self.source, ExecutionSource, "omission source")
        instance(self.context, HistoricalContext, "omitted exercise context")
        instance(self.attribution, Attribution, "omission attribution")
        if self.source.actual_exercise_id is not None or self.context.planned_exercise_id is None:
            raise ValueError("An omission has a planned exercise and no performed exercise")


@dataclass(frozen=True, slots=True)
class SetEvidence:
    observation: RecordedSet
    interpretation: SetInterpretation
    classification: EvidenceClass
    slot: WorkingSlot = WorkingSlot()

    def __post_init__(self):
        instance(self.observation, RecordedSet, "set observation")
        instance(self.interpretation, SetInterpretation, "set interpretation")
        instance(self.classification, EvidenceClass, "set evidence classification")
        instance(self.slot, WorkingSlot, "working-slot attribution")
        text(self.interpretation.kind, "set purpose")
        text(self.interpretation.source, "set-purpose source")
        text(self.interpretation.reason, "set-purpose reason")
        if type(self.interpretation.progression_eligible) is not bool:
            raise ValueError("Set interpretation eligibility must be a boolean")
        if (
            self.interpretation.kind in ("invalid", "warmup")
            and self.classification is not EvidenceClass.EXCLUDED
        ):
            raise ValueError("Invalid sets and warm-ups must remain excluded")
        if self.classification is EvidenceClass.COMPARABLE:
            if self.interpretation.kind in ("light", "low_effort", "unknown"):
                raise ValueError("That set purpose cannot be marked comparable")
            ref = self.observation.source
            if self.slot.number is None or (
                ref.set_id is None
                and (ref.execution.occurrence_id is None or ref.recorded_ordinal is None)
            ):
                raise ValueError(
                    "Comparable sets require an attributed slot and a traceable source"
                )


@dataclass(frozen=True, slots=True)
class ExecutionEvidence:
    event: RecordedExecution | ExerciseOmission
    classification: EvidenceClass
    completeness: ExecutionCompleteness = ExecutionCompleteness.UNKNOWN
    sets: tuple[SetEvidence, ...] = ()
    missing_slots: tuple[int, ...] = ()
    reason_code: str | None = None

    def __post_init__(self):
        instance(self.event, (RecordedExecution, ExerciseOmission), "execution event")
        instance(self.classification, EvidenceClass, "execution evidence classification")
        instance(self.completeness, ExecutionCompleteness, "execution completeness")
        items(self.sets, SetEvidence, "classified sets")
        items(self.missing_slots, int, "missing slots")
        for slot in self.missing_slots:
            integer(slot, "missing slot")
        if len(set(self.missing_slots)) != len(self.missing_slots):
            raise ValueError("Missing slots must be distinct")
        if self.reason_code is not None:
            text(self.reason_code, "execution reason code")
        if isinstance(self.event, ExerciseOmission):
            if self.classification is EvidenceClass.COMPARABLE or self.sets:
                raise ValueError("An omission has no comparable execution or performed sets")
        elif any(item.observation not in self.event.sets for item in self.sets):
            raise ValueError("Classified sets must come from the recorded execution")
        if self.completeness is ExecutionCompleteness.COMPLETE and (
            self.missing_slots or isinstance(self.event, ExerciseOmission) or not self.event.sets
        ):
            raise ValueError("A complete execution cannot be omitted, empty or missing slots")
        assigned_slots = tuple(
            item.slot.number for item in self.sets if item.slot.number is not None
        )
        if len(set(assigned_slots)) != len(assigned_slots):
            raise ValueError("Established working slots must be distinct")
        if set(self.missing_slots).intersection(assigned_slots):
            raise ValueError("A performed working slot cannot also be missing")
        if self.classification is EvidenceClass.COMPARABLE and (
            self.event.context.phase is HistoricalPhase.UNKNOWN
            or self.event.attribution is Attribution.AMBIGUOUS
        ):
            raise ValueError(
                "Unknown-phase or ambiguously attributed executions are not comparable"
            )
