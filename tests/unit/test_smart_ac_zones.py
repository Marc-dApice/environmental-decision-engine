"""Synthetic portable acceptance tests for zone comfort policy."""

from dataclasses import replace

import pytest

from custom_components.ede.core.domains.smart_ac_zones import (
    ZoneConfig,
    ZoneObservation,
    ZonePolicyConfig,
    evaluate_zone,
)

ZONE = ZoneConfig("example", "day_group", 0, 2)
OBS = ZoneObservation(21, True, False, -2)
POLICY = ZonePolicyConfig(1.5)


def test_offset_and_variance_are_independent() -> None:
    result = evaluate_zone(ZONE, OBS, POLICY, house_target=21, mode="cool", period="day")
    assert (result.target, result.lower, result.upper) == (19, 17.5, 20.5)
    assert result.call is True
    assert result.requested_offset == result.effective_offset == -2


def test_day_to_night_resets_requested_offset_and_priority() -> None:
    result = evaluate_zone(
        ZONE, OBS, POLICY, house_target=21, mode="cool", period="night", previous_period="day"
    )
    assert result.reset_requested
    assert result.requested_offset == -2
    assert result.effective_offset == 0
    assert result.rank == 2


@pytest.mark.parametrize(
    ("temperature", "previous", "call"),
    [
        (22.5, False, False),
        (22.6, False, True),
        (19.5, True, False),
        (21, True, False),
        (21.2, True, True),
        (21, False, False),
        (21.2, None, None),
    ],
)
def test_cooling_hysteresis(temperature: float, previous: bool | None, call: bool | None) -> None:
    obs = ZoneObservation(temperature, True, False, 0, previous)
    result = evaluate_zone(ZONE, obs, POLICY, house_target=21, mode="cool", period="day")
    assert result.call is call


@pytest.mark.parametrize(
    ("temperature", "previous", "call"),
    [
        (22.5, True, False),
        (19.5, False, False),
        (19.4, False, True),
        (21, True, False),
        (20.8, True, True),
        (21, False, False),
    ],
)
def test_heating_hysteresis(temperature: float, previous: bool, call: bool) -> None:
    obs = ZoneObservation(temperature, True, False, 0, previous)
    assert evaluate_zone(ZONE, obs, POLICY, house_target=21, mode="heat", period="day").call is call


def test_priority_and_unknown_occupancy() -> None:
    policy = replace(POLICY, open_door_groups=("day_group",))
    for door in (True, None):
        result = evaluate_zone(
            ZONE,
            replace(OBS, occupied=False),
            policy,
            house_target=21,
            mode="cool",
            period="day",
            door_open=door,
        )
        assert result.rank == 200
        assert result.call is True
    result = evaluate_zone(
        ZONE,
        replace(OBS, occupied=None),
        policy,
        house_target=21,
        mode="cool",
        period="day",
        door_open=False,
    )
    assert result.rank == 100 and result.call is None
    assert result.reason == "unknown_occupancy"


@pytest.mark.parametrize(
    ("temperature", "override", "reason"),
    [
        (None, False, "unknown_temperature"),
        (float("nan"), False, "unknown_temperature"),
        (25, True, "manual_override"),
        (25, None, "unknown_override"),
    ],
)
def test_failed_observation_cannot_authorise_call(
    temperature: float | None,
    override: bool | None,
    reason: str,
) -> None:
    result = evaluate_zone(
        ZONE,
        replace(OBS, temperature=temperature, override=override),
        POLICY,
        house_target=21,
        mode="cool",
        period="day",
    )
    assert result.call is None and result.reason == reason


def test_extreme_policy_narrows_selectable_offset_not_hysteresis() -> None:
    result = evaluate_zone(
        ZONE,
        OBS,
        replace(POLICY, extreme_delta=10, extreme_mode="narrow", extreme_limit=1),
        house_target=21,
        mode="cool",
        period="day",
        indoor_temperature=25,
        outdoor_temperature=38,
    )
    assert (result.selectable_min, result.selectable_max) == (-1, 1)
    assert (result.effective_offset, result.target, result.lower, result.upper) == (
        -1,
        20,
        18.5,
        21.5,
    )
    assert result.requested_offset == -2


def test_extreme_bias_direction_and_inactive_condition() -> None:
    policy = replace(POLICY, extreme_delta=10, extreme_mode="bias", extreme_bias=1)
    cool = evaluate_zone(
        ZONE,
        OBS,
        policy,
        house_target=21,
        mode="cool",
        period="day",
        indoor_temperature=25,
        outdoor_temperature=38,
    )
    heat = evaluate_zone(
        ZONE,
        replace(OBS, requested_offset=2),
        policy,
        house_target=21,
        mode="heat",
        period="day",
        indoor_temperature=21,
        outdoor_temperature=5,
    )
    assert cool.effective_offset == -1 and heat.effective_offset == 1
    inactive = evaluate_zone(
        ZONE,
        OBS,
        policy,
        house_target=21,
        mode="cool",
        period="day",
        indoor_temperature=25,
        outdoor_temperature=5,
    )
    assert inactive.effective_offset == -2
    assert (
        evaluate_zone(ZONE, OBS, policy, house_target=21, mode="cool", period="day").reason
        == "unknown_extreme_delta"
    )


def test_invalid_configuration_and_request_bounds() -> None:
    assert (
        evaluate_zone(
            ZONE, OBS, replace(POLICY, variance=-1), house_target=21, mode="heat", period="day"
        ).reason
        == "invalid_configuration"
    )
    assert (
        evaluate_zone(
            ZONE,
            replace(OBS, requested_offset=9),
            POLICY,
            house_target=21,
            mode="heat",
            period="day",
        ).effective_offset
        == 2
    )
