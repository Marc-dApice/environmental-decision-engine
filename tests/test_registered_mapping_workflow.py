"""Registered sources are independent of mapping and can be reused."""

from datetime import UTC, datetime
from typing import cast
from unittest.mock import Mock

import pytest

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.errors import ContractError
from custom_components.ede.mapping import map_registered_input, register_numeric_input
from custom_components.ede.runtime import state_report


def _setup() -> tuple[Mock, dict[str, object]]:
    hass = Mock()
    hass.states.get.side_effect = lambda entity: {
        "sensor.synthetic_home": Mock(
            state="32",
            attributes={"device_class": "temperature", "unit_of_measurement": "°C"},
        ),
        "climate.synthetic_ac": Mock(
            state="cool",
            attributes={
                "hvac_modes": ["heat", "cool", "off"],
                "fan_mode": "auto",
                "fan_modes": ["low", "auto", "high"],
                "current_temperature": 23,
                "temperature_unit": "°C",
            },
        ),
        "weather.synthetic_local": Mock(
            state="sunny", attributes={"temperature": 31, "temperature_unit": "°C"}
        ),
    }.get(entity)
    registry = Mock()
    registry.async_get.return_value = None
    hass.data = {"entity_registry": registry}
    return hass, {
        "schema_version": 1,
        "revision": "test",
        "logical_inputs": [],
        "source_mappings": [],
    }


def _rows(document: dict[str, object], key: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], document[key])


def test_register_two_inputs_then_map_and_reuse_without_direct_binding() -> None:
    hass, legacy = _setup()
    registered = register_numeric_input(hass, legacy, "sensor.synthetic_home", None, "Home")
    registered = register_numeric_input(
        hass, registered, "weather.synthetic_local", "temperature", "Regional"
    )
    stored = load_configuration(registered).to_dict()
    assert len(_rows(stored, "registered_inputs")) == 2
    assert _rows(stored, "source_mappings") == _rows(stored, "logical_inputs") == []
    primary, backup = [cast(str, item["identifier"]) for item in _rows(stored, "registered_inputs")]
    assert primary == "ede_input.home"
    assert backup == "ede_input.regional"
    data = {
        "logical_input": "synthetic_outside",
        "unit": "°C",
        "data_type": "number",
        "measurement_scope": "synthetic outdoor air",
        "priority": 10,
        "freshness": 120,
        "recovery": 3,
        "verified": True,
    }
    mapped = map_registered_input(hass, stored, primary, data, existing_only=False)
    mapped = map_registered_input(
        hass, mapped, backup, {**data, "priority": 20}, existing_only=True
    )
    mapped = map_registered_input(
        hass, mapped, backup, {**data, "logical_input": "synthetic_region"}, existing_only=False
    )
    result = load_configuration(mapped)
    canonical = result.to_dict()
    assert len(_rows(canonical, "registered_inputs")) == 2
    assert [row["registered_input_id"] for row in _rows(canonical, "source_mappings")] == [
        primary,
        backup,
        backup,
    ]
    assert load_configuration(canonical).to_dict() == canonical
    assert result.source_mappings[0].priority == 10
    assert result.source_mappings[1].priority == 20
    assert result.source_mappings[1].entity_attribute == "temperature"
    assert result.source_mappings[1].source_unit == "°C"
    with pytest.raises(ContractError, match="already mapped"):
        map_registered_input(hass, canonical, backup, data, existing_only=True)


def test_duplicate_registration_and_unregistered_mapping_are_rejected() -> None:
    hass, legacy = _setup()
    document = register_numeric_input(hass, legacy, "sensor.synthetic_home", None, "Home")
    with pytest.raises(ContractError, match="already registered"):
        register_numeric_input(hass, document, "sensor.synthetic_home", None, "Another label")
    with pytest.raises(ContractError, match="registered input"):
        map_registered_input(hass, document, "ha.unknown", {}, existing_only=False)


def test_climate_state_and_attribute_publish_as_separate_categorical_inputs() -> None:
    hass, document = _setup()
    entity = "climate.synthetic_ac"
    both = register_numeric_input(hass, document, entity, None, "AC mode")
    both = register_numeric_input(hass, both, entity, "fan_mode", "Fan mode")
    rows = _rows(both, "registered_inputs")
    assert len(rows) == 2 and rows[0]["identifier"] != rows[1]["identifier"]
    common = {
        "measurement_scope": "synthetic AC",
        "priority": 10,
        "freshness": 300,
        "recovery": 3,
        "verified": True,
    }
    for row, label in zip(rows, ("hvac_mode", "fan_mode"), strict=True):
        both = map_registered_input(
            hass,
            both,
            cast(str, row["identifier"]),
            {**common, "logical_input": label},
            existing_only=False,
        )
    validated = load_configuration(both)
    assert validated.source_mappings[0].entity_attribute is None
    assert validated.source_mappings[1].entity_attribute == "fan_mode"
    assert validated.logical_inputs[0].allowed_values == {"cool", "heat", "off"}
    assert validated.logical_inputs[1].allowed_values == {"auto", "high", "low"}
    assert load_configuration(validated.to_dict()).to_dict() == validated.to_dict()
    with pytest.raises(ContractError, match="already registered"):
        register_numeric_input(hass, both, entity, "fan_mode", "Duplicate")
    with pytest.raises(ContractError, match="scalar"):
        register_numeric_input(hass, both, entity, "fan_modes", "List not allowed")


