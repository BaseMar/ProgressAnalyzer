"""Chronological evidence and structural limits. No performance decisions."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from models.progression_vnext._validation import items
from models.progression_vnext.context import HistoricalPhase, UpcomingContext
from models.progression_vnext.evidence import ExecutionEvidence, RecordedExecution
from models.progression_vnext.policy import VNextPolicy


class HistoryReason(StrEnum):
    EXPIRED = "expired"
    DUPLICATE_CONFLICT = "duplicate_conflict"
    OTHER_OCCURRENCE = "other_occurrence"
    AMBIGUOUS_OCCURRENCE = "ambiguous_occurrence"
    UNATTRIBUTED_OCCURRENCE = "unattributed_occurrence"
    OMISSION = "omission"
    UNKNOWN_PHASE = "unknown_phase"
    DELOAD = "deload"
    UNKNOWN_PRESCRIPTION = "unknown_prescription"
    UNIT_CHANGED = "unit_changed"
    PRESCRIPTION_CHANGED = "prescription_changed"
    ORDER_UNKNOWN = "order_unknown"
    ORDER_CHANGED = "order_changed"
    INCOMPLETE = "incomplete"
    SLOTS_UNRESOLVED = "slots_unresolved"
    SET_INVALID = "set_invalid"
    LOAD_UNVERIFIED = "load_unverified"
    RESERVE_UNKNOWN = "reserve_unknown"
    LOAD_COMPARISON_PENDING = "load_comparison_pending"
    LOAD_CHANGED = "load_changed"
    CONSECUTIVE_GAP = "consecutive_gap"
    SAME_DAY_ORDER_UNKNOWN = "same_day_order_unknown"


@dataclass(frozen=True, slots=True)
class HistoryObservation:
    evidence: ExecutionEvidence
    reasons: tuple[HistoryReason, ...] = ()

    def __post_init__(self):
        items(self.reasons, HistoryReason, "history observation reasons")


@dataclass(frozen=True, slots=True)
class HistoryDay:
    performed_on: date
    observations: tuple[HistoryObservation, ...]
    gap_days: int | None
    chronological_order_known: bool
    boundaries: tuple[HistoryReason, ...] = ()

    def __post_init__(self):
        items(self.observations, HistoryObservation, "history observations")
        items(self.boundaries, HistoryReason, "history boundaries")


@dataclass(frozen=True, slots=True)
class HistorySelection:
    context: UpcomingContext
    policy: VNextPolicy
    days: tuple[HistoryDay, ...]
    ordinary_window: tuple[HistoryDay, ...]
    # Each entry is one date at most. These are structural candidates only.
    confirmation_candidate_dates: tuple[date, ...]
    latest_ordinary_execution_date: date | None
    continuation_gap_days: int | None

    def __post_init__(self):
        items(self.days, HistoryDay, "history days")
        items(self.ordinary_window, HistoryDay, "ordinary history window")
        items(self.confirmation_candidate_dates, date, "confirmation candidate dates")

    @property
    def within_continuation_gap(self) -> bool | None:
        if self.continuation_gap_days is None:
            return None
        return self.continuation_gap_days <= self.policy.history.max_continuation_gap_days

    @property
    def deload_observations(self) -> tuple[HistoryObservation, ...]:
        return tuple(
            item
            for day in self.days
            for item in day.observations
            if item.evidence.event.context.phase is HistoricalPhase.DELOAD
            and HistoryReason.EXPIRED not in item.reasons
            and HistoryReason.DUPLICATE_CONFLICT not in item.reasons
            and (
                not isinstance(item.evidence.event, RecordedExecution)
                or HistoryReason.OTHER_OCCURRENCE not in item.reasons
            )
        )
