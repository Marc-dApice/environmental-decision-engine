"""Versioned EDE configuration loading and semantic validation."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from math import isfinite

from .contracts import (
    Criticality,
    DataType,
    ExpectedUpdateBehavior,
    LogicalInputContract,
    MissingDataPolicy,
    NumericBounds,
    SourceMapping,
    SourceSelectionPolicy,
)
from .errors import ConfigurationError, ContractError
from .identifiers import validate_domain
from .json_value import FrozenJsonObject, freeze_json, thaw_json
from .version import CONFIGURATION_SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class DomainConfiguration:
    """One configured decision domain and its immutable settings."""

    identifier: str
    enabled: bool
    settings: FrozenJsonObject


@dataclass(frozen=True, slots=True)
class EDEConfiguration:
    """A validated, immutable configuration snapshot."""

    schema_version: int
    revision: str
    domains: tuple[DomainConfiguration, ...]
    logical_inputs: tuple[LogicalInputContract, ...]
    source_mappings: tuple[SourceMapping, ...]
    rules: tuple[FrozenJsonObject, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Return a stable JSON-serializable representation."""
        return {
            "schema_version": self.schema_version,
            "revision": self.revision,
            "domains": [
                {
                    "identifier": domain.identifier,
                    "enabled": domain.enabled,
                    "settings": thaw_json(domain.settings),
                }
                for domain in self.domains
            ],
            "logical_inputs": [_logical_input_to_dict(item) for item in self.logical_inputs],
            "source_mappings": [_source_mapping_to_dict(item) for item in self.source_mappings],
            "rules": [thaw_json(rule) for rule in self.rules],
        }


