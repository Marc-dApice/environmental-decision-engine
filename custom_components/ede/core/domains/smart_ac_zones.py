"""Portable observation-only zone comfort recommendations.

Temperatures and offsets use degrees Celsius. No equipment instructions are emitted.
A caller must separately apply capacity, airflow, minimum runtime and authority gates.
"""

from dataclasses import dataclass
from math import isfinite
from typing import Literal

Mode = Literal["cool", "heat"]
Period = Literal["day", "night"]
ExtremeMode = Literal["none", "bias", "narrow"]


@dataclass(frozen=True, slots=True)
class ZoneConfig:
    zone_id: str
    group: str
    day_rank: int
    night_rank: int
    min_offset: float = -2
    max_offset: float = 2


@dataclass(frozen=True, slots=True)
class ZoneObservation:
    temperature: float | None
    occupied: bool | None
    override: bool | None
    requested_offset: float = 0
    previous_call: bool | None = False


@dataclass(frozen=True, slots=True)
class ZonePolicyConfig:
    variance: float
    extreme_delta: float | None = None
    extreme_mode: ExtremeMode = "none"
    extreme_bias: float = 0
    extreme_limit: float | None = None
    open_door_groups: tuple[str, ...] = ()
    unused_rank_penalty: int = 100
    door_rank_penalty: int = 100


@dataclass(frozen=True, slots=True)
class ZoneDecision:
    zone_id: str
    requested_offset: float
    effective_offset: float | None
    target: float | None
    lower: float | None
    upper: float | None
    selectable_min: float | None
    selectable_max: float | None
    rank: int | None
    call: bool | None
    reason: str
    reset_requested: bool = False
    offset_reason: str = "unchanged"


def _finite(value: float | None) -> bool:
    return value is not None and isfinite(value)


def evaluate_zone(
    zone: ZoneConfig,
    observation: ZoneObservation,
    policy: ZonePolicyConfig,
    *,
    house_target: float,
    mode: Mode,
    period: Period,
    previous_period: Period | None = None,
    indoor_temperature: float | None = None,
    outdoor_temperature: float | None = None,
    door_open: bool | None = None,
) -> ZoneDecision:
    """Evaluate a single zone; lower rank means higher priority.

    Call is a comfort demand recommendation, not a command. Unknown data cannot
    authorise a call. Unknown occupancy is ranked separately from confirmed use.
    The caller owns persistence of requested_offset after a day-to-night reset.
    """
    reset = previous_period == "day" and period == "night"
    request = observation.requested_offset

    def hold(reason: str) -> ZoneDecision:
        return ZoneDecision(
            zone.zone_id,
            request,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            reason,
            reset,
        )

    if (
        not all(
            map(
                isfinite,
                (
                    house_target,
                    request,
                    zone.min_offset,
                    zone.max_offset,
                    policy.variance,
                    policy.extreme_bias,
                ),
            )
        )
        or not zone.min_offset <= 0 <= zone.max_offset
        or policy.variance <= 0
        or policy.extreme_bias < 0
        or min(zone.day_rank, zone.night_rank, policy.unused_rank_penalty, policy.door_rank_penalty)
        < 0
        or mode not in ("cool", "heat")
        or period not in ("day", "night")
        or policy.extreme_mode not in ("none", "bias", "narrow")
        or (
            policy.extreme_mode != "none"
            and (
                policy.extreme_delta is None
                or not isfinite(policy.extreme_delta)
                or policy.extreme_delta < 0
            )
        )
        or (
            policy.extreme_mode == "narrow"
            and (
                policy.extreme_limit is None
                or not isfinite(policy.extreme_limit)
                or policy.extreme_limit < 0
            )
        )
    ):
        return hold("invalid_configuration")

    low, high = zone.min_offset, zone.max_offset
    candidate = 0.0 if reset else request
    offset_reason = "night_reset" if reset else "unchanged"
    if policy.extreme_mode != "none":
        if (
            indoor_temperature is None
            or outdoor_temperature is None
            or not _finite(indoor_temperature)
            or not _finite(outdoor_temperature)
        ):
            return hold("unknown_extreme_delta")
        delta = (
            outdoor_temperature - indoor_temperature
            if mode == "cool"
            else indoor_temperature - outdoor_temperature
        )
        if policy.extreme_delta is not None and delta >= policy.extreme_delta:
            if policy.extreme_mode == "narrow" and policy.extreme_limit is not None:
                low = max(low, -policy.extreme_limit)
                high = min(high, policy.extreme_limit)
                offset_reason += ":extreme_narrow"
            elif policy.extreme_mode == "bias":
                candidate += policy.extreme_bias if mode == "cool" else -policy.extreme_bias
                offset_reason += ":extreme_bias"
    effective = max(low, min(high, candidate))
    if effective != candidate:
        offset_reason += ":clamped"
    target = house_target + effective
    lower, upper = target - policy.variance, target + policy.variance
    rank = zone.day_rank if period == "day" else zone.night_rank
    if observation.occupied is not True:
        rank += policy.unused_rank_penalty
    if zone.group in policy.open_door_groups and door_open is not False:
        rank += policy.door_rank_penalty

    call: bool | None = None
    if observation.override is not False:
        reason = "manual_override" if observation.override is True else "unknown_override"
    elif observation.temperature is None or not _finite(observation.temperature):
        reason = "unknown_temperature"
    elif observation.occupied is None:
        reason = "unknown_occupancy"
    else:
        if mode == "cool":
            call = (
                True
                if observation.temperature > upper
                else False
                if observation.temperature <= target
                else observation.previous_call
            )
        else:
            call = (
                True
                if observation.temperature < lower
                else False
                if observation.temperature >= target
                else observation.previous_call
            )
        reason = (
            "unknown_previous_call" if call is None else "comfort_call" if call else "satisfied"
        )
    return ZoneDecision(
        zone.zone_id,
        request,
        effective,
        target,
        lower,
        upper,
        low,
        high,
        rank,
        call,
        reason,
        reset,
        offset_reason,
    )
