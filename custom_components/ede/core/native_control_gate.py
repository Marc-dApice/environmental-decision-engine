"""Deterministic guarded native control proposal; no Home Assistant service calls."""

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import TypeGuard, cast


class Op(StrEnum):
    HOLD = "hold"
    OPEN = "open"
    CLOSE = "close"
    START = "start"
    STOP = "stop"
    SETPOINT = "setpoint"
    FAN = "fan"


@dataclass(frozen=True)
class Snapshot:
    # Every boolean is tri-state; values are from one fresh qualified snapshot.
    owner_ede: bool | None
    legacy_quiesced: bool | None
    fresh: bool | None
    override: bool | None
    demand: bool | None
    energy: str
    cooling: bool | None
    since_on_s: float | None
    since_off_s: float | None
    desired: dict[str, bool | None]
    open: dict[str, bool | None]
    # Physical proof, not just a switch command. Weights from commissioned airflow.
    position: dict[str, float | None]
    configuration_verified: bool = False
    unmanaged_zones: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Policy:
    weights: dict[str, float]
    min_airflow: float
    min_run_s: float
    min_idle_s: float
    # Conservative, provisional timing must be independently confirmed.
    zones_verified: bool = False


@dataclass(frozen=True)
class Decision:
    op: Op
    reason: str
    zone: str | None = None
    value: float | str | None = None


def number(x: object) -> TypeGuard[float]:
    return type(x) in (int, float) and isfinite(cast(float, x))


def plan(s: Snapshot, p: Policy) -> Decision:
    def hold(reason: str) -> Decision:
        return Decision(Op.HOLD, reason)

    if s.owner_ede is not True or s.legacy_quiesced is not True:
        return hold("exclusive_ownership_unproven")
    if s.override is not False:
        return hold("manual_override_or_unknown")
    if s.fresh is not True or type(s.cooling) is not bool:
        return hold("stale_or_unknown_equipment")
    zones = set(p.weights)
    if not (
        p.zones_verified
        and s.configuration_verified
        and zones
        and set(s.desired) == zones
        and set(s.open) == zones
        and set(s.position) == zones
        and s.unmanaged_zones <= zones
        and all(number(v) and v > 0 for v in p.weights.values())
        and number(p.min_airflow)
        and 0 < p.min_airflow <= sum(p.weights.values())
        and number(p.min_run_s)
        and p.min_run_s > 0
        and number(p.min_idle_s)
        and p.min_idle_s > 0
    ):
        return hold("uncommissioned_or_invalid_policy")
    if type(s.demand) is not bool or s.energy not in ("permit", "conserve", "stop"):
        return hold("energy_guard_unknown")
    if any(type(v) is not bool for v in s.open.values()) or any(
        not number(v) or not 0 <= v <= 100 for v in s.position.values()
    ):
        return hold("unverified_damper_feedback")
    positions = cast(dict[str, float], s.position)
    # A positive opening is physical feedback only with commissioning. A 100%
    # command is not a substitute for feedback. Never infer airflow by zone count.
    capacity = sum(p.weights[z] * positions[z] / 100 for z in zones if s.open[z])
    if s.cooling and capacity < p.min_airflow:
        # Safety intervention: stop cooling, never close a damper. Needs explicit commissioning.
        return Decision(Op.STOP, "minimum_airflow_lost")
    if s.cooling and s.energy == "stop":
        return Decision(Op.STOP, "reserve_guard")
    managed = zones - s.unmanaged_zones
    if any(type(s.desired[z]) is not bool for z in managed):
        return hold("zone_demand_unknown")
    if not s.cooling and (s.demand or s.energy != "permit"):
        return hold("demand_blocks_new_cooling")
    # Open first; do not assume immediate physical response. Controller must
    # serialize and positively acknowledge the single next operation.
    if any(s.desired[z] for z in managed):
        for z in sorted(managed):
            if s.desired[z] and not s.open[z]:
                return Decision(Op.OPEN, "establish_requested_path", z)
    if not s.cooling:
        if not any(s.desired[z] for z in managed):
            return hold("idle_no_demand")
        if s.demand or s.energy != "permit":
            return hold("demand_blocks_new_cooling")
        if not number(s.since_off_s) or s.since_off_s < p.min_idle_s:
            return hold("minimum_idle_not_elapsed")
        # Only qualified desired-zone airflow is counted at start.
        desired_capacity = sum(
            p.weights[z] * positions[z] / 100 for z in managed if s.desired[z] and s.open[z]
        )
        if desired_capacity < p.min_airflow:
            return hold("insufficient_confirmed_requested_airflow")
        return Decision(Op.START, "comfort_and_energy_permit")
    if not any(s.desired[z] for z in managed):
        if any(s.open[z] for z in s.unmanaged_zones):
            return hold("manual_zone_remains_open")
        if not number(s.since_on_s) or s.since_on_s < p.min_run_s:
            return hold("minimum_run_not_elapsed")
        return Decision(Op.STOP, "no_zone_demand")
    # Close unwanted zone only if other currently confirmed paths suffice.
    for z in sorted(managed):
        if not s.desired[z] and s.open[z]:
            remaining = sum(
                p.weights[x] * positions[x] / 100 for x in managed if x != z and s.open[x]
            )
            if remaining >= p.min_airflow:
                return Decision(Op.CLOSE, "retain_commissioned_airflow", z)
    return hold("no_safe_change")


