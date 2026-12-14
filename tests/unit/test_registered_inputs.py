"""Test input registry references and legacy source migration without Home Assistant."""

import json
from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.registered_inputs import register_legacy_inputs

ROOT = Path(__file__).resolve().parents[2]


def _legacy() -> dict[str, object]:
    return cast(
        dict[str, object],
        json.loads((ROOT / "examples/configuration.synthetic.json").read_text(encoding="utf-8")),
    )


def _rows(value: dict[str, object], key: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], value[key])


def test_registered_primary_and_backup_preserve_runtime_contract() -> None:
    old = _legacy()
    mappings = _rows(old, "source_mappings")
    mappings.append(
        dict(
            mappings[0],
            identifier="source.synthetic.solar_backup",
            physical_source_id="synthetic.solar_backup",
            entity_id="sensor.synthetic_backup",
            integration_domain="sensor",
            upstream_dependency_id="synthetic.independent_meter",
            priority=20,
        )
    )
    untouched = deepcopy(old)
    registered = register_legacy_inputs(old)
    assert old == untouched
    before = load_configuration(old)
    after = load_configuration(registered)
    assert after == before
    assert register_legacy_inputs(registered) == registered
    assert len(_rows(registered, "registered_inputs")) >= 2
    assert all(
        "entity_id" not in mapping and "registered_input_id" in mapping
        for mapping in _rows(registered, "source_mappings")
    )


def test_same_upstream_binding_can_be_reused_without_sharing_priority() -> None:
    old = _legacy()
    mappings = _rows(old, "source_mappings")
    duplicate = dict(mappings[0], priority=91)
    mappings.append(duplicate)
    registered = register_legacy_inputs(old)
    new = _rows(registered, "source_mappings")
    assert new[0]["registered_input_id"] == new[-1]["registered_input_id"]
    assert new[0]["priority"] != new[-1]["priority"]


@pytest.mark.parametrize("field", ["entity_id", "entity_attribute", "registry_id"])
def test_explicit_mapping_cannot_bypass_registry(field: str) -> None:
    registered = register_legacy_inputs(_legacy())
    _rows(registered, "source_mappings")[0][field] = "bogus"
    with pytest.raises(ConfigurationError, match="bypasses the input registry"):
        load_configuration(registered)


def test_missing_reference_is_rejected() -> None:
    registered = register_legacy_inputs(_legacy())
    _rows(registered, "source_mappings")[0]["registered_input_id"] = "ha.nonexistent"
    with pytest.raises(ConfigurationError, match="unknown registered input"):
        load_configuration(registered)


def test_duplicate_registry_id_is_rejected() -> None:
    registered = register_legacy_inputs(_legacy())
    inputs = _rows(registered, "registered_inputs")
    inputs.append(dict(inputs[0]))
    with pytest.raises(ConfigurationError, match="duplicate registered input"):
        load_configuration(registered)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [("entity_id", None, "nonempty string"), ("extra", 1, "unknown registered input field")],
)
def test_binding_is_validated(field: str, value: object, error: str) -> None:
    registered = register_legacy_inputs(_legacy())
    _rows(registered, "registered_inputs")[0][field] = value
    with pytest.raises(ConfigurationError, match=error):
        load_configuration(registered)


def test_json_schema_distinguishes_legacy_and_registered_documents() -> None:
    path = ROOT / "custom_components/ede/schemas/config-v1.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    old = _legacy()
    registered = register_legacy_inputs(old)
    assert validator.is_valid(old)
    assert validator.is_valid(registered)
    mapping = _rows(registered, "source_mappings")[0]
    mapping["entity_id"] = "sensor.synthetic_bypass"
    assert not validator.is_valid(registered)
