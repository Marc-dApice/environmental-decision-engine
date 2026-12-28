"""Home Assistant mapping helpers shared by config flows and the EDE panel."""

import re
from copy import deepcopy
from math import isfinite
from typing import Any, cast

from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .core.calculations import RECIPES
from .core.contracts import DataType
from .core.errors import ContractError
from .core.identifiers import validate_entity_id
from .core.registered_inputs import (
    BINDING_FIELDS,
    allocate_input_id,
    expand_registered_inputs,
    register_legacy_inputs,
    registered_binding,
)

_TEMPERATURE_UNITS = frozenset({"°C", "°F", "K"})
_IDENTIFIER_TOKEN = re.compile(r"[^a-z0-9]+")


def numeric_source_options(
    hass: HomeAssistant, entity_id: str, attribute: str | None
) -> dict[str, str]:
    """Validate a quick-picker binding without suspending ordinary sensor failover."""
    state = hass.states.get(entity_id)
    if (
        entity_id.startswith("sensor.")
        and attribute is None
        and (state is not None or er.async_get(hass).async_get(entity_id) is not None)
    ):
        return {}
    if (
        entity_id.startswith("weather.")
        and attribute == "temperature"
        and state is not None
        and state.state not in ("unavailable", "unknown")
    ):
        reading = state.attributes.get("temperature")
        unit = state.attributes.get("temperature_unit")
        if (
            isinstance(reading, (int, float))
            and not isinstance(reading, bool)
            and isfinite(reading)
            and isinstance(unit, str)
            and unit in _TEMPERATURE_UNITS
        ):
            return {"entity_attribute": attribute, "source_unit": unit}
    raise ContractError("Choose an existing sensor or an available weather temperature.")


_ON_OFF_DOMAINS = frozenset({"binary_sensor", "input_boolean", "switch"})


_METADATA_ATTRIBUTES = frozenset(
    {
        "friendly_name",
        "icon",
        "entity_picture",
        "device_class",
        "state_class",
        "unit_of_measurement",
        "temperature_unit",
        "supported_features",
        "attribution",
    }
)


def registered_reading_options(
    hass: HomeAssistant, entity: str, attribute: str | None
) -> dict[str, Any]:
    """Infer a scalar reading contract without using display metadata as an observation."""
    validate_entity_id(entity)
    if entity.startswith("ede_peer."):
        raise ContractError("Accept remote inputs through EDE Connections")
    state = hass.states.get(entity)
    if state is None or state.state in ("unknown", "unavailable"):
        if (
            attribute is None
            and entity.startswith("sensor.")
            and (state is not None or er.async_get(hass).async_get(entity) is not None)
        ):
            return {}
        raise ContractError("Choose an entity with an available reading.")
    domain = entity.split(".", 1)[0]
    attrs = state.attributes
    if attribute in _METADATA_ATTRIBUTES:
        raise ContractError("Choose a scalar reading, not Home Assistant display metadata.")
    raw = state.state if attribute is None else attrs.get(attribute)
    if not isinstance(raw, bool | str | int | float) or (isinstance(raw, str) and not raw.strip()):
        raise ContractError("Choose an entity state or a scalar attribute.")
    if (domain, attribute) == ("weather", "temperature"):
        return {"data_type": "number", **numeric_source_options(hass, entity, attribute)}

    options_key = (
        "hvac_modes"
        if domain == "climate" and attribute is None
        else "fan_modes"
        if domain == "climate" and attribute == "fan_mode"
        else "options"
        if attribute is None
        else f"{attribute}s"
    )
    declared = attrs.get(options_key)
    if (
        isinstance(raw, str)
        and isinstance(declared, list | tuple)
        and all(isinstance(value, str) and value.strip() for value in declared)
        and raw in declared
    ):
        return {"data_type": "categorical", "allowed_values": sorted(set(declared))}
    if isinstance(raw, bool) or (
        attribute is None and domain in _ON_OFF_DOMAINS and raw in ("on", "off")
    ):
        return {"data_type": "boolean"}
    unit = _blank(attrs.get(ATTR_UNIT_OF_MEASUREMENT if attribute is None else f"{attribute}_unit"))
    if attribute is not None and unit is None:
        unit = _blank(attrs.get(f"{attribute}_unit_of_measurement"))
    if domain == "climate" and attribute in {
        "min_temp",
        "max_temp",
        "target_temp_step",
        "temperature",
        "current_temperature",
        "target_temp_high",
        "target_temp_low",
    }:
        unit = unit or _blank(attrs.get("temperature_unit"))
        if unit is None:
            unit = _blank(hass.config.units.temperature_unit)
    if isinstance(raw, int | float) or (
        attribute is None
        and domain
        in {
            "sensor",
            "number",
            "input_number",
        }
    ):
        try:
            numeric = isfinite(float(raw))
        except (ValueError, OverflowError):
            numeric = False
        if numeric:
            return {"data_type": "number", **({"source_unit": unit} if unit else {})}
        if isinstance(raw, int | float):
            raise ContractError("Choose a finite numeric reading.")
    return {"data_type": "text"}


