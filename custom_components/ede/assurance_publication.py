"""Optional adapter descriptors for portable health and incident outputs."""

from dataclasses import dataclass, replace
from datetime import datetime, tzinfo
from enum import StrEnum

from .core.assurance import Assurance
from .core.components import Component
from .core.configuration import EDEConfiguration
from .core.contracts import DataType, LogicalInputContract, ScalarValue
from .core.health import HealthState
from .core.incidents import Severity
from .core.reliability import Period
from .publication import PublicationDescriptor, PublishedState, describe_input


class AssuranceMetric(StrEnum):
    DELIVERY = "delivery_reliability"
    SOURCE_AVAILABILITY = "source_availability"
    SOURCE_HEALTH = "source_health"
    LAST_OBSERVATION = "last_successful_observation"
    INPUT_AVAILABILITY = "resolved_input_availability"
    PRIMARY_UTILISATION = "primary_utilisation"
    FALLBACK_UTILISATION = "fallback_utilisation"
    REDUNDANCY_COVERAGE = "redundancy_coverage"
    ACTIVE_INCIDENTS = "active_incident_count"
    CRITICAL_INCIDENTS = "critical_incident_count"
    ATTENTION_REQUIRED = "attention_required"


_HEALTH_OPTIONS = frozenset(item.value for item in HealthState if item is not HealthState.UNKNOWN)
_PERCENT = frozenset(
    {
        AssuranceMetric.DELIVERY,
        AssuranceMetric.SOURCE_AVAILABILITY,
        AssuranceMetric.INPUT_AVAILABILITY,
        AssuranceMetric.PRIMARY_UTILISATION,
        AssuranceMetric.FALLBACK_UTILISATION,
        AssuranceMetric.REDUNDANCY_COVERAGE,
    }
)


@dataclass(frozen=True, slots=True)
class AssuranceOutput:
    descriptor: PublicationDescriptor
    metric: AssuranceMetric
    source_mapping_id: str | None = None
    logical_id: str | None = None
    period: Period | None = None


def _metric(
    instance_id: str,
    owner: Component,
    metric: AssuranceMetric,
    name: str,
    *,
    scope: str | None = None,
    mapping_id: str | None = None,
    logical_id: str | None = None,
    period: Period | None = None,
) -> AssuranceOutput:
    identifier = f"assurance.{metric.value}"
    if scope is not None:
        identifier += f".{scope}"
    if period is not None:
        # Logical identifiers require an alpha-prefixed segment.
        identifier += f".period_{period.value}"
    kind = {
        AssuranceMetric.SOURCE_HEALTH: DataType.CATEGORICAL,
        AssuranceMetric.ATTENTION_REQUIRED: DataType.BOOLEAN,
        AssuranceMetric.LAST_OBSERVATION: DataType.TEXT,
    }.get(metric, DataType.NUMBER)
    contract = LogicalInputContract(
        identifier,
        name,
        "assurance",
        kind,
        unit="%" if metric in _PERCENT else None,
        measurement_semantics=metric.value,
        allowed_values=_HEALTH_OPTIONS if kind is DataType.CATEGORICAL else frozenset(),
    )
    descriptor = describe_input(contract, instance_id, owner=owner)
    assert descriptor is not None
    if metric is AssuranceMetric.LAST_OBSERVATION:
        descriptor = replace(
            descriptor, signature=replace(descriptor.signature, device_class="timestamp")
        )
    return AssuranceOutput(descriptor, metric, mapping_id, logical_id, period)


