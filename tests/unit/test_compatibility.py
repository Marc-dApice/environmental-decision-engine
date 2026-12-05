"""Compatibility transforms for the alpha.1 to alpha.2 upgrade."""

from copy import deepcopy
from typing import cast

import pytest

from custom_components.ede.compatibility import enrich_temperature_metadata


def alpha1_document() -> dict[str, object]:
    return {
        "schema_version": 1,
        "revision": "alpha1",
        "logical_inputs": [
            {
                "identifier": "custom.outdoor_temperature",
                "display_name": "Outdoor temperature",
                "domain": "custom",
                "data_type": "number",
                "unit": "°C",
                "measurement_semantics": "custom.outdoor_temperature",
                "measurement_scope": "synthetic garden",
            }
        ],
        "source_mappings": [
            {
                "identifier": "custom.outdoor_temperature.sensor.entity_primary",
                "logical_input_id": "custom.outdoor_temperature",
                "physical_source_id": "sensor.entity_primary",
                "integration_domain": "sensor",
                "entity_id": "sensor.synthetic_primary",
                "data_type": "number",
                "source_unit": "°C",
                "measurement_boundary": "synthetic garden",
                "semantically_verified": True,
            }
        ],
    }


def test_alpha1_temperature_metadata_is_enriched_without_changing_v1_keys() -> None:
    document = alpha1_document()
    mapping = document["source_mappings"][0]  # type: ignore[index]
    assert enrich_temperature_metadata(document) == {"custom.outdoor_temperature"}
    logical = document["logical_inputs"][0]  # type: ignore[index]
    assert logical["measurement_kind"] == "instantaneous"
    assert logical["publication"] == {
        "device_class": "temperature",
        "state_class": "measurement",
    }
    assert mapping["measurement_boundary"] == "synthetic garden"
    assert mapping["identifier"] == "custom.outdoor_temperature.sensor.entity_primary"
    assert enrich_temperature_metadata(document) == set()


@pytest.mark.parametrize(
    ("logical_change", "source_unit"),
    [
        ({"identifier": "custom.quick_probe", "measurement_semantics": "custom.quick_probe"}, "°C"),
        ({"unit": "W"}, "W"),
        ({"measurement_kind": "accumulated"}, "°C"),
        ({"publication": {"device_class": "power"}}, "°C"),
        ({}, "W"),
    ],
)
def test_unknown_or_incompatible_inputs_are_not_inferred(
    logical_change: dict[str, object], source_unit: str
) -> None:
    document = alpha1_document()
    document["logical_inputs"][0].update(logical_change)  # type: ignore[index]
    document["source_mappings"][0]["source_unit"] = source_unit  # type: ignore[index]
    before = deepcopy(document)
    assert enrich_temperature_metadata(document) == set()
    assert document == before


def test_all_enabled_sources_must_have_temperature_units() -> None:
    document = alpha1_document()
    mappings = cast(list[dict[str, object]], document["source_mappings"])
    secondary = deepcopy(mappings[0])
    secondary.update(identifier="secondary", entity_id="sensor.synthetic_backup", source_unit="W")
    mappings.append(secondary)
    assert enrich_temperature_metadata(document) == set()
