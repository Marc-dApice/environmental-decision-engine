"""Owner eligibility is explicitly not physical occupancy; no service calls."""

from dataclasses import replace
from datetime import timedelta
from typing import Any, cast

import pytest

from custom_components.ede.core.assurance import Assurance
from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.domains.smart_ac import (
    SmartACMemory,
    evaluate_smart_ac,
    parse_smart_ac,
)
from custom_components.ede.core.domains.smart_ac_zones import (
    ZoneConfig,
    ZoneObservation,
    ZonePolicyConfig,
    evaluate_zone,
)
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.history import SQLiteHistory
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.reliability import Evidence
from tests.unit.test_smart_ac_domain import AT, FIELDS, ZONE, fixture


def test_legacy_default_remains_occupancy_required() -> None:
    conf = ZoneConfig("study", "day", 0, 1)
    obs = ZoneObservation(26, None, False)
    row = evaluate_zone(conf, obs, ZonePolicyConfig(2), house_target=22, mode="cool", period="day")
    assert row.call is None and row.reason == "unknown_occupancy" and row.occupancy is None
    assert row.eligible_by_owner_policy is None and row.eligibility_source == "measured_occupancy"


def test_priority_only_owner_policy_keeps_real_occupancy_unknown() -> None:
    conf = ZoneConfig("study", "day", 0, 1, eligible_periods=("day", "night"))
    obs = ZoneObservation(26, None, False)
    policy = ZonePolicyConfig(2, eligibility_mode="owner_schedule")
    day = evaluate_zone(conf, obs, policy, house_target=22, mode="cool", period="day")
    night = evaluate_zone(conf, obs, policy, house_target=22, mode="cool", period="night")
    assert day.call is night.call is True and day.rank == 0 and night.rank == 1
    assert day.occupancy is None and day.eligible_by_owner_policy is True
    assert day.eligibility_source == "owner_schedule"
    unoccupied = evaluate_zone(
        conf, replace(obs, occupied=False), policy, house_target=22, mode="cool", period="day"
    )
    assert unoccupied.occupancy is False and unoccupied.rank == 100 and unoccupied.call is True


def test_strict_schedule_blocks_new_call_but_unknown_or_manual_withholds() -> None:
    conf = ZoneConfig("study", "day", 0, 1, eligible_periods=("day",))
    obs = ZoneObservation(26, None, False)
    policy = ZonePolicyConfig(2, eligibility_mode="owner_schedule")
    night = evaluate_zone(conf, obs, policy, house_target=22, mode="cool", period="night")
    assert night.call is False and night.reason == "owner_schedule_ineligible"
    assert night.occupancy is None and night.eligible_by_owner_policy is False
    for modified, reason in (
        (replace(obs, override=True), "manual_override"),
        (replace(obs, override=None), "unknown_override"),
        (replace(obs, temperature=None), "unknown_temperature"),
    ):
        result = evaluate_zone(conf, modified, policy, house_target=22, mode="cool", period="night")
        assert result.call is None and result.reason == reason


def owner_fixture(periods: list[str]) -> dict[str, Any]:
    d = fixture()
    settings = d["domains"][0]["settings"]
    settings["zone_settings"]["eligibility_mode"] = "owner_schedule"
    settings["zones"][0]["eligible_periods"] = periods
    return d


@pytest.mark.parametrize("bad", [None, "day", ["day", "day"], ["future"], [{}]])
def test_owner_policy_requires_explicit_valid_periods(bad: Any) -> None:
    d = owner_fixture(["day"])
    d["domains"][0]["settings"]["zones"][0]["eligible_periods"] = bad
    with pytest.raises(ConfigurationError, match="explicit unique eligible periods"):
        load_configuration(d)


def test_legacy_cannot_accidentally_enable_policy() -> None:
    d = owner_fixture(["day"])
    d["domains"][0]["settings"]["zone_settings"].pop("eligibility_mode")
    with pytest.raises(ConfigurationError, match="explicit owner schedule mode"):
        load_configuration(d)


