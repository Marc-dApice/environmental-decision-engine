from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.ede.core.domains.smart_ac_demand import (
    DemandMemory,
    DemandSettings,
    DemandSnapshot,
    DemandStage,
    plan_demand,
)
from custom_components.ede.core.rules import Outcome

AT = datetime(2026, 1, 1, 6, tzinfo=UTC)
BASE = DemandSnapshot(AT, "fixture", "window_1", True, 300, 60, 8, True, False, 21, 1)


def test_enough_runtime_retains_existing_comfort() -> None:
    p = plan_demand(BASE)
    assert p.stage is DemandStage.NORMAL
    assert p.effective_setpoint == 21 and p.effective_variance == 1
    assert p.arbitration.outcome is Outcome.RECOMMEND
    assert p.forecast_shortfall_minutes == 0
    assert p.action_sent is False


def test_forecast_first_widens_then_eases_only_after_reassessment() -> None:
    p = plan_demand(replace(BASE, battery_runtime_hours=3))
    assert p.stage is DemandStage.WIDEN
    assert p.effective_variance == 2 and p.effective_setpoint == 21
    assert p.forecast_shortfall_minutes == 120
    later = replace(BASE, at=AT + timedelta(minutes=14), battery_runtime_hours=3)
    q = plan_demand(later, previous=p.memory)
    assert q.stage is DemandStage.WIDEN
    r = plan_demand(replace(later, at=AT + timedelta(minutes=15)), previous=p.memory)
    assert r.stage is DemandStage.WARM
    assert r.effective_setpoint == 21.5 and r.effective_variance == 2


def test_recovered_forecast_does_not_oscillate_within_window() -> None:
    p = plan_demand(replace(BASE, battery_runtime_hours=3))
    q = plan_demand(replace(BASE, at=AT + timedelta(minutes=5)), previous=p.memory)
    assert q.stage is DemandStage.WIDEN
    assert q.effective_variance == 2
    r = plan_demand(
        replace(BASE, demand_active=False, remaining_minutes=None, window_id=None),
        previous=q.memory,
    )
    assert r.stage is DemandStage.NORMAL and r.memory is None
    assert r.effective_variance == 1


def test_reserve_buffer_has_priority_over_missing_forecast() -> None:
    p = plan_demand(replace(BASE, battery_soc=12, battery_runtime_hours=None))
    assert p.stage is DemandStage.STOP
    assert p.arbitration.outcome is Outcome.DECLINE
    assert p.arbitration.selected == ("stop_before_reserve",)
    assert p.reason == "reserve_buffer_reached"
    assert p.effective_setpoint is None and p.effective_variance is None


def test_predicted_rundown_reserve_and_latching() -> None:
    p = plan_demand(replace(BASE, battery_runtime_hours=20 / 60))
    assert p.stage is DemandStage.STOP
    assert p.reason == "rundown_time_required"
    q = plan_demand(replace(BASE, at=AT + timedelta(minutes=1)), previous=p.memory)
    assert q.stage is DemandStage.STOP and q.reason == "stop_latched"
    assert q.arbitration.outcome is Outcome.DECLINE
    # Once the window actually changes, don't carry a prior stop to the next day.
    r = plan_demand(replace(BASE, window_id="window_2"), previous=q.memory)
    assert r.stage is DemandStage.NORMAL


@pytest.mark.parametrize(
    "changes",
    [
        {"demand_active": None},
        {"manual_override": True},
        {"manual_override": None},
        {"battery_soc": None},
        {"battery_runtime_hours": None},
        {"battery_runtime_hours": -1},
        {"remaining_minutes": None},
        {"remaining_minutes": 0},
        {"window_id": None},
        {"already_cooling": None},
    ],
)
def test_unavailable_inputs_never_enable_increase(changes: dict[str, object]) -> None:
    p = plan_demand(replace(BASE, **changes))  # type: ignore[arg-type]
    assert p.arbitration.outcome is Outcome.WITHHOLD
    assert p.effective_setpoint is None and p.effective_variance is None


def test_no_new_start_during_demand() -> None:
    p = plan_demand(replace(BASE, already_cooling=False))
    assert p.arbitration.outcome is Outcome.DECLINE
    assert p.reason == "demand_window_blocks_start"
    assert p.effective_setpoint is None


def test_manual_override_has_highest_authority_even_if_reserve_low() -> None:
    p = plan_demand(replace(BASE, manual_override=True, battery_soc=11))
    assert p.arbitration.outcome is Outcome.WITHHOLD
    assert p.reason == "manual_override_or_unknown"
    assert p.action_sent is False


def test_rundown_buffer_does_not_stop_when_window_ends_before_reserve() -> None:
    p = plan_demand(replace(BASE, remaining_minutes=3, battery_runtime_hours=10 / 60))
    assert p.stage is DemandStage.NORMAL


def test_invalid_configuration_withheld_and_never_reduces_existing_variance() -> None:
    p = plan_demand(BASE, settings=DemandSettings(shutdown_buffer_percent=0))
    assert p.reason == "invalid_settings"
    assert p.arbitration.outcome is Outcome.WITHHOLD
    q = plan_demand(replace(BASE, core_variance=2.5, battery_runtime_hours=3))
    assert q.effective_variance == 2.5


def test_reboot_and_clock_regression_retain_no_fabricated_stage() -> None:
    stale = DemandMemory("window_1", DemandStage.WARM, AT + timedelta(minutes=1))
    p = plan_demand(replace(BASE, battery_runtime_hours=2), previous=stale)
    assert p.stage is DemandStage.WIDEN
    assert p.to_dict()["action_sent"] is False
