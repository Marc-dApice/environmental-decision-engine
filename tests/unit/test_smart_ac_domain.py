"""Synthetic end-to-end EDE source resolution and combined Smart AC policy tests."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.ede.core.assurance import Assurance
from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.domains.smart_ac import (
    SmartACMemory,
    evaluate_smart_ac,
    parse_smart_ac,
)
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.history import SQLiteHistory
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.reliability import Evidence

AT = datetime(2026, 1, 1, 6, tzinfo=UTC)
ZONE = ZoneInfo("Australia/Sydney")

FIELDS: dict[str, tuple[str, str | None, Any]] = {
    "core_setpoint": ("number", "°C", 21),
    "core_variance": ("number", "°C", 1.5),
    "demand_active": ("boolean", None, False),
    "remaining_minutes": ("number", "min", 120),
    "battery_soc": ("number", "%", 60),
    "battery_runtime": ("number", "h", 4),
    "already_cooling": ("boolean", None, True),
    "manual_override": ("boolean", None, False),
    "period": ("text", None, "day"),
    "indoor_temperature": ("number", "°C", 23),
    "outdoor_temperature": ("number", "°C", 30),
    "door_open": ("boolean", None, False),
    "room_temperature": ("number", "°C", 23),
    "room_occupied": ("boolean", None, True),
    "room_override": ("boolean", None, False),
    "room_offset": ("number", "°C", -2),
}


def fixture() -> dict[str, Any]:
    common = {k: f"custom.{k}" for k in FIELDS if not k.startswith("room_")}
    room = {k.removeprefix("room_"): f"custom.{k}" for k in FIELDS if k.startswith("room_")}
    return {
        "schema_version": 1,
        "revision": "synthetic",
        "logical_inputs": [
            {
                "identifier": f"custom.{key}",
                "domain": "custom",
                "display_name": key,
                "data_type": kind,
                "unit": unit,
                "measurement_semantics": key,
                "measurement_scope": "synthetic",
                "freshness_seconds": 120,
                "publication": {"enabled": False},
            }
            for key, (kind, unit, _) in FIELDS.items()
        ],
        "source_mappings": [
            {
                "identifier": f"mapping.{key}",
                "logical_input_id": f"custom.{key}",
                "physical_source_id": f"synthetic.{key}",
                "integration_domain": "synthetic",
                "entity_id": f"sensor.synthetic_{key}",
                "data_type": kind,
                "source_unit": unit,
                "measurement_boundary": "synthetic",
                "priority": 10,
                "freshness_seconds": 120,
                "semantically_verified": True,
                "recovery_observations": 1,
            }
            for key, (kind, unit, _) in FIELDS.items()
        ],
        "domains": [
            {
                "identifier": "smart_ac",
                "enabled": True,
                "settings": {
                    "inputs": common,
                    "zones": [
                        {
                            "id": "room",
                            "group": "living",
                            "day_rank": 1,
                            "night_rank": 2,
                            "inputs": room,
                        }
                    ],
                    "zone_settings": {"open_door_groups": ["living"]},
                },
            }
        ],
    }


def test_domain_config_roundtrip_and_unknown_refs_rejected() -> None:
    raw = fixture()
    c = load_configuration(raw)
    assert load_configuration(c.to_dict()) == c
    raw["domains"][0]["settings"]["inputs"]["battery_runtime"] = "custom.core_setpoint"
    with pytest.raises(ConfigurationError, match="battery_runtime requires"):
        load_configuration(raw)


def test_duplicate_zone_and_unsafe_bounds_rejected() -> None:
    raw = fixture()
    settings = raw["domains"][0]["settings"]
    settings["zones"].append(settings["zones"][0])
    with pytest.raises(ConfigurationError, match="duplicate zone"):
        load_configuration(raw)
    raw = fixture()
    raw["domains"][0]["settings"]["zones"][0]["min_offset"] = -10
    with pytest.raises(ConfigurationError, match="zone offset limits"):
        load_configuration(raw)


def test_enabled_settings_strict_disabled_domain_inert() -> None:
    raw = fixture()
    raw["domains"][0]["settings"]["extra"] = True
    with pytest.raises(ConfigurationError):
        load_configuration(raw)
    raw["domains"][0]["enabled"] = False
    assert not load_configuration(raw).domains[0].enabled


def test_combined_snapshot_priority_and_reset_latch() -> None:
    c = load_configuration(fixture())
    config = parse_smart_ac(fixture()["domains"][0]["settings"], c.logical_inputs)
    store = SQLiteHistory(":memory:")
    monitor = Assurance(c, store, AT)
    memory = SmartACMemory()
    now = AT + timedelta(seconds=1)

    def report(key: str, value: Any, at: datetime) -> None:
        assert monitor.report(
            f"mapping.{key}",
            SourceReport(value, FIELDS[key][1], at, at),
            evidence=Evidence.PROVIDER,
        )
        monitor.advance(at)

    def plan(at: datetime) -> dict[str, Any]:
        return evaluate_smart_ac(config, monitor.result, at, c.revision, ZONE, memory)

    try:
        for key, (_, _, value) in FIELDS.items():
            report(key, value, now)
        p = plan(now)
        (room,) = p["zones"]
        assert (room["target"], room["lower"], room["upper"]) == (19, 17.5, 20.5)
        assert room["arbitration"]["outcome"] == "recommend"
        assert p["action_sent"] is False
        now += timedelta(seconds=1)
        report("period", "night", now)
        p = plan(now)
        assert p["zones"][0]["reset_requested"]
        assert p["zones"][0]["effective_offset"] == 0
        assert plan(now)["zones"][0]["effective_offset"] == 0
        now += timedelta(seconds=1)
        report("room_offset", -1, now)
        p = plan(now)
        assert p["zones"][0]["effective_offset"] == -1
        assert not p["zones"][0]["reset_requested"]
        now += timedelta(seconds=1)
        report("demand_active", True, now)
        report("battery_runtime", 1, now)
        p = plan(now)
        assert p["demand"]["stage"] == "widen_variance"
        assert p["zones"][0]["upper"] == 22
        now += timedelta(seconds=1)
        report("battery_soc", 12, now)
        p = plan(now)
        assert p["demand"]["stage"] == "stop_before_reserve"
        assert p["zones"][0]["arbitration"]["outcome"] == "decline"
        assert p["zones"][0]["arbitration"]["selected_rules"] == ["energy_guard"]
        assert p["evidence"]["custom.battery_soc"]["value"] == 12
        now += timedelta(seconds=121)
        monitor.advance(now)
        p = plan(now)
        assert p["demand"]["arbitration"]["outcome"] == "withhold"
        assert p["zones"][0]["call"] is None
        assert p["zones"][0]["action_sent"] is False
    finally:
        store.close()


def test_missing_offset_on_transition_latches_first_new_report() -> None:
    # Regression: no persisted day offset may be reapplied when a sensor was missing at reset.
    c = load_configuration(fixture())
    config = parse_smart_ac(fixture()["domains"][0]["settings"], c.logical_inputs)
    store = SQLiteHistory(":memory:")
    monitor = Assurance(c, store, AT)
    memory = SmartACMemory(period="day")
    now = AT + timedelta(seconds=1)
    try:
        for key, (_, unit, value) in FIELDS.items():
            if key != "room_offset":
                assert monitor.report(
                    f"mapping.{key}",
                    SourceReport("night" if key == "period" else value, unit, now, now),
                    evidence=Evidence.PROVIDER,
                )
        monitor.advance(now)
        evaluate_smart_ac(config, monitor.result, now, c.revision, ZONE, memory)
        assert memory.reset_offsets["room"] is None
        now += timedelta(seconds=1)
        assert monitor.report(
            "mapping.room_offset", SourceReport(-2, "°C", now, now), evidence=Evidence.PROVIDER
        )
        monitor.advance(now)
        p = evaluate_smart_ac(config, monitor.result, now, c.revision, ZONE, memory)
        assert p["zones"][0]["effective_offset"] == 0  # type: ignore[index]
    finally:
        store.close()
