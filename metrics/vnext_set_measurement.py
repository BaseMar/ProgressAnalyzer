"""Grade recorded set measurements without changing the historical observations."""

from decimal import Decimal

from models.progression_vnext.assessment import (
    ProgressionPath,
    Restriction,
    RestrictionScope,
    SetAssessment,
)
from models.progression_vnext.context import HistoricalContext, HistoricalPhase, MeasurementUnit
from models.progression_vnext.evidence import EvidenceClass, EvidenceRefs, RecordedLoad, SetEvidence
from models.progression_vnext.performance import (
    MeasuredSet,
    MeasurementState,
    RangePosition,
    ReservePosition,
)
from models.progression_vnext.policy import LoadPolicy, VNextPolicy
from models.set_load import SetLoad


def _measurement(raw):
    if raw is None:
        return None, MeasurementState.MISSING
    if type(raw) is int and raw >= 0:
        return raw, MeasurementState.VALID
    return None, MeasurementState.INVALID


def _range_position(quantity, prescription):
    if quantity is None or prescription is None:
        return RangePosition.UNAVAILABLE
    if quantity < prescription.target_min:
        return RangePosition.BELOW
    if quantity > prescription.target_max:
        return RangePosition.ABOVE
    if quantity == prescription.target_max:
        return RangePosition.AT_CEILING
    return RangePosition.WITHIN


def _reserve_position(delta):
    if delta is None:
        return ReservePosition.UNAVAILABLE
    if delta > 0:
        return ReservePosition.ABOVE
    if delta < 0:
        return ReservePosition.BELOW
    return ReservePosition.AT_TARGET


def _measure_quantity(record, timed):
    if timed:
        if (
            record.duration_seconds in (None, 0)
            and type(record.repetitions) is int
            and record.repetitions > 0
        ):
            return None, MeasurementState.INVALID
        return _measurement(record.duration_seconds)
    if record.duration_seconds is not None and (
        type(record.duration_seconds) is not int or record.duration_seconds != 0
    ):
        return None, MeasurementState.INVALID
    return _measurement(record.repetitions)


def _minimum(quantity, reserve_delta, prescription, timed):
    if quantity is None or prescription is None or (not timed and reserve_delta is None):
        return None, None
    minimum = prescription.target_min
    if timed:
        return quantity < minimum, quantity >= minimum
    return (
        (quantity < minimum and reserve_delta <= 0) or (quantity == minimum and reserve_delta < 0),
        quantity >= minimum and reserve_delta >= 0,
    )


def _nominal_load(load):
    if load is None:
        return None
    added = Decimal(str(load.external_weight_kg))
    if load.load_type == "external":
        return added
    if load.body_mass_kg is None or load.assistance_kg is None:
        return None
    return Decimal(str(load.body_mass_kg)) + added - Decimal(str(load.assistance_kg))


def fits_body_mass_window(
    reference: SetLoad, observations: tuple[SetLoad, ...], policy: LoadPolicy
) -> bool:
    """Compare the full recorded mass spread at the latest reference tolerance."""
    masses = (reference.body_mass_kg, *(item.body_mass_kg for item in observations))
    if any(mass is None for mass in masses):
        return False
    measured = tuple(Decimal(str(mass)) for mass in masses)
    tolerance = min(
        measured[0] * Decimal(str(policy.body_mass_relative_tolerance)),
        Decimal(str(policy.body_mass_tolerance_cap_kg)),
    )
    return max(measured) - min(measured) <= tolerance


def _setting_state(recorded):
    if isinstance(recorded, SetLoad):
        return (
            MeasurementState.MISSING if recorded.assistance_kg is None else MeasurementState.VALID
        )
    if isinstance(recorded, RecordedLoad):
        if recorded.convention in ("external", "bodyweight", "assisted_bodyweight"):
            if recorded.weight_kg is None:
                return MeasurementState.MISSING
            try:
                SetLoad(
                    recorded.convention,
                    recorded.weight_kg,
                    recorded.body_mass_kg,
                    recorded.assistance_kg,
                )
            except (ValueError, OverflowError):
                return MeasurementState.INVALID
        return MeasurementState.UNVERIFIED
    return MeasurementState.MISSING


