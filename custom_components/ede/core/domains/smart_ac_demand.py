"""Portable observation-only demand-window guard for cooling.

It proposes a comfort policy, never a device action. All inputs must come from
a single eligible EDE observation snapshot; missing is not zero or false.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from math import isfinite

from ..rules import Arbitration, Outcome, ShadowDecision, arbitrate


class DemandStage(StrEnum):
    NORMAL = "normal"
    WIDEN = "widen_variance"
    WARM = "ease_setpoint"
    STOP = "stop_before_reserve"


@dataclass(frozen=True, slots=True)
class DemandSettings:
    """All values are configurable; defaults are provisional sandbox trial values."""

    reserve_percent: float = 10.0
    shutdown_buffer_percent: float = 2.0
    rundown_minutes: float = 20.0
    widened_variance: float = 2.0
    warm_shift: float = 0.5
    reassess_minutes: float = 15.0
    max_setpoint: float = 30.0

    def valid(self) -> bool:
        v = (
            self.reserve_percent,
            self.shutdown_buffer_percent,
            self.rundown_minutes,
            self.widened_variance,
            self.warm_shift,
            self.reassess_minutes,
            self.max_setpoint,
        )
        return (
            all(_number(x) for x in v)
            and 0 <= self.reserve_percent < 100
            and 0 < self.shutdown_buffer_percent < 100 - self.reserve_percent
            and 0 < self.rundown_minutes <= 60
            and 0.5 <= self.widened_variance <= 5
            and 0 < self.warm_shift <= 5
            and 0 < self.reassess_minutes <= 120
            and 12 <= self.max_setpoint <= 35
        )


@dataclass(frozen=True, slots=True)
class DemandSnapshot:
    at: datetime
    revision: str
    window_id: str | None
    demand_active: bool | None
    remaining_minutes: float | None
    battery_soc: float | None
    battery_runtime_hours: float | None
    already_cooling: bool | None
    manual_override: bool | None
    core_setpoint: float
    core_variance: float


@dataclass(frozen=True, slots=True)
class DemandMemory:
    window_id: str
    stage: DemandStage
    entered_at: datetime


@dataclass(frozen=True, slots=True)
class DemandPlan:
    snapshot: DemandSnapshot
    stage: DemandStage
    memory: DemandMemory | None
    effective_setpoint: float | None
    effective_variance: float | None
    forecast_shortfall_minutes: float | None
    arbitration: Arbitration
    reason: str
    action_sent: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "mode": "shadow",
            "stage": self.stage.value,
            "reason": self.reason,
            "effective_setpoint": self.effective_setpoint,
            "effective_variance": self.effective_variance,
            "forecast_shortfall_minutes": self.forecast_shortfall_minutes,
            "battery_soc": self.snapshot.battery_soc,
            "battery_runtime_hours": self.snapshot.battery_runtime_hours,
            "demand_remaining_minutes": self.snapshot.remaining_minutes,
            "arbitration": self.arbitration.to_dict(),
            "action_sent": False,
        }


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


DEFAULT_DEMAND_SETTINGS = DemandSettings()


def plan_demand(
    snapshot: DemandSnapshot,
    settings: DemandSettings = DEFAULT_DEMAND_SETTINGS,
    previous: DemandMemory | None = None,
) -> DemandPlan:
    """Recommend staged reduction, preserving explicit priority and uncertainty.

    Highest applicable guard wins. Once a demand window has raised the
    conservation stage, it is never automatically relaxed within that window.
    A STOP is latched until demand ends; no compressor command is generated.
    """
    s = snapshot
    valid_base = (
        settings.valid()
        and s.at.tzinfo is not None
        and s.at.utcoffset() is not None
        and _number(s.core_setpoint)
        and 12 <= s.core_setpoint <= settings.max_setpoint
        and _number(s.core_variance)
        and 0.5 <= s.core_variance <= 5
    )
    previous_valid = (
        previous is not None
        and s.window_id is not None
        and previous.window_id == s.window_id
        and previous.entered_at.tzinfo is not None
        and previous.entered_at.utcoffset() is not None
        and valid_base
        and previous.entered_at <= s.at
    )
    memory = previous if previous_valid else None
    stage = memory.stage if memory is not None else DemandStage.NORMAL
    remaining = s.remaining_minutes
    soc = s.battery_soc
    runtime = s.battery_runtime_hours
    known_remaining = remaining is not None and _number(remaining) and 0 < remaining <= 1440
    known_soc = soc is not None and _number(soc) and 0 <= soc <= 100
    known_runtime = runtime is not None and _number(runtime) and 0 <= runtime <= 100000
    shortage: float | None = None
    if known_remaining and known_runtime and remaining is not None and runtime is not None:
        shortage = max(0.0, remaining - runtime * 60)
    rules: list[ShadowDecision] = []

    def rule(name: str, priority: int, condition: bool, outcome: Outcome, reason: str) -> None:
        rules.append(
            ShadowDecision(
                name,
                outcome if condition else Outcome.WITHHOLD,
                reason if condition else "no_matching_clause",
                output="smart_ac.existing_cooling_permission",
                evaluated_at=s.at.isoformat(),
                revision=s.revision,
                priority=priority,
            )
        )

    active = s.demand_active is True
    hard_reserve = (
        active
        and known_soc
        and soc is not None
        and soc <= settings.reserve_percent + settings.shutdown_buffer_percent
    )
    hard_forecast = (
        active
        and known_runtime
        and runtime is not None
        and shortage is not None
        and shortage > 0
        and runtime * 60 <= settings.rundown_minutes
    )
    latched_stop = active and stage is DemandStage.STOP
    stopped = hard_reserve or hard_forecast or latched_stop
    incomplete = not known_remaining or not known_soc or not known_runtime or not s.window_id
    rule("invalid_settings", 1, not valid_base, Outcome.WITHHOLD, "invalid_settings")
    rule(
        "manual_override",
        2,
        s.manual_override is not False,
        Outcome.WITHHOLD,
        "manual_override_or_unknown",
    )
    rule(
        "demand_unknown",
        3,
        s.demand_active is not True and s.demand_active is not False,
        Outcome.WITHHOLD,
        "demand_window_unknown",
    )
    rule(
        "stop_before_reserve",
        10,
        stopped,
        Outcome.DECLINE,
        "reserve_buffer_reached"
        if hard_reserve
        else "rundown_time_required"
        if hard_forecast
        else "stop_latched",
    )
    rule(
        "no_new_cooling_in_demand_window",
        20,
        active and s.already_cooling is not True,
        Outcome.DECLINE if s.already_cooling is False else Outcome.WITHHOLD,
        "demand_window_blocks_start" if s.already_cooling is False else "cooling_state_unknown",
    )
    rule(
        "forecast_unavailable",
        30,
        active and incomplete,
        Outcome.WITHHOLD,
        "forecast_or_soc_unavailable",
    )
    rule(
        "conserve_energy",
        40,
        active and shortage is not None and shortage > 0,
        Outcome.RECOMMEND,
        "forecast_ends_before_demand_window",
    )
    rule("normal_comfort", 100, True, Outcome.RECOMMEND, "comfort_permitted")
    (result,) = arbitrate(tuple(rules))
    selected = result.selected or result.blocking
    reason = next((item.reason for item in rules if item.rule_id in selected), result.reason)
    if not valid_base:
        return DemandPlan(s, stage, memory, None, None, shortage, result, reason)

    if s.demand_active is False:
        stage, memory = DemandStage.NORMAL, None
    elif active and s.window_id and result.outcome is Outcome.DECLINE and stopped:
        stage = DemandStage.STOP
    elif (
        active
        and s.window_id
        and result.outcome is Outcome.RECOMMEND
        and shortage is not None
        and shortage > 0
    ):
        if stage is DemandStage.NORMAL:
            stage = DemandStage.WIDEN
        elif (
            stage is DemandStage.WIDEN
            and memory is not None
            and (s.at - memory.entered_at >= timedelta(minutes=settings.reassess_minutes))
        ):
            stage = DemandStage.WARM
    if active and s.window_id and (memory is None or memory.stage is not stage):
        memory = DemandMemory(s.window_id, stage, s.at)
    variance: float | None = (
        max(s.core_variance, settings.widened_variance)
        if stage in (DemandStage.WIDEN, DemandStage.WARM)
        else s.core_variance
    )
    setpoint: float | None = (
        min(settings.max_setpoint, s.core_setpoint + settings.warm_shift)
        if stage is DemandStage.WARM
        else s.core_setpoint
    )
    if stage is DemandStage.STOP or result.outcome is not Outcome.RECOMMEND:
        # No new setpoint/variance recommendation if stopped or evidence is insufficient.
        setpoint = None
        variance = None
    return DemandPlan(s, stage, memory, setpoint, variance, shortage, result, reason)
