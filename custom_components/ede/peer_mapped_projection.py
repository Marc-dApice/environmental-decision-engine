"""Conservative native HA source evidence projection for Phase 2.

Not wired to the listener. The caller must capture the exact accepted report
and registry evidence together; never use a later poll timestamp as freshness.
The first native slice permits a single owner-reviewed direct source only.
"""

from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from homeassistant.const import ATTR_RESTORED, ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .core.configuration import EDEConfiguration
from .core.connections import _canonical
from .core.contracts import SourceMapping
from .core.mapped_exchange import LocalMappedOffer, project_mapped
from .core.normalization import SourceReport, normalize_report
from .core.observation import require_aware
from .core.source_manager import ResolvedInput

_BLOCKED_PLATFORMS = frozenset({"ede", "ede_peer", "calculated", "template", "group", "mqtt"})


@dataclass(frozen=True, slots=True)
class DirectSource:
    """Owner-reviewed registry-bound selection; never inferred from a display name."""

    mapping_id: str
    registry_id: str
    platform: str
    config_entry_id: str
    device_id: str


@dataclass(frozen=True, slots=True)
class AcceptedNativeEvidence:
    """Capture only with the actual accepted input report, not a subsequent HA read."""

    mapping_id: str
    report: SourceReport
    last_reported: datetime
    source: DirectSource


@dataclass(frozen=True, slots=True)
class NativeMappedResult:
    """One immutable worker result and the exact accepted HA report behind it."""

    result: ResolvedInput
    evidence: AcceptedNativeEvidence


def capture_source(
    registry: er.EntityRegistry, mapping: SourceMapping, entity: str
) -> DirectSource | None:
    """Capture registry provenance on the HA event loop when the report arrives."""
    entry = registry.async_get(mapping.registry_id or entity)
    if (
        entry is None
        or entry.entity_id != entity
        or entry.disabled_by is not None
        or not entry.id
        or not entry.config_entry_id
        or not entry.device_id
        or entry.platform != mapping.integration_domain
        or entry.platform in _BLOCKED_PLATFORMS
    ):
        return None
    return DirectSource(
        mapping.identifier, entry.id, entry.platform, entry.config_entry_id, entry.device_id
    )


def project_verified_source(
    hass: HomeAssistant,
    config: EDEConfiguration,
    result: ResolvedInput,
    enrolment: DirectSource,
    evidence: AcceptedNativeEvidence,
    *,
    direct_platforms: frozenset[str],
    identity: UUID,
    now: datetime,
) -> LocalMappedOffer | None:
    """A single direct local source, exact registry and normalized selected evidence.

    Call on HA's event loop with immutable result/report captured from the same
    runtime cycle. HA registry and current state only reject stale/mismatched
    evidence, never manufacture a new report or timestamp.
    """
    require_aware(now, "now")
    require_aware(evidence.last_reported, "last_reported")
    mappings = tuple(
        m
        for m in config.source_mappings
        if m.enabled and m.logical_input_id == result.logical_input_id
    )
    if len(mappings) != 1:
        return None  # lineage/fallback epochs require a separately reviewed design
    mapping = mappings[0]
    if (
        evidence.source != enrolment
        or mapping.identifier != enrolment.mapping_id
        or mapping.identifier != evidence.mapping_id
        or mapping.integration_domain != enrolment.platform
        or enrolment.platform not in direct_platforms
        or enrolment.platform in _BLOCKED_PLATFORMS
        or not enrolment.registry_id
        or not enrolment.config_entry_id
        or not enrolment.device_id
        or mapping.registry_id not in (None, enrolment.registry_id)
    ):
        return None
    registry = er.async_get(hass)
    entry = registry.async_get(enrolment.registry_id)
    if (
        entry is None
        or entry.id != enrolment.registry_id
        or entry.platform != enrolment.platform
        or entry.config_entry_id != enrolment.config_entry_id
        or entry.device_id != enrolment.device_id
        or entry.disabled_by is not None
        or (mapping.registry_id is None and mapping.entity_id != entry.entity_id)
    ):
        return None
    state = hass.states.get(entry.entity_id)
    if (
        state is None
        or state.attributes.get(ATTR_RESTORED)
        or state.last_reported != evidence.last_reported
        or state.state in ("unknown", "unavailable")
        or not evidence.last_reported <= evidence.report.received_at <= now
        or evidence.report.reported_entity_id != entry.entity_id
    ):
        return None
    # Check the exact raw state/attribute and its declared timestamp, not a label.
    attrs = state.attributes
    if mapping.entity_attribute:
        if mapping.entity_attribute not in attrs:
            return None
        raw_value = attrs[mapping.entity_attribute]
        unit = mapping.source_unit
    else:
        raw_value = state.state
        unit = attrs.get(ATTR_UNIT_OF_MEASUREMENT)
    if evidence.report.value != raw_value or evidence.report.unit != unit:
        return None
    if mapping.timestamp_attribute:
        value = attrs.get(mapping.timestamp_attribute)
        try:
            observed = datetime.fromisoformat(value) if isinstance(value, str) else value
            if not isinstance(observed, datetime) or observed.utcoffset() is None:
                return None
        except ValueError:
            return None
        if evidence.report.observed_at != observed:
            return None
    elif evidence.report.observed_at is not None:
        return None  # actual HA provider timestamp must have a registered attribute source
    logical = next(
        (item for item in config.logical_inputs if item.identifier == result.logical_input_id), None
    )
    if logical is None:
        return None
    obs, issue = normalize_report(evidence.report, mapping, logical)
    if (
        issue is not None
        or obs != result.observation
        or result.selected_source_id != mapping.physical_source_id
        or result.value != obs.normalized_value
    ):
        return None
    offer = project_mapped(
        config, result, identity=identity, now=now, ha_reported_at=evidence.last_reported
    )
    if offer is None:
        return None
    # Legacy registrations may omit the registry ID. Bind its exact reviewed physical
    # identity too (opaque digest only on the wire); a similar-looking replacement
    # must not inherit a peer's consent.
    binding = sha256(
        _canonical([offer.offer.spec.value_spec.binding_revision, asdict(enrolment)])
    ).hexdigest()
    value_spec = replace(offer.offer.spec.value_spec, binding_revision=binding)
    spec = replace(offer.offer.spec, value_spec=value_spec)
    return replace(
        offer,
        offer=replace(
            offer.offer, spec=spec, reading=replace(offer.offer.reading, spec=value_spec)
        ),
    )