def _local_limits(
    evidence, quantity_state, reserve_state, delta, position, setting_state, rir, policy
):
    if evidence.slot.number is None:
        yield "working_slot_unresolved"
    if evidence.interpretation.kind not in ("working", "timed"):
        yield evidence.interpretation.reason
    if quantity_state is not MeasurementState.VALID:
        yield f"quantity_{quantity_state}"
    if setting_state is not MeasurementState.VALID:
        yield f"load_setting_{setting_state}"
    if position in (RangePosition.AT_CEILING, RangePosition.ABOVE):
        yield "quantity_ceiling"
    if reserve_state is not MeasurementState.NOT_APPLICABLE:
        if reserve_state is not MeasurementState.VALID:
            yield f"reserve_{reserve_state}"
        elif delta is None:
            yield "target_reserve_missing"
        elif delta < 0:
            yield "reserve_below_target"
        elif position is RangePosition.BELOW and delta < policy.repetitions.additional_rir:
            yield "below_minimum_requires_additional_reserve"
        elif 0 < delta < policy.repetitions.additional_rir:
            yield "additional_reserve_threshold_unmet"
        if (
            rir is not None
            and rir > policy.repetitions.high_rir_threshold
            and evidence.interpretation.kind == "working"
        ):
            yield "high_rir_verification_required"


def _quantity_history_required(timed, position, reserve_delta, policy):
    if timed:
        return policy.timed.confirmations
    if position is RangePosition.BELOW:
        return policy.repetitions.below_minimum_confirmations
    if reserve_delta == 0:
        return policy.repetitions.at_target_confirmations
    return policy.history.baseline_executions


def measure_set(
    evidence: SetEvidence, context: HistoricalContext, policy: VNextPolicy
) -> MeasuredSet:
    record = evidence.observation
    prescription = context.prescription
    timed = (
        prescription.unit is MeasurementUnit.SECONDS
        if prescription is not None
        else evidence.interpretation.kind == "timed"
    )
    ordinary_signals = context.phase is not HistoricalPhase.DELOAD
    if not ordinary_signals:
        # A saved ordinary prescription does not establish a deload target.
        prescription = None
    quantity, quantity_state = _measure_quantity(record, timed)
    rir, reserve_state = (
        (None, MeasurementState.NOT_APPLICABLE) if timed else _measurement(record.rir)
    )
    target_rir = prescription.target_rir if prescription is not None else None
    working = evidence.interpretation.kind in ("working", "timed")
    delta = rir - target_rir if working and rir is not None and target_rir is not None else None
    range_position = _range_position(quantity, prescription)
    failure, attained = _minimum(quantity if working else None, delta, prescription, timed)
    ceiling = (
        range_position in (RangePosition.AT_CEILING, RangePosition.ABOVE)
        if range_position is not RangePosition.UNAVAILABLE
        else None
    )
    load = record.load if isinstance(record.load, SetLoad) else None
    setting_state = _setting_state(record.load)
    refs = EvidenceRefs((record.source.execution,), (record.source,))
    restrictions = tuple(
        Restriction(code, RestrictionScope.SET, refs, evidence.slot.number)
        for code in _local_limits(
            evidence,
            quantity_state,
            reserve_state,
            delta,
            range_position,
            setting_state,
            rir,
            policy,
        )
    )
    eligible = frozenset()
    if not restrictions and evidence.classification is EvidenceClass.COMPARABLE:
        eligible = frozenset((ProgressionPath.TIME if timed else ProgressionPath.REPS,))
    return MeasuredSet(
        assessment=SetAssessment(
            evidence,
            rir_delta=delta,
            estimated_capacity=(
                quantity + rir
                if ordinary_signals and working and quantity is not None and rir is not None
                else None
            ),
            duration_seconds=quantity if timed else None,
            at_ceiling=ceiling,
            minimum_failure=failure,
            restrictions=restrictions,
            eligible_paths=eligible,
        ),
        quantity=quantity,
        quantity_state=quantity_state,
        reserve_state=reserve_state,
        reserve_position=_reserve_position(delta),
        range_position=range_position,
        minimum_attained=attained,
        loading=load,
        setting_state=setting_state,
        nominal_load_kg=_nominal_load(load),
        quantity_history_required=(
            _quantity_history_required(timed, range_position, delta, policy) if eligible else None
        ),
    )
