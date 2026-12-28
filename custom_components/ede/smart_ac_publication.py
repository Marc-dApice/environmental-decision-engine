"""Native read-only range sensors owned by Smart AC's Rule Manager."""

from .core.components import Component
from .core.configuration import EDEConfiguration
from .core.contracts import DataType, LogicalInputContract, PublicationOptions
from .core.domains.smart_ac import DOMAIN, parse_smart_ac
from .core.json_value import thaw_json
from .publication import PublicationDescriptor, PublishedState, describe_input


def describe_smart_ac(
    configuration: EDEConfiguration, instance_id: str
) -> tuple[PublicationDescriptor, ...]:
    domain = next(
        (item for item in configuration.domains if item.identifier == DOMAIN and item.enabled), None
    )
    if domain is None:
        return ()
    policy = parse_smart_ac(thaw_json(domain.settings), configuration.logical_inputs)
    result = []
    for item in policy.zones:
        zone = item.config.zone_id
        name = f"{zone.replace('_', ' ').title()} zone range"
        descriptor = describe_input(
            LogicalInputContract(
                f"smart_ac.range.{zone}",
                name,
                DOMAIN,
                DataType.TEXT,
                measurement_semantics="smart_ac_comfort_target_range",
                measurement_scope=f"smart_ac zone {zone}",
                publication=PublicationOptions(
                    display_name=name, suggested_entity_id=f"sensor.ede_rm_zone_range_{zone}"
                ),
            ),
            instance_id,
            owner=Component.RULE_MANAGER,
        )
        assert descriptor is not None
        result.append(descriptor)
    return tuple(result)


def project_smart_ac(
    descriptor: PublicationDescriptor, result: dict[str, object] | None
) -> PublishedState:
    unavailable = PublishedState(False, None, descriptor.ownership_attributes)
    if result is None or result.get("action_sent") is not False:
        return unavailable
    zones = result.get("zones")
    if not isinstance(zones, list):
        return unavailable
    zone_id = descriptor.logical_input.removeprefix("smart_ac.range.")
    row = next(
        (item for item in zones if isinstance(item, dict) and item.get("zone_id") == zone_id), None
    )
    if row is None:
        return unavailable
    low, high = row.get("lower"), row.get("upper")
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
        return unavailable
    arbitration = row.get("arbitration")
    attrs = (
        *descriptor.ownership_attributes,
        ("lower_c", float(low)),
        ("upper_c", float(high)),
        ("target_c", row.get("target")),
        ("requested_offset_c", row.get("requested_offset")),
        ("effective_offset_c", row.get("effective_offset")),
        ("selectable_min_c", row.get("selectable_min")),
        ("selectable_max_c", row.get("selectable_max")),
        ("priority", row.get("rank")),
        ("offset_reason", row.get("offset_reason")),
        (
            "shadow_recommendation",
            arbitration.get("outcome") if isinstance(arbitration, dict) else None,
        ),
        ("reset_requested", row.get("reset_requested")),
        ("action_sent", False),
    )
    return PublishedState(True, f"{low:g}°C to {high:g}°C", attrs)