def test_switch_registration_and_unused_legacy_registration_publish_boolean_contract() -> None:
    hass, empty = _setup()
    hass.states.get.side_effect = None
    hass.states.get.return_value = Mock(state="off", attributes={})
    registered = register_numeric_input(hass, empty, "switch.synthetic_zone", None, "Zone state")
    binding = _rows(registered, "registered_inputs")[0]
    assert binding["data_type"] == "boolean"
    reference = cast(str, binding["identifier"])
    data = {
        "logical_input": "zone_state",
        "data_type": "number",
        "measurement_scope": "room",
        "priority": 10,
        "freshness": 300,
        "recovery": 1,
        "verified": True,
    }
    binding["data_type"] = "text"  # Stored by alpha.8 before any output was mapped.
    candidate = map_registered_input(hass, registered, reference, data, existing_only=False)
    assert binding["data_type"] == "text"  # Preview does not change the existing registration.
    assert _rows(candidate, "registered_inputs")[0]["identifier"] == reference
    assert _rows(candidate, "registered_inputs")[0]["data_type"] == "boolean"
    outputs = _rows(load_configuration(candidate).to_dict(), "logical_inputs")
    assert outputs[0]["data_type"] == "boolean"


def test_switch_with_an_existing_text_mapping_is_not_retyped() -> None:
    hass, empty = _setup()
    hass.states.get.side_effect = None
    hass.states.get.return_value = Mock(state="off", attributes={})
    registered = register_numeric_input(hass, empty, "switch.synthetic_zone", None, "Zone state")
    binding = _rows(registered, "registered_inputs")[0]
    binding["entity_id"] = "sensor.synthetic_text"
    binding["data_type"] = "text"
    reference = cast(str, binding["identifier"])
    data = {
        "logical_input": "old_zone_state",
        "data_type": "text",
        "measurement_scope": "room",
        "priority": 10,
        "freshness": 300,
        "recovery": 1,
        "verified": True,
    }
    existing = map_registered_input(hass, registered, reference, data, existing_only=False)
    _rows(existing, "registered_inputs")[0]["entity_id"] = "switch.synthetic_zone"
    candidate = map_registered_input(
        hass,
        existing,
        reference,
        {**data, "logical_input": "additional_zone_state"},
        existing_only=False,
    )
    outputs = _rows(load_configuration(candidate).to_dict(), "logical_inputs")
    assert [row["data_type"] for row in outputs] == ["text", "text"]


def test_climate_temperature_units_and_step_guard() -> None:
    from custom_components.ede.core.normalization import _convert

    hass, document = _setup()
    hass.states.get.side_effect = None
    hass.states.get.return_value = Mock(
        state="cool",
        attributes={
            "temperature_unit": "°C",
            "current_temperature": 20,
            "min_temp": 16,
            "max_temp": 30,
            "target_temp_step": 0.5,
            "pressure": 10,
            "pressure_unit_of_measurement": "Pa",
        },
    )
    entity = "climate.synthetic_ac"
    for field in ("current_temperature", "min_temp", "max_temp", "target_temp_step", "pressure"):
        document = register_numeric_input(hass, document, entity, field, field)
    rows = _rows(document, "registered_inputs")
    assert [row["source_unit"] for row in rows] == ["°C", "°C", "°C", "°C", "Pa"]
    policy = {
        "logical_input": "climate_temperature",
        "unit": "°F",
        "measurement_scope": "synthetic climate reading",
        "priority": 10,
        "freshness": 120,
        "recovery": 3,
        "verified": True,
    }
    result = load_configuration(
        map_registered_input(
            hass,
            document,
            cast(str, rows[0]["identifier"]),
            policy,
            existing_only=False,
        )
    )
    assert result.source_mappings[0].source_unit == "°C"
    assert result.logical_inputs[0].unit == "°F"
    assert _convert(20, "°C", "°F") == pytest.approx(68)
    with pytest.raises(ContractError, match="Temperature steps"):
        map_registered_input(
            hass, document, cast(str, rows[3]["identifier"]), policy, existing_only=False
        )


def test_attribute_unit_override_preserves_raw_readings_and_sibling_units() -> None:
    hass, document = _setup()
    entity = "climate.synthetic_ac"
    state = hass.states.get(entity)
    state.entity_id = entity
    state.attributes.update({"current_temperature": 20, "min_temp": 68, "target_temp_step": 0.5})
    hass.states.get.side_effect = {entity: state}.get
    document = register_numeric_input(hass, document, entity, "current_temperature", "Current")
    document = register_numeric_input(
        hass, document, entity, "min_temp", "Minimum", source_unit_override=" \u00b0F "
    )
    document = register_numeric_input(hass, document, entity, "target_temp_step", "Step")
    document = load_configuration(document).to_dict()
    rows = _rows(document, "registered_inputs")
    assert [row["source_unit"] for row in rows] == ["\u00b0C", "\u00b0F", "\u00b0C"]
    assert document["logical_inputs"] == document["source_mappings"] == []
    for row, value in zip(rows, (20, 68, 0.5), strict=True):
        mapping = Mock(
            entity_attribute=row["entity_attribute"],
            source_unit=row["source_unit"],
            timestamp_attribute=None,
        )
        report, _ = state_report(mapping, state, datetime.now(UTC))
        assert (report.value, report.unit) == (value, row["source_unit"])
    assert state.attributes["temperature_unit"] == "\u00b0C"


def test_registration_rejects_explicit_units_for_non_numeric_or_reported_state() -> None:
    hass, document = _setup()
    with pytest.raises(ContractError, match="Only a numeric"):
        register_numeric_input(
            hass,
            document,
            "climate.synthetic_ac",
            "fan_mode",
            "Fan",
            source_unit_override="\u00b0F",
        )
    with pytest.raises(ContractError, match="uses its reported unit"):
        register_numeric_input(
            hass, document, "sensor.synthetic_home", None, "Home", source_unit_override="\u00b0F"
        )