@dataclass(frozen=True)
class Adjustment:
    """Independent commissioned policy values, separate from actual feedback."""

    target_c: float | None
    observed_target_c: float | None
    fan: str | None
    observed_fan: str | None
    min_c: float
    max_c: float
    step_c: float
    fan_modes: frozenset[str]
    verified: bool
    # Qualified independent observation, not an assumed service result.
    fresh: bool | None
    conservation_warm_shift: bool = False


def plan_complete(s: Snapshot, p: Policy, adjustment: Adjustment | None = None) -> Decision:
    """Prefer compressor/airflow work; allow verified comfort adjustment only when safe."""
    d = plan(s, p)
    if d.op is not Op.HOLD or d.reason != "no_safe_change":
        return d
    a = adjustment
    if a is None or a.verified is not True or a.fresh is not True:
        return d
    if not s.cooling:
        return d
    if any(s.open[z] for z in s.unmanaged_zones):
        return Decision(Op.HOLD, "manual_zone_global_adjustment_withheld")
    demand_adjustment = (
        s.demand is True and s.energy == "conserve" and a.conservation_warm_shift is True
    )
    if not demand_adjustment and (s.demand is not False or s.energy != "permit"):
        return d
    if (
        not all(number(v) for v in (a.min_c, a.max_c, a.step_c))
        or not a.min_c < a.max_c
        or a.step_c <= 0
    ):
        return Decision(Op.HOLD, "uncommissioned_adjustment_limits")
    target = a.target_c
    actual = a.observed_target_c
    if not number(target) or not number(actual) or not a.min_c <= target <= a.max_c:
        return Decision(Op.HOLD, "setpoint_policy_or_feedback_unknown")
    steps = (target - a.min_c) / a.step_c
    if abs(steps - round(steps)) > 1e-8:
        return Decision(Op.HOLD, "setpoint_off_step")
    if demand_adjustment:
        if target > actual + 1e-8:
            return Decision(Op.SETPOINT, "commissioned_conservation_warm_shift", value=target)
        return Decision(Op.HOLD, "demand_never_reduce_target")
    if abs(target - actual) > 1e-8:
        return Decision(Op.SETPOINT, "independent_owner_target", value=target)
    if not a.fan_modes or a.fan not in a.fan_modes or a.observed_fan not in a.fan_modes:
        return Decision(Op.HOLD, "fan_policy_or_feedback_unknown")
    if a.fan != a.observed_fan:
        return Decision(Op.FAN, "commissioned_fan_policy", value=a.fan)
    return d


def scheduled_target(
    hour: int, minute: int, day_target: float, night_target: float
) -> tuple[str, float]:
    """Owner targets are independent of equipment feedback. All times HA local.
    At each half-hour from 19:30 reduce toward the night target, never below it.
    """
    if not (
        0 <= hour < 24
        and 0 <= minute < 60
        and number(day_target)
        and number(night_target)
        and 12 <= day_target <= 35
        and 12 <= night_target <= 35
    ):
        raise ValueError("invalid configured owner schedule target")
    nth = hour * 60 + minute
    if nth < 7 * 60 or nth >= 22 * 60:
        return "night", night_target
    if nth < 19 * 60 + 30 or day_target <= night_target:
        return "day", day_target
    steps = (nth - (19 * 60 + 30)) // 30 + 1
    return "day", max(night_target, day_target - 0.5 * steps)