def register_numeric_input(
    hass: HomeAssistant,
    document: dict[str, object],
    entity: str,
    attribute: str | None,
    display_name: str,
    *,
    source_unit_override: str | None = None,
) -> dict[str, object]:
    """Register one upstream reading; declaring its unit does not convert its value."""
    incoming = registered_reading_options(hass, entity, attribute)
    registered = er.async_get(hass).async_get(entity)
    canonical = registered.entity_id if registered else entity
    binding: dict[str, object] = {
        "entity_id": canonical,
        "integration_domain": registered.platform if registered else canonical.split(".", 1)[0],
        "registry_id": registered.id if registered else None,
        "entity_attribute": attribute,
    }
    explicit = register_legacy_inputs(document)
    inputs = cast(list[dict[str, object]], explicit["registered_inputs"])
    for row in inputs:
        same_entity = row["entity_id"] == canonical or (
            registered is not None and row.get("registry_id") == registered.id
        )
        if same_entity and row.get("entity_attribute") == binding["entity_attribute"]:
            raise ContractError("That reading is already registered; use it in Input mappings.")
    unit = incoming.get("source_unit")
    if override := _blank(source_unit_override):
        if incoming.get("data_type") != "number":
            raise ContractError("Only a numeric reading can have a source unit.")
        if attribute is None and unit and unit != override:
            raise ContractError("A numeric entity state uses its reported unit.")
        if len(override) > 24:
            raise ContractError("Source units must be 24 characters or fewer.")
        unit = override
    if attribute is None and not incoming and (state := hass.states.get(canonical)) is not None:
        unit = _blank(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
    title = display_name.strip()
    if not title:
        raise ContractError("Enter an input name.")
    input_id = allocate_input_id(title, binding, {cast(str, row["identifier"]) for row in inputs})
    row = registered_binding(binding, label=title, unit=unit, identifier=input_id)
    row.update({key: incoming[key] for key in ("data_type", "allowed_values") if key in incoming})
    explicit["registered_inputs"] = [*inputs, row]
    return explicit


def map_registered_input(
    hass: HomeAssistant,
    document: dict[str, object],
    reference: str,
    data: dict[str, Any],
    *,
    existing_only: bool,
) -> dict[str, object]:
    """Apply mapping policy without overriding the upstream binding."""
    explicit = register_legacy_inputs(document)
    inputs = cast(list[dict[str, object]], explicit["registered_inputs"])
    binding = next((item for item in inputs if item["identifier"] == reference), None)
    if binding is None:
        raise ContractError("Choose a registered input.")
    entity = cast(str, binding["entity_id"])
    registry_id = cast(str | None, binding.get("registry_id"))
    registered = er.async_get(hass).async_get(registry_id) if registry_id else None
    kind = binding.get("data_type")
    # Alpha.8 inferred switch states as text. Correct only unused, unitless
    # registrations in the candidate; existing outputs keep their type and ID.
    old = cast(list[dict[str, object]], explicit["source_mappings"])
    if (
        kind in (None, "text")
        and entity.split(".", 1)[0] in _ON_OFF_DOMAINS
        and not binding.get("entity_attribute")
        and not binding.get("source_unit")
        and not any(item["registered_input_id"] == reference for item in old)
        and not existing_only
    ):
        kind = "boolean"
        corrected = {**binding, "data_type": kind}
        inputs = [corrected if row is binding else row for row in inputs]
        explicit = {**explicit, "registered_inputs": inputs}
    if entity.startswith("climate.") and binding.get("entity_attribute") == "target_temp_step":
        source_unit = _blank(binding.get("source_unit") or data.get("source_unit"))
        output_unit = _blank(data.get("unit"))
        if existing_only:
            logical = next(
                (
                    row
                    for row in cast(list[dict[str, object]], explicit["logical_inputs"])
                    if row["identifier"] == data.get("logical_input")
                ),
                None,
            )
            output_unit = _blank(logical.get("unit")) if logical else None
        if source_unit != output_unit:
            raise ContractError("Temperature steps must use the same source and output unit.")
    addition = add_source_mapping(
        hass,
        expand_registered_inputs(explicit),
        {
            **data,
            "data_type": kind or data.get("data_type"),
            "allowed_values": binding.get("allowed_values") if not existing_only else None,
            "entity": registered.entity_id if registered else entity,
            "entity_attribute": binding.get("entity_attribute"),
            "timestamp_attribute": binding.get("timestamp_attribute"),
            "source_unit": binding.get("source_unit") or data.get("source_unit"),
        },
        existing_only=existing_only,
    )
    expanded = cast(list[dict[str, object]], addition["source_mappings"])
    new = {name: value for name, value in expanded[-1].items() if name not in BINDING_FIELDS}
    new["registered_input_id"] = reference
    return {**addition, "registered_inputs": inputs, "source_mappings": [*old, new]}


def add_source_mapping(
    hass: HomeAssistant,
    value: dict[str, object],
    data: dict[str, Any],
    *,
    existing_only: bool = False,
) -> dict[str, object]:
    """Add one HA entity mapping while retaining the v1 document contract."""
    document = deepcopy(value)
    inputs = cast(list[dict[str, object]], document["logical_inputs"])
    sources = cast(list[dict[str, object]], document["source_mappings"])
    identifier = str(data["logical_input"]).strip()
    if "." not in identifier:
        identifier = f"custom.{identifier}"
    selected = next((item for item in inputs if item["identifier"] == identifier), None)
    if selected is None and existing_only:
        raise ContractError("Choose an existing logical input")

    entity_id = str(data["entity"])
    registered = (
        None if entity_id.startswith("ede_peer.") else er.async_get(hass).async_get(entity_id)
    )
    canonical_entity = registered.entity_id if registered else entity_id
    if any(
        item["logical_input_id"] == identifier
        and (
            (registered is not None and item.get("registry_id") == registered.id)
            or (registered is None and item["entity_id"] == canonical_entity)
        )
        and item.get("entity_attribute") == _blank(data.get("entity_attribute"))
        for item in sources
    ):
        raise ContractError("That source is already mapped to this logical input")

    if selected is None:
        selected = _new_logical_input(hass, identifier, entity_id, data)
        inputs.append(selected)
    else:
        _validate_existing(selected, data)

    role, object_id = canonical_entity.split(".", 1)
    provider = canonical_entity if role == "calculated" else f"{role}.entity_{object_id}"
    if role == "calculated":
        recipe = next(
            (
                item
                for item in cast(list[dict[str, Any]], document.get("calculated_inputs", []))
                if item["id"] == canonical_entity
            ),
            None,
        )
        if recipe is None or registered is not None:
            raise ContractError("Choose a defined internal calculation.")
        semantics, unit = RECIPES[recipe["kind"]][1]
        if selected.get("unit") != unit or selected.get("measurement_scope") != recipe["scope"]:
            raise ContractError("Calculation quantity, unit and scope must match.")
        if not existing_only:
            selected["measurement_semantics"] = semantics
        elif selected.get("measurement_semantics") != semantics:
            raise ContractError("Calculated and measured quantities must match.")

    attribute = _blank(data.get("entity_attribute"))
    if attribute:
        attribute_id = _IDENTIFIER_TOKEN.sub("_", attribute.lower()).strip("_")
        if not attribute_id:
            raise ContractError("Entity attribute must contain a letter or number")
        provider = f"{provider}_attribute_{attribute_id}"
    mapping_id = f"{identifier}.{provider}"
    if any(item["identifier"] == mapping_id for item in sources):
        raise ContractError("That source identifier already exists")

    source_unit = _blank(data.get("source_unit"))
    if source_unit is None and attribute is None and role != "ede_peer":
        state = hass.states.get(canonical_entity)
        if state is not None:
            source_unit = _blank(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
    sources.append(
        {
            "identifier": mapping_id,
            "logical_input_id": identifier,
            "physical_source_id": provider,
            "integration_domain": registered.platform if registered else role,
            "entity_id": canonical_entity,
            "registry_id": registered.id if registered else None,
            "entity_attribute": attribute,
            "timestamp_attribute": _blank(data.get("timestamp_attribute")),
            "data_type": selected["data_type"],
            "source_unit": source_unit,
            # This misspelled v1 contract key is intentionally retained for compatibility.
            "measurement_boundary": str(
                data.get("measurement_scope") or selected.get("measurement_scope") or identifier
            ).strip(),
            "priority": int(data["priority"]),
            "freshness_seconds": int(data["freshness"]),
            "expected_update_interval_seconds": _optional_int(data.get("cadence")),
            "recovery_observations": int(data["recovery"]),
            "semantically_verified": bool(data["verified"]),
        }
    )
    return document


def _new_logical_input(
    hass: HomeAssistant, identifier: str, entity_id: str, data: dict[str, Any]
) -> dict[str, object]:
    data_type = str(data["data_type"])
    unit = _blank(data.get("unit"))
    display_name = str(data.get("display_name") or identifier).strip()
    semantics = _blank(data.get("measurement_semantics")) or identifier
    known_quantities = {
        quantity: typed_unit
        for operands, result, _ in RECIPES.values()
        for quantity, typed_unit in (*operands.values(), result)
    }
    if semantics != identifier and (
        semantics not in known_quantities
        or data_type != "number"
        or known_quantities[semantics] != unit
    ):
        raise ContractError("Declared calculation quantity must have its exact numeric unit.")
    logical: dict[str, object] = {
        "identifier": identifier,
        "display_name": display_name,
        "domain": "custom",
        "data_type": data_type,
        "unit": unit,
        "measurement_semantics": semantics,
        "measurement_scope": str(data["measurement_scope"]).strip(),
        "allowed_values": (
            data["allowed_values"]
            if isinstance(data.get("allowed_values"), list)
            else [
                item.strip()
                for item in str(data.get("allowed_values") or "").split(",")
                if item.strip()
            ]
        ),
    }
    state = None if entity_id.startswith("ede_peer.") else hass.states.get(entity_id)
    source_unit = _blank(data.get("source_unit"))
    if source_unit is None and state is not None:
        source_unit = _blank(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
    if (
        data_type == DataType.NUMBER.value
        and unit in _TEMPERATURE_UNITS
        and source_unit in _TEMPERATURE_UNITS
        and state is not None
        and (
            state.attributes.get(ATTR_DEVICE_CLASS) == "temperature"
            or (entity_id.startswith("weather.") and data.get("entity_attribute") == "temperature")
        )
    ):
        logical.update(
            measurement_semantics="temperature",
            measurement_kind="instantaneous",
            publication={"device_class": "temperature", "state_class": "measurement"},
        )
    return logical


def _validate_existing(logical: dict[str, object], data: dict[str, Any]) -> None:
    supplied_type = data.get("data_type")
    if supplied_type is not None and supplied_type != logical["data_type"]:
        raise ContractError("Backup value type must match the logical input")
    scope = str(data.get("measurement_scope") or logical.get("measurement_scope") or "").strip()
    existing_scope = str(logical.get("measurement_scope") or "").strip()
    if existing_scope and scope != existing_scope:
        raise ContractError("Backup measurement scope must match the logical input")


def _blank(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: object) -> int | None:
    return None if value in (None, "") else int(cast(str | int, value))