def describe_assurance(
    configuration: EDEConfiguration, instance_id: str
) -> tuple[AssuranceOutput, ...]:
    """Generate only opt-in detail and small aggregate outputs for configured monitoring."""
    options = configuration.assurance
    outputs: list[AssuranceOutput] = []
    sources = {
        item.physical_source_id: item
        for item in sorted(
            configuration.source_mappings, key=lambda item: item.identifier, reverse=True
        )
        if item.enabled
    }
    for source_id in sorted(options.published_sources & sources.keys()):
        mapping = sources[source_id]
        for period in Period:
            outputs.append(
                _metric(
                    instance_id,
                    Component.HEALTH_MONITOR,
                    AssuranceMetric.DELIVERY,
                    f"{source_id} reliability {period.value}",
                    scope=source_id,
                    mapping_id=mapping.identifier,
                    period=period,
                )
            )
        for metric, name in (
            (AssuranceMetric.SOURCE_AVAILABILITY, "availability today"),
            (AssuranceMetric.SOURCE_HEALTH, "health"),
            (AssuranceMetric.LAST_OBSERVATION, "last successful observation"),
        ):
            outputs.append(
                _metric(
                    instance_id,
                    Component.HEALTH_MONITOR,
                    metric,
                    f"{source_id} {name}",
                    scope=source_id,
                    mapping_id=mapping.identifier,
                )
            )
    for logical in configuration.logical_inputs:
        if logical.identifier not in options.published_inputs:
            continue
        for metric in (
            AssuranceMetric.INPUT_AVAILABILITY,
            AssuranceMetric.PRIMARY_UTILISATION,
            AssuranceMetric.FALLBACK_UTILISATION,
            AssuranceMetric.REDUNDANCY_COVERAGE,
        ):
            outputs.append(
                _metric(
                    instance_id,
                    Component.HEALTH_MONITOR,
                    metric,
                    f"{logical.display_name} {metric.value.replace('_', ' ')} today",
                    scope=logical.identifier,
                    logical_id=logical.identifier,
                )
            )
    if options.publish_incidents and (sources or configuration.logical_inputs):
        for metric in (
            AssuranceMetric.ACTIVE_INCIDENTS,
            AssuranceMetric.CRITICAL_INCIDENTS,
            AssuranceMetric.ATTENTION_REQUIRED,
        ):
            outputs.append(
                _metric(
                    instance_id,
                    Component.INCIDENT_MANAGER,
                    metric,
                    metric.value.replace("_", " ").capitalize(),
                )
            )
    return tuple(outputs)


def project_assurance(
    output: AssuranceOutput,
    assurance: Assurance,
    at: datetime,
    local_zone: tzinfo,
) -> PublishedState:
    """Project a metric to read-only native state and stable ownership attributes."""
    metric = output.metric
    value: ScalarValue | datetime | None
    if output.source_mapping_id is not None:
        key = output.source_mapping_id
        identity = assurance.identities[key]
        if metric is AssuranceMetric.DELIVERY:
            assert output.period is not None
            value = assurance.reliability.summary(
                identity.history_key, output.period, at, local_zone
            ).delivery.percent
        elif metric is AssuranceMetric.SOURCE_AVAILABILITY:
            value = assurance.health.source_availability(
                identity, Period.TODAY, at, local_zone
            ).percent
        elif metric is AssuranceMetric.LAST_OBSERVATION:
            value = assurance.last_successful_observation(key)
        else:
            state = assurance.current_health(key)
            value = state.value if state is not HealthState.UNKNOWN else None
    elif output.logical_id is not None:
        summary = assurance.health.summary(
            output.logical_id, "publication", Period.TODAY, at, local_zone
        )
        selected = {
            AssuranceMetric.INPUT_AVAILABILITY: summary.availability,
            AssuranceMetric.PRIMARY_UTILISATION: summary.primary_utilisation,
            AssuranceMetric.FALLBACK_UTILISATION: summary.fallback_utilisation,
            AssuranceMetric.REDUNDANCY_COVERAGE: summary.redundancy_coverage,
        }
        value = selected[metric].percent
    else:
        incidents = assurance.incidents.active()
        # A correlated parent represents its children in entity counts.
        visible = [item for item in incidents if item.data["parent_id"] is None]
        if metric is AssuranceMetric.CRITICAL_INCIDENTS:
            value = sum(item.data["severity"] == Severity.CRITICAL for item in visible)
        elif metric is AssuranceMetric.ATTENTION_REQUIRED:
            value = any(
                not item.data["ack"] and item.data["severity"] != Severity.INFO for item in visible
            )
        else:
            value = len(visible)
    return PublishedState(value is not None, value, output.descriptor.ownership_attributes)
