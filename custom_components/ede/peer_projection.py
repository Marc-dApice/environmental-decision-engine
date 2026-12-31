"""Project local registered inputs and remote approvals without creating HA state aliases."""

from datetime import UTC, datetime
from hashlib import sha256
from json import dumps
from math import isfinite
from typing import Any, cast
from uuid import UUID

from homeassistant.const import ATTR_RESTORED, ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .core.configuration import EDEConfiguration
from .core.connections import InputSpec, LocalReading, SharedReading
from .core.contracts import DataType, ExpectedUpdateBehavior, ScalarValue
from .core.errors import ContractError
from .core.observation import ObservationProvenance, ObservationStatus, QualityClassification
from .core.registered_inputs import register_legacy_inputs
from .legacy_export_alias import ExportAlias, effective_aliases


def _whole_seconds(value: object) -> int:
    # The HA config serializer represents durations as floats. Preserve only exact
    # integer seconds for the strict v1 wire contract; never round owner settings.
    if type(value) is int:
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ContractError("peer duration requires whole seconds")


def project_local(
    hass: HomeAssistant,
    document: EDEConfiguration,
    identity: UUID,
    aliases: tuple[ExportAlias, ...] = (),
) -> tuple[LocalReading, ...]:
    """Use exact raw registered bindings, not selected/mapped EDE outputs."""
    raw = register_legacy_inputs(document.to_dict())
    registry = er.async_get(hass)
    result = []
    now = datetime.now(UTC)
    mappings = cast(list[dict[str, Any]], raw.get("source_mappings", []))
    rows = cast(list[dict[str, Any]], raw.get("registered_inputs", []))
    projected = effective_aliases(rows, aliases)
    reserved = {a.input_id for a in aliases}
    for row in rows:
        name = row["identifier"]
        if name in reserved:
            continue
        alias = projected.get(name)
        outward = alias.input_id if alias else name
        if (
            not outward.startswith("ede_input.")
            or outward.startswith("ede_input.peer_")
            or row["integration_domain"] in {"ede", "ede_peer", "calculated"}
        ):
            continue
        related = [
            m for m in mappings if m["registered_input_id"] == name and m.get("enabled", True)
        ]
        # Ambiguous local declarations are not silently reconciled.
        declarations = {
            (
                m.get("data_type"),
                m.get("source_unit"),
                m.get("expected_update_interval_seconds"),
                m.get("freshness_seconds", 300),
            )
            for m in related
        }
        if len(declarations) > 1:
            continue
        declared = next(iter(declarations), (None, None, None, 120))
        kind = row.get("data_type", declared[0])
        if kind is None or (declared[0] is not None and kind != declared[0]):
            continue
        unit = row.get("source_unit", declared[1])
        if declared[1] is not None and unit != declared[1]:
            continue
        entity = registry.async_get(row.get("registry_id") or row["entity_id"])
        if alias and (
            entity is None
            or entity.disabled
            or entity.entity_id != row["entity_id"]
            or entity.platform != row["integration_domain"]
        ):
            continue
        if entity is None and row.get("registry_id") is not None:
            state = None
        elif entity is not None and entity.platform == "ede":
            continue
        else:
            entity_id = entity.entity_id if entity else row["entity_id"]
            if entity_id.startswith("ede_peer.") or entity_id.split(".", 1)[1].startswith("ede_"):
                continue
            state = hass.states.get(entity_id)
        try:
            if state is not None and not row.get("entity_attribute") and kind == "number":
                # An actual unit change forces a new spec (even if the old mapping disagrees).
                unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or unit
            spec = InputSpec.from_wire(
                {
                    "input_id": outward,
                    "display_name": row.get("display_name", name),
                    "data_type": kind,
                    "unit": unit,
                    "allowed_values": row.get("allowed_values", []),
                    "update_behavior": ExpectedUpdateBehavior.PUSH_WITH_HEARTBEAT.value
                    if declared[2]
                    else ExpectedUpdateBehavior.ON_DEMAND.value,
                    "expected_interval_seconds": None
                    if declared[2] is None
                    else _whole_seconds(declared[2]),
                    "maximum_age_seconds": _whole_seconds(declared[3]),
                    "binding_revision": sha256(
                        dumps(
                            [
                                str(identity),
                                row["integration_domain"],
                                row["entity_id"],
                                row.get("registry_id"),
                                row.get("entity_attribute"),
                                row.get("timestamp_attribute"),
                                *([alias.wire()] if alias else []),
                            ],
                            separators=(",", ":"),
                        ).encode()
                    ).hexdigest(),
                }
            )
        except (ContractError, ValueError, TypeError):
            continue
        value: object = None
        observed = None
        timestamp_kind = "unknown"
        status = ObservationStatus.UNAVAILABLE
        quality = QualityClassification.MISSING
        if state is not None and not state.attributes.get(ATTR_RESTORED):
            observed = state.last_reported
            timestamp_kind = "ha_state_report"
            if row.get("timestamp_attribute"):
                raw_time = state.attributes.get(row["timestamp_attribute"])
                try:
                    observed = (
                        datetime.fromisoformat(raw_time) if isinstance(raw_time, str) else raw_time
                    )
                    if not isinstance(observed, datetime) or observed.utcoffset() is None:
                        raise ValueError
                    timestamp_kind = "provider_observation"
                except (ValueError, TypeError):
                    observed, timestamp_kind = None, "unknown"
            if observed is not None and observed > now:
                observed, timestamp_kind = None, "unknown"
            if state.state == "unknown":
                status = ObservationStatus.UNKNOWN
            elif state.state != "unavailable" and observed is not None:
                value = (
                    state.attributes.get(row["entity_attribute"])
                    if row.get("entity_attribute")
                    else state.state
                )
                try:
                    if spec.data_type is DataType.NUMBER and not isinstance(value, bool):
                        value = float(str(value))
                        if not isfinite(value):
                            raise ValueError
                    elif spec.data_type is DataType.BOOLEAN and isinstance(value, str):
                        value = {"on": True, "off": False, "true": True, "false": False}[
                            value.lower()
                        ]
                    if not spec.accepts(value):
                        raise ValueError
                    if (now - observed).total_seconds() > spec.maximum_age_seconds:
                        quality, value = QualityClassification.STALE, None
                    else:
                        status, quality = ObservationStatus.AVAILABLE, QualityClassification.VALID
                except (ValueError, KeyError, TypeError):
                    quality, value = QualityClassification.INVALID, None
        result.append(
            LocalReading(
                identity,
                SharedReading(
                    spec,
                    observed,
                    status,
                    cast(ScalarValue | None, value),
                    quality,
                    ObservationProvenance.REPORTED,
                    timestamp_kind,
                    1.0 if status is ObservationStatus.AVAILABLE else 0.0,
                ),
            )
        )
    return tuple(result)


def remote_registration(local_id: str, spec: InputSpec) -> dict[str, object]:
    """A reserved virtual input binding; only the peer adapter can produce its report."""
    return {
        "identifier": local_id,
        "entity_id": "ede_peer." + local_id.split(".", 1)[1],
        "integration_domain": "ede_peer",
        "display_name": spec.display_name,
        "data_type": spec.data_type.value,
        **({"source_unit": spec.unit} if spec.unit is not None else {}),
        **({"allowed_values": list(spec.allowed_values)} if spec.allowed_values else {}),
    }
