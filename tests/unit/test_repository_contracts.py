"""Repository and package boundary tests."""

import json
import tomllib
from pathlib import Path
from typing import cast

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.version import EDE_VERSION
from custom_components.ede.publication import prepare_publication
from scripts.check_core_boundary import main as check_core_boundary

ROOT = Path(__file__).resolve().parents[2]


def test_portable_core_has_no_home_assistant_imports() -> None:
    assert check_core_boundary() == 0


def test_manifest_and_hacs_baselines_are_consistent() -> None:
    manifest = cast(
        dict[str, object],
        json.loads(
            (ROOT / "custom_components" / "ede" / "manifest.json").read_text(encoding="utf-8")
        ),
    )
    hacs = cast(dict[str, object], json.loads((ROOT / "hacs.json").read_text(encoding="utf-8")))
    assert manifest["domain"] == "ede"
    assert manifest["version"] == EDE_VERSION == "0.1.0-alpha.24"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == EDE_VERSION.replace("-alpha.", "a")
    assert manifest["requirements"] == []
    assert manifest["after_dependencies"] == ["network"]
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "service"
    assert hacs["homeassistant"] == "2026.12.0"
    assert hacs["zip_release"] is True
    assert hacs["filename"] == "ede.zip"


def test_native_assets_and_translations_are_packaged() -> None:
    integration = ROOT / "custom_components/ede"
    assert (integration / "brand/icon.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert (integration / "frontend/ede-panel.js").is_file()
    strings = json.loads((integration / "strings.json").read_text(encoding="utf-8"))
    translation = json.loads((integration / "translations/en.json").read_text(encoding="utf-8"))
    assert translation == strings


def test_v1_accepts_optional_registry_and_attribute_bindings() -> None:
    schema = json.loads(
        (ROOT / "custom_components/ede/schemas/config-v1.schema.json").read_text(encoding="utf-8")
    )
    original = json.loads(
        (ROOT / "examples/resolved-inputs.synthetic.json").read_text(encoding="utf-8")
    )
    original["source_mappings"][0].update(
        entity_attribute="value",
        timestamp_attribute="provider_time",
        registry_id="synthetic-source",
    )
    configuration = load_configuration(original)
    mapping = configuration.source_mappings[0]
    assert (mapping.entity_attribute, mapping.timestamp_attribute, mapping.registry_id) == (
        "value",
        "provider_time",
        "synthetic-source",
    )
    Draft202012Validator(schema).validate(configuration.to_dict())


def test_v1_json_schema_accepts_both_examples_and_canonical_exports() -> None:
    schema = json.loads(
        (ROOT / "custom_components/ede/schemas/config-v1.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    for example in sorted((ROOT / "examples").glob("*.json")):
        payload = json.loads(example.read_text(encoding="utf-8"))
        validator.validate(payload)
        configuration = load_configuration(payload)
        validator.validate(configuration.to_dict())
        publications = prepare_publication(configuration, "synthetic-instance")
        assert publications
