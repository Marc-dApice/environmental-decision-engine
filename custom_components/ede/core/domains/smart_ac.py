"""Opt-in Smart AC domain: bound readings, deterministic shadow plan and evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from math import isfinite
from typing import TYPE_CHECKING, Any, Never, cast
from zoneinfo import ZoneInfo

from ..contracts import DataType, LogicalInputContract, ScalarValue
from ..errors import ConfigurationError
from ..identifiers import validate_domain
from ..rules import Outcome, ShadowDecision, arbitrate, eligible_value
from .smart_ac_demand import DemandMemory, DemandSettings, DemandSnapshot, plan_demand
from .smart_ac_zones import (
    EligibilityMode,
    ExtremeMode,
    Period,
    ZoneConfig,
    ZoneObservation,
    ZonePolicyConfig,
    evaluate_zone,
)

if TYPE_CHECKING:
    from ..source_manager import ResolvedInput

DOMAIN = "smart_ac"
_INPUT_TYPES: dict[str, tuple[DataType, str | None]] = {
    "core_setpoint": (DataType.NUMBER, "°C"),
    "core_variance": (DataType.NUMBER, "°C"),
    "demand_active": (DataType.BOOLEAN, None),
    "remaining_minutes": (DataType.NUMBER, "min"),
    "battery_soc": (DataType.NUMBER, "%"),
    "battery_runtime": (DataType.NUMBER, "h"),
    "already_cooling": (DataType.BOOLEAN, None),
    "manual_override": (DataType.BOOLEAN, None),
    "period": (DataType.TEXT, None),
    "indoor_temperature": (DataType.NUMBER, "°C"),
    "outdoor_temperature": (DataType.NUMBER, "°C"),
    "door_open": (DataType.BOOLEAN, None),
}
_ZONE_TYPES: dict[str, tuple[DataType, str | None]] = {
    "temperature": (DataType.NUMBER, "°C"),
    "occupied": (DataType.BOOLEAN, None),
    "override": (DataType.BOOLEAN, None),
    "offset": (DataType.NUMBER, "°C"),
}
_PATH = "$.domains.smart_ac.settings"


@dataclass(frozen=True, slots=True)
class ZoneBinding:
    config: ZoneConfig
    readings: tuple[tuple[str, str], ...]
    additional_overrides: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SmartACConfig:
    readings: tuple[tuple[str, str], ...]
    zones: tuple[ZoneBinding, ...]
    demand: DemandSettings
    zone_policy: ZonePolicyConfig

    @property
    def input_ids(self) -> frozenset[str]:
        return frozenset(
            [value for _, value in self.readings]
            + [value for zone in self.zones for _, value in zone.readings]
            + [value for zone in self.zones for value in zone.additional_overrides]
        )


@dataclass(slots=True)
class SmartACMemory:
    demand: DemandMemory | None = None
    period: Period | None = None
    calls: dict[str, bool | None] = field(default_factory=dict)
    reset_offsets: dict[str, float | None] = field(default_factory=dict)


def _fail(message: str) -> Never:
    raise ConfigurationError(_PATH, message)


# Keep parsing at configuration time, before activation or entity changes.
def _mapping(raw: object, allowed: set[str], required: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict) or not required <= raw.keys() or not raw.keys() <= allowed:
        _fail("invalid or unexpected settings fields")
    return cast(dict[str, Any], raw)


def _float(row: dict[str, Any], name: str, default: float) -> float:
    value = row.get(name, default)
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        _fail(f"{name} requires a finite number")
    try:
        numeric = float(value)
    except OverflowError:
        _fail(f"{name} requires a finite number")
    if not isfinite(numeric):
        _fail(f"{name} requires a finite number")
    return numeric


def _int(row: dict[str, Any], name: str, default: int) -> int:
    value = row.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1000:
        _fail(f"{name} requires an integer between 0 and 1000")
    return int(value)


def _slug(value: object) -> str:
    if not isinstance(value, str) or len(value) > 50:
        _fail("invalid zone or group ID")
    try:
        return validate_domain(value)
    except ValueError as err:
        raise ConfigurationError(_PATH, "invalid zone or group ID") from err


def parse_smart_ac(raw: object, contracts: tuple[LogicalInputContract, ...]) -> SmartACConfig:
    """Validate bounded domain settings and all referenced typed EDE readings."""
    root = _mapping(
        raw, {"inputs", "zones", "demand_settings", "zone_settings"}, {"inputs", "zones"}
    )
    by_id = {item.identifier: item for item in contracts}

    def bind(
        raw: object, types: dict[str, tuple[DataType, str | None]]
    ) -> tuple[tuple[str, str], ...]:
        row = _mapping(raw, set(types), set(types))
        result: list[tuple[str, str]] = []
        for key, (kind, unit) in types.items():
            ref = row[key]
            item = by_id.get(ref) if isinstance(ref, str) else None
            if (
                item is None
                or item.unit != unit
                or (
                    item.data_type is not kind
                    and not (
                        key in ("period", "extreme_mode") and item.data_type is DataType.CATEGORICAL
                    )
                )
            ):
                _fail(f"{key} requires a known {kind.value} reading with unit {unit}")
            result.append((key, cast(str, ref)))
        return tuple(result)

    raw_inputs = root["inputs"]
    optional_mode = isinstance(raw_inputs, dict) and "extreme_mode" in raw_inputs
    types = {**_INPUT_TYPES, **({"extreme_mode": (DataType.TEXT, None)} if optional_mode else {})}
    readings = bind(raw_inputs, types)
    d = _mapping(
        root.get("demand_settings", {}),
        {
            "reserve_percent",
            "shutdown_buffer_percent",
            "rundown_minutes",
            "widened_variance",
            "warm_shift",
            "reassess_minutes",
            "max_setpoint",
        },
        set(),
    )
    demand = DemandSettings(
        _float(d, "reserve_percent", 10),
        _float(d, "shutdown_buffer_percent", 2),
        _float(d, "rundown_minutes", 20),
        _float(d, "widened_variance", 2),
        _float(d, "warm_shift", 0.5),
        _float(d, "reassess_minutes", 15),
        _float(d, "max_setpoint", 30),
    )
    if not demand.valid():
        _fail("invalid demand settings")
    z = _mapping(
        root.get("zone_settings", {}),
        {
            "extreme_mode",
            "extreme_delta",
            "extreme_bias",
            "extreme_limit",
            "open_door_groups",
            "unused_rank_penalty",
            "door_rank_penalty",
            "eligibility_mode",
        },
        set(),
    )
    strategy = z.get("extreme_mode", "none")
    eligibility_mode = z.get("eligibility_mode", "measured_occupancy")
    if eligibility_mode not in ("measured_occupancy", "owner_schedule"):
        _fail("unknown zone eligibility mode")
    if strategy not in ("none", "bias", "narrow"):
        _fail("unknown extreme mode")
    groups = z.get("open_door_groups", [])
    if not isinstance(groups, list) or len(groups) > 16:
        _fail("invalid door groups")
    delta = _float(z, "extreme_delta", 10)
    bias = _float(z, "extreme_bias", 1)
    limit = _float(z, "extreme_limit", 1)
    if not 0 <= delta <= 40 or not 0 <= bias <= 5 or not 0 <= limit <= 5:
        _fail("invalid extreme temperature settings")
    zone_policy = ZonePolicyConfig(
        variance=1,
        extreme_delta=delta,
        extreme_mode=cast(ExtremeMode, strategy),
        extreme_bias=bias,
        extreme_limit=limit,
        open_door_groups=tuple(_slug(x) for x in groups),
        unused_rank_penalty=_int(z, "unused_rank_penalty", 100),
        door_rank_penalty=_int(z, "door_rank_penalty", 100),
        eligibility_mode=cast(EligibilityMode, eligibility_mode),
    )
    rows = root["zones"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
        _fail("one to sixteen zone records required")
    zones: list[ZoneBinding] = []
    seen: set[str] = set()
    for item in rows:
        row = _mapping(
            item,
            {
                "id",
                "group",
                "day_rank",
                "night_rank",
                "min_offset",
                "max_offset",
                "inputs",
                "eligible_periods",
                "additional_overrides",
            },
            {"id", "group", "day_rank", "night_rank", "inputs"},
        )
        zone_id, group = _slug(row["id"]), _slug(row["group"])
        if zone_id in seen:
            _fail("duplicate zone ID")
        seen.add(zone_id)
        low, high = _float(row, "min_offset", -2), _float(row, "max_offset", 2)
        if not -5 <= low <= 0 <= high <= 5:
            _fail("zone offset limits must contain zero and be within +/-5 C")
        periods = row.get("eligible_periods")
        if eligibility_mode == "owner_schedule":
            if (
                not isinstance(periods, list)
                or any(p not in ("day", "night") for p in periods)
                or len(set(periods)) != len(periods)
            ):
                _fail("owner schedule requires explicit unique eligible periods for every zone")
        elif "eligible_periods" in row:
            _fail("eligible periods require explicit owner schedule mode")
        zone_readings = bind(row["inputs"], _ZONE_TYPES)
        extras = row.get("additional_overrides", [])
        if not isinstance(extras, list) or len(extras) > 8:
            _fail("invalid additional room overrides")
        primary_override = dict(zone_readings)["override"]
        if any(
            not isinstance(ref, str)
            or ref not in by_id
            or by_id[ref].data_type is not DataType.BOOLEAN
            or by_id[ref].unit is not None
            or ref == primary_override
            for ref in extras
        ) or len(set(extras)) != len(extras):
            _fail("additional overrides require distinct known boolean readings")
        config = ZoneConfig(
            zone_id,
            group,
            _int(row, "day_rank", 0),
            _int(row, "night_rank", 0),
            low,
            high,
            cast(tuple[Period, ...], tuple(periods)) if periods is not None else None,
        )
        zones.append(ZoneBinding(config, zone_readings, tuple(extras)))
    return SmartACConfig(readings, tuple(zones), demand, zone_policy)


def evaluate_smart_ac(
    config: SmartACConfig,
    resolve: Callable[[str], ResolvedInput],
    at: datetime,
    revision: str,
    zone: ZoneInfo,
    memory: SmartACMemory,
) -> dict[str, object]:
    """Use one snapshot, keep hysteresis/offset reset in memory, never actuate."""
    resolved = {key: resolve(key) for key in sorted(config.input_ids)}
    values = {key: eligible_value(item, at) for key, item in resolved.items()}
    evidence = {
        key: {
            "value": values[key],
            "source": item.selected_source_id,
            "quality": item.quality.value,
            "observed_at": item.observation.effective_timestamp.isoformat()
            if item.observation
            else None,
            "valid_until": item.valid_until.isoformat() if item.valid_until else None,
        }
        for key, item in resolved.items()
    }

    def num(value: ScalarValue | None) -> float | None:
        return (
            float(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None
        )

    def boolean(value: ScalarValue | None) -> bool | None:
        return value if isinstance(value, bool) else None

    data = {key: values[ref] for key, ref in config.readings}
    core, variance = num(data["core_setpoint"]), num(data["core_variance"])
    local_day = at.astimezone(zone).date().isoformat()
    plan = plan_demand(
        DemandSnapshot(
            at,
            revision,
            local_day if data["demand_active"] is True else None,
            boolean(data["demand_active"]),
            num(data["remaining_minutes"]),
            num(data["battery_soc"]),
            num(data["battery_runtime"]),
            boolean(data["already_cooling"]),
            boolean(data["manual_override"]),
            core if core is not None else float("nan"),
            variance if variance is not None else float("nan"),
        ),
        config.demand,
        memory.demand,
    )
    memory.demand = plan.memory
    period = cast(Period, data["period"]) if data["period"] in ("day", "night") else None
    transition = memory.period == "day" and period == "night"
    strategy = data.get("extreme_mode", config.zone_policy.extreme_mode)
    selected_policy = (
        replace(config.zone_policy, extreme_mode=cast(ExtremeMode, strategy))
        if strategy in ("none", "bias", "narrow")
        else None
    )
    result_zones: list[dict[str, object]] = []
    for binding in config.zones:
        z = binding.config
        obs = {key: values[ref] for key, ref in binding.readings}
        override_values = [
            boolean(obs["override"]),
            *(boolean(values[ref]) for ref in binding.additional_overrides),
        ]
        effective_override = (
            True
            if any(v is True for v in override_values)
            else (None if any(v is None for v in override_values) else False)
        )
        raw_offset = num(obs["offset"])
        if transition:
            memory.reset_offsets[z.zone_id] = raw_offset
        if z.zone_id in memory.reset_offsets and raw_offset is not None:
            latch = memory.reset_offsets[z.zone_id]
            if latch is None:
                memory.reset_offsets[z.zone_id] = raw_offset
            elif raw_offset != latch:
                memory.reset_offsets.pop(z.zone_id)
        reset = z.zone_id in memory.reset_offsets
        effective_request = 0.0 if reset else raw_offset
        if (
            core is None
            or variance is None
            or period is None
            or raw_offset is None
            or selected_policy is None
        ):
            memory.calls[z.zone_id] = None
            result_zones.append(
                {
                    "zone_id": z.zone_id,
                    "reason": "unknown_extreme_policy"
                    if selected_policy is None
                    else "missing_comfort_input",
                    "requested_offset": raw_offset,
                    "call": None,
                    "action_sent": False,
                    "occupancy": boolean(obs["occupied"]),
                    "eligible_by_owner_policy": None,
                    "eligibility_source": config.zone_policy.eligibility_mode,
                    "override_sources": {
                        dict(binding.readings)["override"]: override_values[0],
                        **dict(zip(binding.additional_overrides, override_values[1:], strict=True)),
                    },
                }
            )
            continue
        zone_result = evaluate_zone(
            z,
            ZoneObservation(
                num(obs["temperature"]),
                boolean(obs["occupied"]),
                effective_override,
                cast(float, effective_request),
                memory.calls.get(z.zone_id, False),
            ),
            replace(
                selected_policy,
                variance=plan.effective_variance
                if plan.effective_variance is not None
                else variance,
            ),
            house_target=plan.effective_setpoint if plan.effective_setpoint is not None else core,
            mode="cool",
            period=period,
            previous_period=memory.period,
            indoor_temperature=num(data["indoor_temperature"]),
            outdoor_temperature=num(data["outdoor_temperature"]),
            door_open=boolean(data["door_open"]),
        )
        memory.calls[z.zone_id] = zone_result.call
        energy_result = plan.arbitration.outcome
        decisions = (
            ShadowDecision(
                "energy_guard",
                energy_result if energy_result is not Outcome.RECOMMEND else Outcome.WITHHOLD,
                plan.reason if energy_result is not Outcome.RECOMMEND else "no_matching_clause",
                output=z.zone_id,
                evaluated_at=at.isoformat(),
                revision=revision,
                priority=1,
            ),
            ShadowDecision(
                "zone_comfort",
                Outcome.WITHHOLD
                if zone_result.call is None
                else Outcome.RECOMMEND
                if zone_result.call
                else Outcome.DECLINE,
                zone_result.reason,
                output=z.zone_id,
                evaluated_at=at.isoformat(),
                revision=revision,
                priority=100,
            ),
        )
        (arbitration,) = arbitrate(decisions)
        row: dict[str, object] = asdict(zone_result)
        row.update(
            requested_offset=raw_offset,
            reset_requested=reset,
            arbitration=arbitration.to_dict(),
            action_sent=False,
            override_sources={
                dict(binding.readings)["override"]: override_values[0],
                **dict(zip(binding.additional_overrides, override_values[1:], strict=True)),
            },
        )
        result_zones.append(row)
    if period is not None:
        memory.period = period
    return {
        "schema_version": 1,
        "mode": "shadow",
        "revision": revision,
        "evaluated_at": at.isoformat(),
        "demand": plan.to_dict(),
        "zones": result_zones,
        "evidence": evidence,
        "action_sent": False,
    }
