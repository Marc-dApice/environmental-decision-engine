"""Quick numeric picker accepts weather temperature, never the forecast state."""

from unittest.mock import Mock

import pytest

from custom_components.ede.core.errors import ContractError
from custom_components.ede.mapping import add_source_mapping, numeric_source_options


def test_weather_temperature_is_bound_and_published_as_temperature() -> None:
    hass = Mock()
    hass.states.get.return_value = Mock(
        state="sunny", attributes={"temperature": 32.0, "temperature_unit": "°C"}
    )
    registry = Mock()
    registry.async_get.return_value = None
    hass.data = {"entity_registry": registry}
    source = numeric_source_options(hass, "weather.synthetic_local", "temperature")
    assert source == {"entity_attribute": "temperature", "source_unit": "°C"}
    document = add_source_mapping(
        hass,
        {"logical_inputs": [], "source_mappings": []},
        {
            "logical_input": "synthetic_outdoor",
            "entity": "weather.synthetic_local",
            "unit": "°C",
            "data_type": "number",
            "measurement_scope": "synthetic outdoor air",
            "priority": 10,
            "freshness": 60,
            "recovery": 3,
            "verified": True,
            **source,
        },
    )
    assert document["source_mappings"] == [
        {
            "identifier": (
                "custom.synthetic_outdoor.weather.entity_synthetic_local_attribute_temperature"
            ),
            "logical_input_id": "custom.synthetic_outdoor",
            "physical_source_id": "weather.entity_synthetic_local_attribute_temperature",
            "integration_domain": "weather",
            "entity_id": "weather.synthetic_local",
            "registry_id": None,
            "entity_attribute": "temperature",
            "timestamp_attribute": None,
            "data_type": "number",
            "source_unit": "°C",
            "measurement_boundary": "synthetic outdoor air",
            "priority": 10,
            "freshness_seconds": 60,
            "expected_update_interval_seconds": None,
            "recovery_observations": 3,
            "semantically_verified": True,
        }
    ]
    assert "temperature" in str(document["logical_inputs"])


@pytest.mark.parametrize(
    ("state", "attribute", "value", "unit"),
    [
        ("sunny", None, 20, "°C"),
        ("sunny", "humidity", 20, "°C"),
        ("sunny", "temperature", True, "°C"),
        ("sunny", "temperature", float("inf"), "°C"),
        ("sunny", "temperature", 20, None),
        ("unavailable", "temperature", 20, "°C"),
    ],
)
def test_weather_state_or_invalid_temperature_is_rejected(
    state: str, attribute: str | None, value: object, unit: object
) -> None:
    hass = Mock()
    hass.states.get.return_value = Mock(
        state=state, attributes={"temperature": value, "temperature_unit": unit}
    )
    with pytest.raises(ContractError, match="available weather temperature"):
        numeric_source_options(hass, "weather.synthetic_local", attribute)


def test_existing_sensor_state_remains_supported() -> None:
    hass = Mock()
    hass.states.get.return_value = Mock(state="unavailable")
    assert numeric_source_options(hass, "sensor.synthetic_outdoor", None) == {}
