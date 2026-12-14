"""Registered sources are independent of mapping and can be reused."""

from typing import cast
from unittest.mock import Mock

import pytest

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.errors import ContractError
from custom_components.ede.mapping import map_registered_input, register_numeric_input


def _setup() -> tuple[Mock, dict[str, object]]:
    hass = Mock()
    hass.states.get.side_effect = lambda entity: {
        "sensor.synthetic_home": Mock(
            state="32",
            attributes={"device_class": "temperature", "unit_of_measurement": "°C"},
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