def _object(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ConfigurationError(path, "must be an object")
    for key in value:
        if not isinstance(key, str):
            raise ConfigurationError(path, "object keys must be strings")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise ConfigurationError(path, "must be an array")
    return value


def _strict_keys(value: Mapping[str, object], allowed: set[str], path: str) -> None:
    extras = sorted(set(value) - allowed)
    if extras:
        raise ConfigurationError(path, f"unknown field(s): {', '.join(extras)}")


def _required(value: Mapping[str, object], key: str, path: str) -> object:
    if key not in value:
        raise ConfigurationError(path, f"missing required field: {key}")
    return value[key]


def _string(value: object, path: str, *, allow_blank: bool = False) -> str:
    if not isinstance(value, str):
        raise ConfigurationError(path, "must be a string")
    if not allow_blank and not value.strip():
        raise ConfigurationError(path, "cannot be blank")
    return value


def _optional_string(value: object, path: str) -> str | None:
    if value is None:
        return None
    return _string(value, path)


def _boolean(value: object, path: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigurationError(path, "must be a boolean")
    return value


def _integer(value: object, path: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigurationError(path, "must be an integer")
    return value


def _number(value: object, path: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ConfigurationError(path, "must be a number")
    result = float(value)
    if not isfinite(result):
        raise ConfigurationError(path, "must be finite")
    return result


def _enum[EnumT: StrEnum](value: object, enum_type: type[EnumT], path: str) -> EnumT:
    raw = _string(value, path)
    try:
        return enum_type(raw)
    except ValueError as err:
        allowed = ", ".join(item.value for item in enum_type)
        raise ConfigurationError(path, f"must be one of: {allowed}") from err


def _string_set(value: object, path: str) -> frozenset[str]:
    items = _list(value, path)
    parsed = [_string(item, f"{path}[{index}]") for index, item in enumerate(items)]
    if len(parsed) != len(set(parsed)):
        raise ConfigurationError(path, "must not contain duplicates")
    return frozenset(parsed)


def _duration(value: object, path: str) -> timedelta:
    seconds = _number(value, path)
    if seconds <= 0:
        raise ConfigurationError(path, "must be greater than zero")
    return timedelta(seconds=seconds)


def _optional_duration(value: object, path: str) -> timedelta | None:
    if value is None:
        return None
    return _duration(value, path)


def _parse_domain(value: object, path: str) -> DomainConfiguration:
    item = _object(value, path)
    _strict_keys(item, {"identifier", "enabled", "settings"}, path)
    identifier = _string(_required(item, "identifier", path), f"{path}.identifier")
    try:
        validate_domain(identifier, field="domain identifier")
    except ContractError as err:
        raise ConfigurationError(f"{path}.identifier", str(err)) from err
    settings = freeze_json(item.get("settings", {}), path=f"{path}.settings")
    if not isinstance(settings, FrozenJsonObject):
        raise ConfigurationError(f"{path}.settings", "must be an object")
    return DomainConfiguration(
        identifier=identifier,
        enabled=_boolean(item.get("enabled", True), f"{path}.enabled"),
        settings=settings,
    )


def _parse_bounds(value: object, path: str) -> NumericBounds | None:
    if value is None:
        return None
    item = _object(value, path)
    _strict_keys(item, {"minimum", "maximum"}, path)
    minimum = _number(item["minimum"], f"{path}.minimum") if "minimum" in item else None
    maximum = _number(item["maximum"], f"{path}.maximum") if "maximum" in item else None
    try:
        return NumericBounds(minimum=minimum, maximum=maximum)
    except ContractError as err:
        raise ConfigurationError(path, str(err)) from err


def _parse_logical_input(value: object, path: str) -> LogicalInputContract:
    item = _object(value, path)
    allowed = {
        "identifier",
        "display_name",
        "domain",
        "data_type",
        "unit",
        "measurement_semantics",
        "allowed_values",
        "numeric_bounds",
        "freshness_seconds",
        "missing_data_policy",
        "expected_update_behavior",
        "criticality",
        "source_selection_policy",
        "dependent_rules",
    }
    _strict_keys(item, allowed, path)
    try:
        return LogicalInputContract(
            identifier=_string(_required(item, "identifier", path), f"{path}.identifier"),
            display_name=_string(_required(item, "display_name", path), f"{path}.display_name"),
            domain=_string(_required(item, "domain", path), f"{path}.domain"),
            data_type=_enum(_required(item, "data_type", path), DataType, f"{path}.data_type"),
            unit=_optional_string(item.get("unit"), f"{path}.unit"),
            measurement_semantics=_string(
                _required(item, "measurement_semantics", path),
                f"{path}.measurement_semantics",
            ),
            allowed_values=_string_set(item.get("allowed_values", []), f"{path}.allowed_values"),
            numeric_bounds=_parse_bounds(item.get("numeric_bounds"), f"{path}.numeric_bounds"),
            freshness=_duration(item.get("freshness_seconds", 300), f"{path}.freshness_seconds"),
            missing_data_policy=_enum(
                item.get("missing_data_policy", MissingDataPolicy.NO_RECOMMENDATION.value),
                MissingDataPolicy,
                f"{path}.missing_data_policy",
            ),
            expected_update_behavior=_enum(
                item.get("expected_update_behavior", ExpectedUpdateBehavior.EVENT_DRIVEN.value),
                ExpectedUpdateBehavior,
                f"{path}.expected_update_behavior",
            ),
            criticality=_enum(
                item.get("criticality", Criticality.ADVISORY.value),
                Criticality,
                f"{path}.criticality",
            ),
            source_selection_policy=_enum(
                item.get(
                    "source_selection_policy",
                    SourceSelectionPolicy.HIGHEST_PRIORITY_ELIGIBLE.value,
                ),
                SourceSelectionPolicy,
                f"{path}.source_selection_policy",
            ),
            dependent_rules=tuple(
                sorted(_string_set(item.get("dependent_rules", []), f"{path}.dependent_rules"))
            ),
        )
    except ContractError as err:
        raise ConfigurationError(path, str(err)) from err


def _parse_source_mapping(value: object, path: str) -> SourceMapping:
    item = _object(value, path)
    allowed = {
        "identifier",
        "logical_input_id",
        "physical_source_id",
        "integration_domain",
        "entity_id",
        "data_type",
        "source_unit",
        "measurement_boundary",
        "priority",
        "enabled",
        "expected_update_interval_seconds",
        "freshness_seconds",
        "conversion_multiplier",
        "conversion_offset",
        "confidence",
        "recovery_observations",
        "failover_eligible",
        "semantically_verified",
        "consumer_tags",
        "upstream_dependency_id",
    }
    _strict_keys(item, allowed, path)
    try:
        return SourceMapping(
            identifier=_string(_required(item, "identifier", path), f"{path}.identifier"),
            logical_input_id=_string(
                _required(item, "logical_input_id", path), f"{path}.logical_input_id"
            ),
            physical_source_id=_string(
                _required(item, "physical_source_id", path), f"{path}.physical_source_id"
            ),
            integration_domain=_string(
                _required(item, "integration_domain", path), f"{path}.integration_domain"
            ),
            entity_id=_string(_required(item, "entity_id", path), f"{path}.entity_id"),
            data_type=_enum(_required(item, "data_type", path), DataType, f"{path}.data_type"),
            source_unit=_optional_string(item.get("source_unit"), f"{path}.source_unit"),
            measurement_boundary=_string(
                _required(item, "measurement_boundary", path),
                f"{path}.measurement_boundary",
            ),
            priority=_integer(item.get("priority", 100), f"{path}.priority"),
            enabled=_boolean(item.get("enabled", True), f"{path}.enabled"),
            expected_update_interval=_optional_duration(
                item.get("expected_update_interval_seconds"),
                f"{path}.expected_update_interval_seconds",
            ),
            freshness=_duration(item.get("freshness_seconds", 300), f"{path}.freshness_seconds"),
            conversion_multiplier=_number(
                item.get("conversion_multiplier", 1), f"{path}.conversion_multiplier"
            ),
            conversion_offset=_number(
                item.get("conversion_offset", 0), f"{path}.conversion_offset"
            ),
            confidence=_number(item.get("confidence", 1), f"{path}.confidence"),
            recovery_observations=_integer(
                item.get("recovery_observations", 3), f"{path}.recovery_observations"
            ),
            failover_eligible=_boolean(
                item.get("failover_eligible", True), f"{path}.failover_eligible"
            ),
            semantically_verified=_boolean(
                item.get("semantically_verified", False), f"{path}.semantically_verified"
            ),
            consumer_tags=_string_set(item.get("consumer_tags", []), f"{path}.consumer_tags"),
            upstream_dependency_id=_optional_string(
                item.get("upstream_dependency_id"), f"{path}.upstream_dependency_id"
            ),
        )
    except ContractError as err:
        raise ConfigurationError(path, str(err)) from err


def _duplicates(values: list[str]) -> list[str]:
    return sorted({value for value in values if values.count(value) > 1})


def _validate_semantics(configuration: EDEConfiguration) -> None:
    domain_ids = [item.identifier for item in configuration.domains]
    logical_ids = [item.identifier for item in configuration.logical_inputs]
    mapping_ids = [item.identifier for item in configuration.source_mappings]
    for path, values in (
        ("$.domains", domain_ids),
        ("$.logical_inputs", logical_ids),
        ("$.source_mappings", mapping_ids),
    ):
        duplicate = _duplicates(values)
        if duplicate:
            raise ConfigurationError(path, f"duplicate identifier(s): {', '.join(duplicate)}")

    known_domains = set(domain_ids)
    input_by_id = {item.identifier: item for item in configuration.logical_inputs}
    for index, logical_input in enumerate(configuration.logical_inputs):
        if logical_input.domain not in known_domains:
            raise ConfigurationError(
                f"$.logical_inputs[{index}].domain", "references an unconfigured domain"
            )

    for index, mapping in enumerate(configuration.source_mappings):
        path = f"$.source_mappings[{index}]"
        contract = input_by_id.get(mapping.logical_input_id)
        if contract is None:
            raise ConfigurationError(f"{path}.logical_input_id", "references an unknown input")
        if mapping.data_type is not contract.data_type:
            raise ConfigurationError(f"{path}.data_type", "does not match the logical input")
        if mapping.enabled and not mapping.semantically_verified:
            raise ConfigurationError(
                f"{path}.semantically_verified",
                "enabled mappings require explicit semantic verification",
            )
        object_id = mapping.entity_id.split(".", 1)[1]
        if mapping.integration_domain == "ede" or object_id.startswith("ede_"):
            raise ConfigurationError(
                f"{path}.entity_id", "EDE outputs cannot be mapped back into EDE inputs"
            )


def load_configuration(value: object) -> EDEConfiguration:
    """Validate an untrusted configuration without activating it."""
    root = _object(value, "$")
    _strict_keys(
        root,
        {"schema_version", "revision", "domains", "logical_inputs", "source_mappings", "rules"},
        "$",
    )
    schema_version = _integer(_required(root, "schema_version", "$"), "$.schema_version")
    if schema_version != CONFIGURATION_SCHEMA_VERSION:
        raise ConfigurationError(
            "$.schema_version",
            f"unsupported version {schema_version}; expected {CONFIGURATION_SCHEMA_VERSION}",
        )
    rules = _list(root.get("rules", []), "$.rules")
    if rules:
        raise ConfigurationError(
            "$.rules", "rule activation is deferred until the Milestone D typed rule contract"
        )
    configuration = EDEConfiguration(
        schema_version=schema_version,
        revision=_string(_required(root, "revision", "$"), "$.revision"),
        domains=tuple(
            _parse_domain(item, f"$.domains[{index}]")
            for index, item in enumerate(_list(root.get("domains", []), "$.domains"))
        ),
        logical_inputs=tuple(
            _parse_logical_input(item, f"$.logical_inputs[{index}]")
            for index, item in enumerate(_list(root.get("logical_inputs", []), "$.logical_inputs"))
        ),
        source_mappings=tuple(
            _parse_source_mapping(item, f"$.source_mappings[{index}]")
            for index, item in enumerate(
                _list(root.get("source_mappings", []), "$.source_mappings")
            )
        ),
    )
    _validate_semantics(configuration)
    return configuration


def _seconds(value: timedelta) -> float:
    return value.total_seconds()


def _logical_input_to_dict(value: LogicalInputContract) -> dict[str, object]:
    bounds: dict[str, float] | None = None
    if value.numeric_bounds is not None:
        bounds = {}
        if value.numeric_bounds.minimum is not None:
            bounds["minimum"] = value.numeric_bounds.minimum
        if value.numeric_bounds.maximum is not None:
            bounds["maximum"] = value.numeric_bounds.maximum
    return {
        "identifier": value.identifier,
        "display_name": value.display_name,
        "domain": value.domain,
        "data_type": value.data_type.value,
        "unit": value.unit,
        "measurement_semantics": value.measurement_semantics,
        "allowed_values": sorted(value.allowed_values),
        "numeric_bounds": bounds,
        "freshness_seconds": _seconds(value.freshness),
        "missing_data_policy": value.missing_data_policy.value,
        "expected_update_behavior": value.expected_update_behavior.value,
        "criticality": value.criticality.value,
        "source_selection_policy": value.source_selection_policy.value,
        "dependent_rules": list(value.dependent_rules),
    }


def _source_mapping_to_dict(value: SourceMapping) -> dict[str, object]:
    return {
        "identifier": value.identifier,
        "logical_input_id": value.logical_input_id,
        "physical_source_id": value.physical_source_id,
        "integration_domain": value.integration_domain,
        "entity_id": value.entity_id,
        "data_type": value.data_type.value,
        "source_unit": value.source_unit,
        "measurement_boundary": value.measurement_boundary,
        "priority": value.priority,
        "enabled": value.enabled,
        "expected_update_interval_seconds": (
            _seconds(value.expected_update_interval)
            if value.expected_update_interval is not None
            else None
        ),
        "freshness_seconds": _seconds(value.freshness),
        "conversion_multiplier": value.conversion_multiplier,
        "conversion_offset": value.conversion_offset,
        "confidence": value.confidence,
        "recovery_observations": value.recovery_observations,
        "failover_eligible": value.failover_eligible,
        "semantically_verified": value.semantically_verified,
        "consumer_tags": sorted(value.consumer_tags),
        "upstream_dependency_id": value.upstream_dependency_id,
    }
