"""Structural set coverage for history selection. Effort analysis is separate."""

from collections import Counter
from dataclasses import dataclass
from math import isfinite

from metrics.set_interpretation import interpret_sets
from models.progression_vnext.context import MeasurementUnit
from models.progression_vnext.evidence import (
    Attribution,
    EvidenceClass,
    ExecutionCompleteness,
    RecordedLoad,
    SetEvidence,
    WorkingSlot,
)
from models.progression_vnext.history import HistoryReason
from models.set_interpretation import SetInterpretation
from models.set_load import SetLoad
from models.workout_set import WorkoutSet

_WORK = ("working", "timed")


@dataclass(frozen=True, slots=True)
class SetCoverage:
    evidence: tuple[SetEvidence, ...]
    completeness: ExecutionCompleteness
    missing_slots: tuple[int, ...]
    reasons: tuple[HistoryReason, ...]


def _integer(value):
    return value is None or (type(value) is int and _weight(value))


def _weight(value):
    try:
        return type(value) in (int, float) and isfinite(value) and value >= 0
    except OverflowError:
        return False


def _interpretation_inputs(records, unit):
    """Keep raw observations untouched while preparing safe legacy interpretation inputs."""
    meanings = {}
    inputs = []
    for index, record in enumerate(records):
        load = record.load
        weight = (
            load.external_weight_kg
            if isinstance(load, SetLoad)
            else (load.weight_kg if isinstance(load, RecordedLoad) else None)
        )
        if record.is_warmup is True:
            meanings[index] = SetInterpretation("warmup", "explicit", "explicit_warmup")
            continue
        timed = type(record.duration_seconds) is int and record.duration_seconds > 0
        if (
            unit is MeasurementUnit.SECONDS
            and record.duration_seconds in (None, 0)
            and not (type(record.repetitions) is int and record.repetitions > 0)
        ):
            if record.duration_seconds is None:
                meanings[index] = SetInterpretation("unknown", "unknown", "missing_duration")
                continue
            timed = type(record.duration_seconds) is int
        invalid_load = weight is not None and not _weight(weight)
        if isinstance(load, RecordedLoad) and load.convention not in (None, "legacy"):
            # A snapshot that could not construct SetLoad must not become verified.
            invalid_load = True
        if (
            invalid_load
            or not _integer(record.duration_seconds)
            or (not timed and not _integer(record.repetitions))
            or (not timed and not _integer(record.rir))
            or (unit is not None and timed != (unit is MeasurementUnit.SECONDS))
        ):
            meanings[index] = SetInterpretation("invalid", "validation", "invalid_history_set")
        elif timed and record.duration_seconds == 0:
            meanings[index] = SetInterpretation("timed", "duration", "duration_recorded")
        elif record.source.recorded_ordinal is None or weight is None:
            # A missing ordinal or load prevents sequence inference. An explicit
            # working label still establishes purpose when measurement is present.
            meanings[index] = (
                SetInterpretation("timed", "duration", "duration_recorded")
                if timed
                else SetInterpretation("working", "explicit", "explicit_working")
                if record.is_warmup is False
                else SetInterpretation("unknown", "unknown", "purpose_unresolved")
            )
        else:
            inputs.append(
                (
                    index,
                    WorkoutSet(
                        record.source.execution.occurrence_id,
                        record.source.recorded_ordinal,
                        record.repetitions,
                        weight,
                        None if timed else record.rir,
                        record.duration_seconds,
                        record.is_warmup,
                        load if isinstance(load, SetLoad) else None,
                    ),
                )
            )
    meanings.update(
        (index, meaning)
        for (index, _), meaning in zip(inputs, interpret_sets(item for _, item in inputs))
    )
    return tuple(meanings[index] for index in range(len(records)))


