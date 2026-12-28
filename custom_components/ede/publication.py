"""Home Assistant publication plans and projections without runtime registration."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from .core.components import Component
from .core.configuration import EDEConfiguration, measurement_scopes
from .core.contracts import (
    RESERVED_STATES,
    DataType,
    LogicalInputContract,
    MeasurementKind,
    ScalarValue,
)
from .core.dependencies import validate_feedback
from .core.errors import ConfigurationError, ContractError
from .core.observation import ObservationProvenance
from .core.source_manager import ResolvedInput

_SENSOR_UNITS = {
    "temperature": frozenset({"°C", "°F", "K"}),
    "power": frozenset({"mW", "W", "kW", "MW", "GW", "TW", "BTU/h"}),
    "battery": frozenset({"%"}),
    "humidity": frozenset({"%"}),
    "energy": frozenset(
        {
            "J",
            "kJ",
            "MJ",
            "GJ",
            "mWh",
            "Wh",
            "kWh",
            "MWh",
            "GWh",
            "TWh",
            "cal",
            "kcal",
            "Mcal",
            "Gcal",
            "thm",
        }
    ),
}
_OBJECT_ID = re.compile(r"(?!_)[a-z0-9_]+(?<!_)")
_BINARY_CLASSES = frozenset(
    {
        "battery",
        "battery_charging",
        "cold",
        "connectivity",
        "door",
        "garage_door",
        "gas",
        "heat",
        "light",
        "lock",
        "moisture",
        "motion",
        "moving",
        "occupancy",
        "opening",
        "plug",
        "power",
        "presence",
        "problem",
        "running",
        "safety",
        "smoke",
        "sound",
        "tamper",
        "update",
        "vibration",
        "window",
    }
)
_ACCUMULATED_OR_SESSION = frozenset(
    {
        MeasurementKind.ACCUMULATED,
        MeasurementKind.MONOTONIC_COUNTER,
        MeasurementKind.RESETTABLE_COUNTER,
        MeasurementKind.SESSION,
    }
)


class EntityPlatform(StrEnum):
    SENSOR = "sensor"
    BINARY_SENSOR = "binary_sensor"


@dataclass(frozen=True, slots=True)
class PublicationSignature:
    """Meaning that must stay compatible for the lifetime of a registry identity."""

    data_type: DataType
    unit: str | None
    measurement_kind: MeasurementKind
    semantics: str
    scope: str | None
    device_class: str | None
    state_class: str | None
    options: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PublicationDescriptor:
    """Everything the future entity platform needs to register a read-only scalar."""

    logical_input: str
    unique_id: str
    suggested_entity_id: str
    name: str
    platform: EntityPlatform
    signature: PublicationSignature
    suggested_display_precision: int | None
    eligibility_profile: str
    diagnostics: bool
    owner: Component = Component.SOURCE_MANAGER

    @property
    def ownership_attributes(self) -> tuple[tuple[str, ScalarValue | None], ...]:
        return (("ede_source", self.owner.value),)


@dataclass(frozen=True, slots=True)
class PublishedState:
    """Compact state projection suitable for comparing before a Recorder write."""

    available: bool
    value: ScalarValue | datetime | None
    attributes: tuple[tuple[str, ScalarValue | None], ...]


def describe_input(
    contract: LogicalInputContract,
    instance_id: str,
    measurement_scope: str | None = None,
    *,
    owner: Component = Component.SOURCE_MANAGER,
) -> PublicationDescriptor | None:
    """Translate the generic publication intent into native metadata."""
    options = contract.publication
    if not options.enabled:
        return None
    if not instance_id.strip():
        raise ContractError("publication requires a stable configuration instance ID")
    data_type = contract.data_type
    platform = (
        EntityPlatform.BINARY_SENSOR if data_type is DataType.BOOLEAN else EntityPlatform.SENSOR
    )
    if options.platform is not None and options.platform != platform.value:
        raise ContractError(f"{data_type} publication requires platform {platform}")
    device_class = options.device_class
    state_class = options.state_class
    precision = options.suggested_display_precision
    enum_options = tuple(sorted(contract.allowed_values))
    if data_type is DataType.CATEGORICAL:
        if device_class not in (None, "enum"):
            raise ContractError("categorical publication requires enum device class")
        if any(not _valid_text(value) for value in enum_options):
            raise ContractError(
                "enum options must be non-empty, non-reserved HA states up to 255 characters"
            )
        device_class = "enum"
    elif data_type is DataType.BOOLEAN:
        if device_class is not None and device_class not in _BINARY_CLASSES:
            raise ContractError("unsupported binary sensor device class")
    elif data_type is DataType.TEXT:
        if device_class is not None:
            raise ContractError("text publication uses an ordinary sensor")
    elif device_class is not None and contract.unit not in _SENSOR_UNITS.get(device_class, ()):
        raise ContractError("unsupported numeric device class or incompatible canonical unit")

    if data_type is not DataType.NUMBER and (state_class is not None or precision is not None):
        raise ContractError("state class and display precision require a numeric sensor")
    if state_class is not None and (
        state_class != "measurement"
        or contract.measurement_kind is not MeasurementKind.INSTANTANEOUS
        or contract.unit in _SENSOR_UNITS["energy"]
    ):
        raise ContractError("only instantaneous measurements can publish measurement statistics")
    if contract.measurement_kind in _ACCUMULATED_OR_SESSION and device_class == "power":
        raise ContractError("power device class requires a non-cumulative value")
    # Escape underscores before encoding logical separators. The suggestion is a creation hint.
    object_id = contract.identifier.replace("_", "_u").replace(".", "_d")
    suggestion = options.suggested_entity_id or f"{platform}.{owner.entity_prefix}{object_id}"
    domain, _, object_name = suggestion.partition(".")
    if domain != platform or not _OBJECT_ID.fullmatch(object_name) or len(suggestion) > 255:
        raise ContractError("suggested entity ID must be a valid platform ID up to 255 characters")
    # Preserve the existing Source Manager key. Other owners have a disjoint key space.
    owner_key = "" if owner is Component.SOURCE_MANAGER else f"{owner.value}:"
    name = options.display_name or f"EDE {owner.short_name} \N{EN DASH} {contract.display_name}"
    return PublicationDescriptor(
        logical_input=contract.identifier,
        unique_id=f"{len(instance_id)}:{instance_id}:{owner_key}{contract.identifier}",
        suggested_entity_id=suggestion,
        name=name,
        platform=platform,
        signature=PublicationSignature(
            data_type,
            contract.unit,
            contract.measurement_kind,
            contract.measurement_semantics,
            contract.measurement_scope or measurement_scope,
            device_class,
            state_class,
            enum_options,
        ),
        suggested_display_precision=precision,
        eligibility_profile=options.profile.name,
        diagnostics=options.diagnostics,
        owner=owner,
    )


def prepare_publication(
    configuration: EDEConfiguration,
    instance_id: str,
    *,
    retained_signatures: Mapping[str, PublicationSignature] | None = None,
    registry_entities: Mapping[str, str] | None = None,
    external_dependencies: Mapping[str, Iterable[str]] | None = None,
    other_outputs: Iterable[PublicationDescriptor] = (),
) -> tuple[PublicationDescriptor, ...]:
    """Validate metadata, revision compatibility, and known graph links before activation.

    Registry aliases map current entity IDs to logical IDs, including renamed and retained entries.
    Signatures are keyed by unique ID and include removed or disabled entries.
    """
    scopes = measurement_scopes(configuration)
    descriptors = []
    aliases = dict(registry_entities or {})
    for index, contract in enumerate(configuration.logical_inputs):
        try:
            descriptor = describe_input(contract, instance_id, scopes.get(contract.identifier))
            if descriptor is None:
                continue
            previous = (retained_signatures or {}).get(descriptor.unique_id)
            if previous is not None:
                signature = descriptor.signature
                if signature.scope is None:
                    signature = replace(signature, scope=previous.scope)
                if replace(previous, scope=previous.scope or signature.scope) != signature:
                    raise ContractError(
                        "incompatible publication change requires migration or a new logical ID"
                    )
                descriptor = replace(descriptor, signature=signature)
            suggestion = descriptor.suggested_entity_id
            if aliases.get(suggestion, descriptor.logical_input) != descriptor.logical_input:
                raise ContractError(
                    "suggested publication entity ID collides with another logical input"
                )
            aliases[suggestion] = descriptor.logical_input
            descriptors.append(descriptor)
        except ContractError as err:
            raise ConfigurationError(f"$.logical_inputs[{index}].publication", str(err)) from err
    all_outputs = (*descriptors, *other_outputs)
    for field in ("unique_id", "suggested_entity_id"):
        values = [getattr(item, field) for item in all_outputs]
        if len(values) != len(set(values)):
            raise ConfigurationError("$.logical_inputs", f"duplicate publication {field}")
    try:
        validate_feedback(configuration.source_mappings, aliases, external_dependencies)
    except ContractError as err:
        raise ConfigurationError("$.source_mappings", str(err)) from err
    return tuple(descriptors)


def _valid_text(value: str) -> bool:
    state = value.strip().lower()
    return 0 < len(value) <= 255 and bool(state) and state not in RESERVED_STATES


def project_state(descriptor: PublicationDescriptor, result: ResolvedInput) -> PublishedState:
    """Publish normalised state and optional compact provenance without raw data or clocks."""
    if (
        descriptor.owner is not Component.SOURCE_MANAGER
        or descriptor.logical_input != result.logical_input_id
        or descriptor.eligibility_profile != result.eligibility_profile.name
        or descriptor.signature.data_type is not result.data_type
        or descriptor.signature.unit != result.unit
    ):
        raise ContractError("resolved input does not match the publication descriptor")
    value = result.value
    available = result.available
    if isinstance(value, str) and not _valid_text(value):
        value, available = None, False
    attributes = (
        (
            ("logical_input", result.logical_input_id),
            ("active_source", result.selected_source_id),
            ("preferred_source", result.preferred_source_id),
            ("source_priority", result.source_priority),
            ("fallback_active", result.fallback_active),
            ("source_quality", result.quality.value),
            ("selection_reason", result.reason.value),
            ("observation_scope", descriptor.signature.scope),
            *(
                (("observation_provenance", "calculated"),)
                if result.provenance is ObservationProvenance.CALCULATED
                else ()
            ),
        )
        if descriptor.diagnostics
        else ()
    )
    return PublishedState(available, value, descriptor.ownership_attributes + attributes)
