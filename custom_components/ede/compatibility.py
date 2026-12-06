"""Pure compatibility transforms for native EDE configuration documents."""

import re
from typing import cast

from .core.contracts import DataType, MeasurementKind

_TEMPERATURE_UNITS = frozenset({"°C", "°F", "K"})
_LEGACY_TEMPERATURE_IDENTIFIERS = frozenset({"custom.external_temprature"})
_AMBIGUOUS_MEASUREMENT_TOKENS = frozenset(
    {"accumulated", "change", "counter", "cumulative", "delta", "rate", "session", "total"}
)
_TOKEN = re.compile(r"[^a-z0-9]+")


def enrich_temperature_metadata(document: dict[str, object]) -> set[str]:
    """Add measurement metadata only to unambiguous instantaneous temperatures."""
    inputs = cast(list[dict[str, object]], document.get("logical_inputs", []))
    mappings = cast(list[dict[str, object]], document.get("source_mappings", []))
    changed: set[str] = set()
    for logical in inputs:
        identifier = str(logical.get("identifier", ""))
        semantics = str(logical.get("measurement_semantics", ""))
        semantic_tokens = set(_TOKEN.split(f"{identifier} {semantics}".lower()))
        descriptive_tokens = set(
            _TOKEN.split(
                f"{logical.get('display_name', '')} {logical.get('measurement_scope', '')}".lower()
            )
        )
        legacy_temperature = (
            identifier in _LEGACY_TEMPERATURE_IDENTIFIERS
            and "temperature" in descriptive_tokens
            and not descriptive_tokens.intersection(_AMBIGUOUS_MEASUREMENT_TOKENS)
        )
        publication = cast(dict[str, object], logical.get("publication", {}))
        kind = logical.get("measurement_kind", MeasurementKind.UNSPECIFIED.value)
        source_units = {
            mapping.get("source_unit")
            for mapping in mappings
            if mapping.get("logical_input_id") == identifier and mapping.get("enabled", True)
        }
        eligible = (
            logical.get("data_type") == DataType.NUMBER.value
            and logical.get("unit") in _TEMPERATURE_UNITS
            and bool(source_units)
            and source_units <= _TEMPERATURE_UNITS
            and ("temperature" in semantic_tokens or legacy_temperature)
            and kind in (MeasurementKind.UNSPECIFIED.value, MeasurementKind.INSTANTANEOUS.value)
            and publication.get("device_class") in (None, "temperature")
            and publication.get("state_class") in (None, "measurement")
        )
        if not eligible:
            continue
        if "publication" not in logical:
            logical["publication"] = publication
        if (
            kind != MeasurementKind.INSTANTANEOUS.value
            or publication.get("device_class") != "temperature"
            or publication.get("state_class") != "measurement"
        ):
            logical["measurement_kind"] = MeasurementKind.INSTANTANEOUS.value
            publication["device_class"] = "temperature"
            publication["state_class"] = "measurement"
            changed.add(identifier)
    return changed
