"""Explicit owner-policy sampling; never treat cached physical telemetry as a report."""

from datetime import datetime

from homeassistant.const import (
    ATTR_RESTORED,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er

from .core.contracts import DataType, SourceMapping
from .core.normalization import SourceReport
from .core.observation import ObservationStatus

POLICY_TAG = "owner_policy_snapshot"
_NATIVE_TYPES = {
    "input_number": DataType.NUMBER,
    "input_boolean": DataType.BOOLEAN,
    "input_select": DataType.CATEGORICAL,
}


def accepts_policy_binding(registry: er.EntityRegistry, mapping: SourceMapping) -> bool:
    """Registry-pinned owner helper, explicit opt-in; no template or physical source."""
    if (
        POLICY_TAG not in mapping.consumer_tags
        or not mapping.semantically_verified
        or mapping.integration_domain not in _NATIVE_TYPES
        or mapping.data_type is not _NATIVE_TYPES[mapping.integration_domain]
        or mapping.expected_update_interval is not None
        or mapping.entity_attribute is not None
        or mapping.timestamp_attribute is not None
        or mapping.registry_id is None
    ):
        return False
    entry = registry.async_get(mapping.registry_id)
    return bool(
        entry is not None
        and entry.platform == mapping.integration_domain
        and entry.domain == mapping.integration_domain
        and entry.disabled_by is None
    )


def policy_snapshot(mapping: SourceMapping, state: State | None, sampled: datetime) -> SourceReport:
    """Sample live owner configuration. A restored placeholder cannot supply a value."""
    if (
        state is None
        or state.attributes.get(ATTR_RESTORED)
        or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    ):
        return SourceReport(None, mapping.source_unit, sampled, status=ObservationStatus.UNKNOWN)
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    # Native helper may be unitless. An owner-reviewed mapping specifies the policy unit;
    # this is never applied to sensors or measurements.
    if unit is None and mapping.integration_domain == "input_number":
        unit = mapping.source_unit
    return SourceReport(state.state, unit, sampled, reported_entity_id=state.entity_id)
