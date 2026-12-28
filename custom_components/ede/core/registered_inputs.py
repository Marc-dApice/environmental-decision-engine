"""Compatibility adapter for explicitly registered Home Assistant inputs."""

import re
from collections.abc import Mapping
from hashlib import sha256
from json import dumps
from typing import cast
from unicodedata import normalize

from .contracts import DataType
from .errors import ConfigurationError
from .identifiers import validate_domain, validate_entity_id

# Only the upstream binding moves. Selection policy and measurement checks stay on each mapping.
BINDING_FIELDS = (
    "integration_domain",
    "entity_id",
    "registry_id",
    "entity_attribute",
    "timestamp_attribute",
)
_REQUIRED_FIELDS = BINDING_FIELDS[:2]
INPUT_ID_PREFIX = "ede_input."


def _entries(value: object, path: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise ConfigurationError(path, "must be an array")
    entries: list[dict[str, object]] = []
    for index, entry in enumerate(value):
        if not isinstance(entry, dict) or any(not isinstance(key, str) for key in entry):
            raise ConfigurationError(f"{path}[{index}]", "must be an object with string keys")
        entries.append(dict(entry))
    return entries


def _binding_id(binding: dict[str, object]) -> str:
    # Hash the canonical binding rather than the mapping ID so it can be reused.
    key = dumps([binding.get(field) for field in BINDING_FIELDS], separators=(",", ":"))
    return f"ha.input_{sha256(key.encode()).hexdigest()}"


def allocate_input_id(label: str, binding: dict[str, object], existing: set[str]) -> str:
    """Allocate a readable internal ID once; existing IDs are never renamed."""
    label_text = normalize("NFKD", label.casefold().strip().removeprefix(INPUT_ID_PREFIX))
    ascii_label = label_text.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_label).strip("_")[:64].rstrip("_")
    digest = _binding_id(binding).removeprefix("ha.input_")
    stem = slug or f"reading_{digest[:12]}"
    candidates = (
        f"{INPUT_ID_PREFIX}{stem}",
        f"{INPUT_ID_PREFIX}{stem}_{digest[:12]}",
        f"{INPUT_ID_PREFIX}{stem}_{digest}",
    )
    for candidate in candidates:
        if candidate not in existing:
            return candidate
    raise ConfigurationError(
        "$.registered_inputs", "input ID is already taken; choose another name"
    )


def expand_registered_inputs(document: Mapping[str, object]) -> dict[str, object]:
    """Resolve explicit references into the existing runtime format without mutating input."""
    result = dict(document)
    if "registered_inputs" not in result:
        return result

    registry: dict[str, dict[str, object]] = {}
    types: dict[str, str] = {}
    for index, entry in enumerate(_entries(result.pop("registered_inputs"), "$.registered_inputs")):
        path = f"$.registered_inputs[{index}]"
        identifier = entry.pop("identifier", None)
        if not isinstance(identifier, str) or not identifier.strip():
            raise ConfigurationError(path, "requires a registered input identifier")
        if identifier in registry:
            raise ConfigurationError(path, "duplicate registered input identifier")
        for field in ("display_name", "source_unit"):
            if field in entry:
                value = entry.pop(field)
                if not isinstance(value, str) or not value.strip():
                    raise ConfigurationError(f"{path}.{field}", "must be a nonempty string")
        kind = entry.pop("data_type", None)
        allowed = entry.pop("allowed_values", None)
        if kind is not None:
            if not isinstance(kind, str) or kind not in {item.value for item in DataType}:
                raise ConfigurationError(f"{path}.data_type", "invalid reading type")
            types[identifier] = kind
        if (allowed is not None or kind == DataType.CATEGORICAL.value) and (
            kind != DataType.CATEGORICAL.value
            or not isinstance(allowed, list)
            or not allowed
            or any(not isinstance(item, str) or not item.strip() for item in allowed)
            or len(set(allowed)) != len(allowed)
        ):
            raise ConfigurationError(f"{path}.allowed_values", "invalid category options")
        for field in (*_REQUIRED_FIELDS, *entry):
            if field not in BINDING_FIELDS:
                raise ConfigurationError(f"{path}.{field}", "unknown registered input field")
            value = entry.get(field)
            if value is None and field not in _REQUIRED_FIELDS:
                continue
            if not isinstance(value, str) or not value.strip():
                raise ConfigurationError(f"{path}.{field}", "must be a nonempty string")
        validate_domain(cast(str, entry["integration_domain"]), field="integration domain")
        validate_entity_id(cast(str, entry["entity_id"]))
        if (
            entry["integration_domain"] == "ede_peer"
            or str(entry["entity_id"]).startswith("ede_peer.")
        ) and (
            entry["integration_domain"] != "ede_peer"
            or not re.fullmatch(r"ede_input\.peer_[0-9a-f]{64}", identifier)
            or entry["entity_id"] != "ede_peer." + identifier.split(".", 1)[1]
            or any(entry.get(field) is not None for field in BINDING_FIELDS[2:])
        ):
            raise ConfigurationError(path, "invalid reserved peer binding")
        registry[identifier] = entry

    mappings = _entries(result.get("source_mappings", []), "$.source_mappings")
    for index, mapping in enumerate(mappings):
        path = f"$.source_mappings[{index}]"
        if any(field in mapping for field in BINDING_FIELDS):
            raise ConfigurationError(path, "direct entity binding bypasses the input registry")
        reference = mapping.pop("registered_input_id", None)
        if not isinstance(reference, str) or reference not in registry:
            raise ConfigurationError(f"{path}.registered_input_id", "unknown registered input")
        if reference in types and mapping.get("data_type") != types[reference]:
            raise ConfigurationError(f"{path}.data_type", "does not match the registered input")
        mapping.update(registry[reference])
    result["source_mappings"] = mappings
    return result


def registered_binding(
    binding: dict[str, object],
    *,
    label: str | None = None,
    unit: str | None = None,
    identifier: str | None = None,
) -> dict[str, object]:
    """Build one raw input from its upstream binding and optional display metadata."""
    result = {
        "identifier": identifier or _binding_id(binding),
        **{key: value for key, value in binding.items() if value is not None},
    }
    if label:
        result["display_name"] = label
    if unit:
        result["source_unit"] = unit
    return result


def register_legacy_inputs(document: Mapping[str, object]) -> dict[str, object]:
    """Produce the explicit format from a validated legacy document without changing policy."""
    if "registered_inputs" in document:
        expand_registered_inputs(document)
        return dict(document)

    result = dict(document)
    registry: dict[str, dict[str, object]] = {}
    mappings = _entries(result.get("source_mappings", []), "$.source_mappings")
    for index, mapping in enumerate(mappings):
        path = f"$.source_mappings[{index}]"
        binding = {field: mapping.pop(field) for field in BINDING_FIELDS if field in mapping}
        if any(value is not None and not isinstance(value, str) for value in binding.values()):
            raise ConfigurationError(path, "legacy binding fields must be strings or null")
        identifier = _binding_id(binding)
        registry.setdefault(
            identifier,
            registered_binding(binding),
        )
        mapping["registered_input_id"] = identifier
    result["registered_inputs"] = list(registry.values())
    result["source_mappings"] = mappings
    expand_registered_inputs(result)
    return result
