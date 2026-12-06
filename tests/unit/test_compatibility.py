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


def legacy_sandbox_document() -> dict[str, object]:
    """Return the exact released alpha.1 contract that exposed the migration gap."""
    document = alpha1_document()
    logical = document["logical_inputs"][0]  # type: ignore[index]
    logical.update(
        identifier="custom.external_temprature",
        display_name="Sandbox External Temperature",
        measurement_semantics="custom.external_temprature",
        measurement_scope="sandbox outdoor temperature",
    )
    mapping = document["source_mappings"][0]  # type: ignore[index]
    mapping.update(
        identifier="custom.external_temprature.sensor.entity_sandbox_temperature_primary",
        logical_input_id="custom.external_temprature",
        physical_source_id="sensor.entity_sandbox_temperature_primary",
        entity_id="sensor.sandbox_temperature_primary",
        measurement_boundary="sandbox outdoor temperature",
    )
    return document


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


def test_legacy_misspelled_temperature_identity_is_enriched_without_renaming() -> None:
    document = legacy_sandbox_document()
    before_identifier = document["logical_inputs"][0]["identifier"]  # type: ignore[index]
    before_mapping = deepcopy(document["source_mappings"][0])  # type: ignore[index]

    assert enrich_temperature_metadata(document) == {"custom.external_temprature"}

    logical = document["logical_inputs"][0]  # type: ignore[index]
    assert logical["identifier"] == before_identifier
    assert logical["measurement_semantics"] == "custom.external_temprature"
    assert logical["measurement_kind"] == "instantaneous"
    assert logical["publication"] == {
        "device_class": "temperature",
        "state_class": "measurement",
    }
    assert document["source_mappings"][0] == before_mapping  # type: ignore[index]
    assert enrich_temperature_metadata(document) == set()


@pytest.mark.parametrize(
    "logical_change",
    [
        {"display_name": "External probe", "measurement_scope": "sandbox garden"},
        {"display_name": "Temperature rate", "measurement_scope": "temperature rate"},
        {"display_name": "Temperature total", "measurement_scope": "temperature total"},
        {"measurement_kind": "accumulated"},
        {"publication": {"device_class": "power", "state_class": "measurement"}},
    ],
)
def test_legacy_identifier_still_requires_unambiguous_temperature_evidence(
    logical_change: dict[str, object],
) -> None:
    document = legacy_sandbox_document()
    document["logical_inputs"][0].update(logical_change)  # type: ignore[index]
    before = deepcopy(document)
    assert enrich_temperature_metadata(document) == set()
    assert document == before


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