def _slot_attribution(records, meanings, count):
    hints = Counter(
        record.slot_hint.number
        for record, meaning in zip(records, meanings)
        if record.slot_hint.number is not None and meaning.kind != "warmup"
    )
    slots = [
        record.slot_hint
        if meaning.kind != "warmup"
        and (record.slot_hint.number is None or hints[record.slot_hint.number] == 1)
        else WorkingSlot(Attribution.AMBIGUOUS if meaning.kind != "warmup" else Attribution.UNKNOWN)
        for record, meaning in zip(records, meanings)
    ]
    if count is None:
        return slots
    work = [
        index
        for index, (meaning, slot) in enumerate(zip(meanings, slots))
        if meaning.kind != "warmup" and (slot.number is None or slot.number <= count)
    ]
    ordinals = tuple(record.source.recorded_ordinal for record in records)
    if (
        len(work) == count
        and ordinals == tuple(range(1, len(records) + 1))
        and all(
            # An explicit working label can establish position even when a
            # measurement fails validation. It cannot validate that value.
            (meanings[index].kind in _WORK or records[index].is_warmup is False)
            and slots[index].attribution is not Attribution.AMBIGUOUS
            and slots[index].number in (None, number)
            for number, index in enumerate(work, 1)
        )
    ):
        for number, index in enumerate(work, 1):
            if slots[index].number is None:
                slots[index] = WorkingSlot(Attribution.UNAMBIGUOUS, number)
    return slots


def inspect_set_coverage(event, *, context_comparable):
    prescription = event.context.prescription
    count = prescription.set_count if prescription else None
    unit = prescription.unit if prescription else None
    meanings = _interpretation_inputs(event.sets, unit)
    slots = _slot_attribution(event.sets, meanings, count)
    evidence = []
    reasons = set()
    supported = set()
    assigned = set()
    for record, meaning, slot in zip(event.sets, meanings, slots):
        required_or_unresolved = count is None or slot.number is None or slot.number <= count
        traceable = record.source.set_id is not None or (
            record.source.execution.occurrence_id is not None
            and record.source.recorded_ordinal is not None
        )
        viable = meaning.kind in _WORK and (
            (type(record.duration_seconds) is int and record.duration_seconds >= 0)
            if meaning.kind == "timed"
            else (type(record.repetitions) is int and record.repetitions >= 0)
        )
        eligible = viable and traceable and slot.number is not None
        load = record.load
        if slot.number is not None:
            assigned.add(slot.number)
        if eligible:
            supported.add(slot.number)
        if meaning.kind == "warmup":
            classification = EvidenceClass.EXCLUDED
        elif meaning.kind == "invalid":
            classification = EvidenceClass.EXCLUDED
            if required_or_unresolved:
                reasons.add(HistoryReason.SET_INVALID)
        else:
            classification = EvidenceClass.REFERENCE_ONLY
            if required_or_unresolved:
                if not eligible:
                    reasons.add(HistoryReason.SLOTS_UNRESOLVED)
                if not isinstance(load, SetLoad):
                    reasons.add(HistoryReason.LOAD_UNVERIFIED)
                elif load.load_type != "external":
                    reasons.add(HistoryReason.LOAD_COMPARISON_PENDING)
                if meaning.kind == "working" and record.rir is None:
                    reasons.add(HistoryReason.RESERVE_UNKNOWN)
            if eligible and isinstance(load, SetLoad) and context_comparable:
                classification = EvidenceClass.COMPARABLE
        evidence.append(SetEvidence(record, meaning, classification, slot))

    required = set(range(1, count + 1)) if count is not None else set()
    unresolved = any(
        meaning.kind != "warmup" and slot.number is None for meaning, slot in zip(meanings, slots)
    )
    if unresolved:
        reasons.add(HistoryReason.SLOTS_UNRESOLVED)
    missing = tuple(sorted(required - assigned)) if not unresolved else ()
    observed_work = sum(meaning.kind != "warmup" for meaning in meanings)
    if not event.sets or (
        count is not None and (observed_work < count or (not unresolved and required - supported))
    ):
        completeness = ExecutionCompleteness.INCOMPLETE
        reasons.add(HistoryReason.INCOMPLETE)
    elif count is not None and not unresolved and required <= supported:
        completeness = ExecutionCompleteness.COMPLETE
    else:
        completeness = ExecutionCompleteness.UNKNOWN
    return SetCoverage(tuple(evidence), completeness, missing, tuple(sorted(reasons)))


def verified_settings(evidence):
    """Compare actual setting components. Body-mass assessment is deferred."""
    prescription = evidence.event.context.prescription
    if prescription is None:
        return {}
    return {
        item.slot.number: (load.load_type, load.external_weight_kg, load.assistance_kg)
        for item in evidence.sets
        if item.classification is EvidenceClass.COMPARABLE
        and item.slot.number <= prescription.set_count
        and isinstance(load := item.observation.load, SetLoad)
    }
