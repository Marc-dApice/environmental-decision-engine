"""Versioned configuration validation and round-trip tests."""

import json
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.errors import ConfigurationError

ROOT = Path(__file__).resolve().parents[2]


def _synthetic() -> dict[str, object]:
    value = json.loads(
        (ROOT / "examples" / "configuration.synthetic.json").read_text(encoding="utf-8")
    )
    return cast(dict[str, object], value)


def _sources(value: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], value["source_mappings"])


def _inputs(value: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], value["logical_inputs"])


def test_configuration_installs_with_nothing_configured() -> None:
    configuration = load_configuration(
        {
            "schema_version": 1,
            "revision": "empty-1",
            "domains": [],
            "logical_inputs": [],
            "source_mappings": [],
            "rules": [],
        }
    )
    assert configuration.domains == ()
    assert configuration.logical_inputs == ()
    assert configuration.source_mappings == ()


def test_synthetic_configuration_round_trips() -> None:
    original = _synthetic()
    configuration = load_configuration(original)
    assert configuration.revision == "synthetic-demo-1"
    assert configuration.logical_inputs[0].identifier == "energy.solar.power"
    assert configuration.source_mappings[0].semantically_verified
    assert load_configuration(configuration.to_dict()) == configuration


@pytest.mark.parametrize(
    ("mutate", "path"),
    [
        (lambda value: value.update({"unexpected": True}), r"\$"),
        (lambda value: value.update({"schema_version": 2}), "schema_version"),
        (lambda value: value.update({"rules": [{"unsafe": "expression"}]}), "rules"),
    ],
)
def test_root_contract_rejects_unknown_version_and_rules(
    mutate: Callable[[dict[str, object]], None], path: str
) -> None:
    value = _synthetic()
    mutate(value)
    with pytest.raises(ConfigurationError, match=path):
        load_configuration(value)


def test_input_must_reference_configured_domain() -> None:
    value = _synthetic()
    cast(list[object], value["domains"]).clear()
    with pytest.raises(ConfigurationError, match="unconfigured domain"):
        load_configuration(value)


def test_source_must_reference_known_input() -> None:
    value = _synthetic()
    _sources(value)[0]["logical_input_id"] = "energy.grid.power"
    with pytest.raises(ConfigurationError, match="unknown input"):
        load_configuration(value)


def test_source_type_must_match_logical_contract() -> None:
    value = _synthetic()
    _sources(value)[0]["data_type"] = "text"
    with pytest.raises(ConfigurationError, match="does not match"):
        load_configuration(value)


def test_enabled_mapping_requires_semantic_verification() -> None:
    value = _synthetic()
    _sources(value)[0]["semantically_verified"] = False
    with pytest.raises(ConfigurationError, match="semantic verification"):
        load_configuration(value)


@pytest.mark.parametrize(
    ("integration_domain", "entity_id"),
    [
        ("ede", "sensor.external_value"),
        ("template", "sensor.ede_energy_available_surplus_power"),
    ],
)
def test_circular_ede_output_mapping_is_rejected(integration_domain: str, entity_id: str) -> None:
    value = _synthetic()
    _sources(value)[0]["integration_domain"] = integration_domain
    _sources(value)[0]["entity_id"] = entity_id
    with pytest.raises(ConfigurationError, match="cannot be mapped back"):
        load_configuration(value)


def test_duplicate_identifiers_are_rejected() -> None:
    value = _synthetic()
    _inputs(value).append(deepcopy(_inputs(value)[0]))
    with pytest.raises(ConfigurationError, match="duplicate identifier"):
        load_configuration(value)


def test_configuration_containers_are_frozen() -> None:
    configuration = load_configuration(_synthetic())
    settings = configuration.domains[0].settings
    assert isinstance(settings.values, tuple)
    with pytest.raises(AttributeError):
        cast(object, settings.values).append(("unsafe", True))  # type: ignore[attr-defined]


def test_non_json_domain_setting_is_rejected() -> None:
    value = _synthetic()
    domains = cast(list[dict[str, object]], value["domains"])
    domains[0]["settings"] = {"invalid": object()}
    with pytest.raises(ConfigurationError, match="JSON-compatible"):
        load_configuration(value)


def test_unknown_nested_field_is_rejected() -> None:
    value = _synthetic()
    _sources(value)[0]["command_service"] = "switch.turn_on"
    with pytest.raises(ConfigurationError, match="unknown field"):
        load_configuration(value)


@pytest.mark.parametrize(
    ("field", "replacement", "message"),
    [
        ("revision", None, "must be a string"),
        ("domains", {}, "must be an array"),
        ("schema_version", True, "must be an integer"),
    ],
)
def test_root_field_types_are_strict(field: str, replacement: object, message: str) -> None:
    value = _synthetic()
    value[field] = replacement
    with pytest.raises(ConfigurationError, match=message):
        load_configuration(value)


def test_missing_required_root_field_is_rejected() -> None:
    value = _synthetic()
    del value["revision"]
    with pytest.raises(ConfigurationError, match="missing required field"):
        load_configuration(value)