@pytest.mark.parametrize(
    "periods,period,expected",
    [(["day", "night"], "day", True), (["day", "night"], "night", True), (["day"], "night", False)],
)
def test_integrated_owner_policies_without_measured_occupancy(
    periods: list[str], period: str, expected: bool
) -> None:
    d = owner_fixture(periods)
    c = load_configuration(d)
    assert load_configuration(c.to_dict()) == c
    config = parse_smart_ac(d["domains"][0]["settings"], c.logical_inputs)
    store = SQLiteHistory(":memory:")
    at = AT + timedelta(seconds=1)
    try:
        a = Assurance(c, store, AT)
        for key, (_, unit, v) in FIELDS.items():
            if key == "room_occupied":
                continue
            if key == "period":
                v = period
            a.report(f"mapping.{key}", SourceReport(v, unit, at), evidence=Evidence.PROVIDER)
        a.advance(at)
        p = evaluate_smart_ac(config, a.result, at, c.revision, ZONE, SmartACMemory())
        (room,) = cast(list[dict[str, Any]], p["zones"])
        assert (
            room["occupancy"] is None
            and room["eligible_by_owner_policy"] is expected
            and room["call"] is expected
        )
        assert p["action_sent"] is False
        at += timedelta(seconds=1)
        a.report(
            "mapping.manual_override", SourceReport(True, None, at), evidence=Evidence.PROVIDER
        )
        a.advance(at)
        p = evaluate_smart_ac(config, a.result, at, c.revision, ZONE, SmartACMemory())
        assert cast(list[dict[str, Any]], p["zones"])[0]["arbitration"]["outcome"] == "withhold"
        at += timedelta(seconds=121)
        a.advance(at)
        p = evaluate_smart_ac(config, a.result, at, c.revision, ZONE, SmartACMemory())
        stale_room = cast(list[dict[str, Any]], p["zones"])[0]
        assert stale_room["call"] is None
        assert stale_room["occupancy"] is None and stale_room["eligible_by_owner_policy"] is None
        assert stale_room["eligibility_source"] == "owner_schedule"
    finally:
        store.close()


def test_additional_override_or_shared_override_is_fail_closed() -> None:
    d = owner_fixture(["day", "night"])
    row = d["domains"][0]["settings"]["zones"][0]
    logical = next(x for x in d["logical_inputs"] if x["identifier"] == "custom.room_override")
    mapping = next(x for x in d["source_mappings"] if x["identifier"] == "mapping.room_override")
    d["logical_inputs"].append(
        dict(logical, identifier="custom.individual_override", display_name="Independent override")
    )
    d["source_mappings"].append(
        dict(
            mapping,
            identifier="mapping.individual_override",
            logical_input_id="custom.individual_override",
            entity_id="sensor.synthetic_independent_override",
            physical_source_id="synthetic.independent_override",
        )
    )
    row["additional_overrides"] = ["custom.individual_override"]
    c = load_configuration(d)
    config = parse_smart_ac(d["domains"][0]["settings"], c.logical_inputs)
    for shared, individual, reason in [
        (False, None, "unknown_override"),
        (False, True, "manual_override"),
        (True, False, "manual_override"),
        (False, False, "comfort_call"),
    ]:
        store = SQLiteHistory(":memory:")
        at = AT + timedelta(seconds=1)
        try:
            a = Assurance(c, store, AT)
            for key, (_, unit, v) in FIELDS.items():
                if key == "room_occupied":
                    continue
                if key == "room_override":
                    v = shared
                a.report(f"mapping.{key}", SourceReport(v, unit, at), evidence=Evidence.PROVIDER)
            if individual is not None:
                a.report(
                    "mapping.individual_override",
                    SourceReport(individual, None, at),
                    evidence=Evidence.PROVIDER,
                )
            a.advance(at)
            p = evaluate_smart_ac(config, a.result, at, c.revision, ZONE, SmartACMemory())
            zone = cast(list[dict[str, Any]], p["zones"])[0]
            assert zone["reason"] == reason and (
                zone["call"] is True if reason == "comfort_call" else zone["call"] is None
            )
            assert zone["override_sources"] == {
                "custom.room_override": shared,
                "custom.individual_override": individual,
            }
            assert p["action_sent"] is False
        finally:
            store.close()
    for bad in (["custom.room_override"], ["custom.room_temperature"], ["custom.nonexistent"]):
        row["additional_overrides"] = bad
        with pytest.raises(ConfigurationError, match="additional overrides"):
            load_configuration(d)
