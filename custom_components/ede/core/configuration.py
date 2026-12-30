"""Versioned EDE configuration loading and semantic validation."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from math import isfinite
from typing import cast

from .assurance_settings import AssuranceSettings
from .calculations import Calculation, calculation_order, parse_calculations
from .contracts import (
    ConflictPolicy,
    Criticality,
    DataType,
    EligibilityProfile,
    ExpectedUpdateBehavior,
    LogicalInputContract,
    MeasurementKind,
    MissingDataPolicy,
    NumericBounds,
    PublicationOptions,
    ScalarValue,
    SourceMapping,
    SourceSelectionPolicy,
)
from .dependencies import validate_feedback
from .domains.smart_ac import DOMAIN as SMART_AC_DOMAIN
from .domains.smart_ac import parse_smart_ac
from .errors import ConfigurationError, ContractError
from .identifiers import validate_domain, validate_entity_id
from .json_value import FrozenJsonArray, FrozenJsonObject, freeze_json, thaw_json
from .normalization import compatible_units
from .registered_inputs import BINDING_FIELDS, expand_registered_inputs
from .rules import Clause, Comparison, Condition, Outcome, ShadowRule, scalar_matches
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
    rules: tuple[ShadowRule, ...] = ()
    calculated_inputs: tuple[Calculation, ...] = ()
    assurance: AssuranceSettings = field(default_factory=AssuranceSettings)
    registered_inputs: FrozenJsonArray | None = field(default=None, compare=False)
    registered_references: tuple[str, ...] = field(default=(), compare=False)

    def to_dict(self) -> dict[str, object]:
        """Preserve explicit input references and the independent input registry on save."""
        result = self.to_runtime_dict()
        if self.registered_inputs is not None:
            result["registered_inputs"] = thaw_json(self.registered_inputs)
            result["source_mappings"] = [
                {
                    **{
                        key: item
                        for key, item in _source_mapping_to_dict(mapping).items()
                        if key not in BINDING_FIELDS
                    },
                    "registered_input_id": reference,
                }
                for mapping, reference in zip(
                    self.source_mappings, self.registered_references, strict=True
                )
            ]
        return result

    def to_runtime_dict(self) -> dict[str, object]:
        """Return the expanded legacy view used by source-observation code."""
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
            "rules": [rule.to_dict() for rule in self.rules],
            **(
                {"calculated_inputs": [item.to_dict() for item in self.calculated_inputs]}
                if self.calculated_inputs
                else {}
            ),
            "assurance": {
                "retention_days": self.assurance.retention_days,
                "max_records": self.assurance.max_records,
                "maximum_gap_seconds": _seconds(self.assurance.maximum_gap),
                "failure_threshold": self.assurance.failure_threshold,
                "published_sources": sorted(self.assurance.published_sources),
                "published_inputs": sorted(self.assurance.published_inputs),
                "publish_incidents": self.assurance.publish_incidents,
            },
        }


def shadow_rule_document(
    current: EDEConfiguration, rule: dict[str, object], *, edit_rule_id: str | None = None
) -> dict[str, object]:
    """Stage an explicit append or replacement without mutating the active revision.

    The caller must validate the complete candidate and bind confirmation to the
    active base revision. An edit can never implicitly create or rename a rule.
    """
    rows = [item.to_dict() for item in current.rules]
    if edit_rule_id is None:
        rows.append(rule)
    else:
        if rule.get("id") != edit_rule_id:
            raise ConfigurationError("$.rules", "An existing rule ID cannot be changed")
        for index, existing in enumerate(current.rules):
            if existing.identifier == edit_rule_id:
                rows[index] = rule
                break
        else:
            raise ConfigurationError("$.rules", "The rule to edit no longer exists")
    result = current.to_dict()
    result["rules"] = rows
    return result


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
    try:
        result = float(value)
    except OverflowError as err:
        raise ConfigurationError(path, "must be finite") from err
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
    try:
        duration = timedelta(seconds=seconds)
    except OverflowError as err:
        raise ConfigurationError(path, "duration exceeds supported range") from err
    if duration == timedelta(0):
        raise ConfigurationError(path, "duration must be at least one microsecond")
    return duration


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


def _parse_publication(value: object, path: str) -> PublicationOptions:
    item = _object(value, path)
    _strict_keys(
        item,
        {
            "enabled",
            "display_name",
            "suggested_entity_id",
            "platform",
            "device_class",
            "state_class",
            "suggested_display_precision",
            "diagnostics",
            "profile",
        },
        path,
    )
    profile_path = f"{path}.profile"
    profile = _object(item.get("profile", {}), profile_path)
    _strict_keys(
        profile,
        {
            "maximum_age_seconds",
            "required_tag",
            "minimum_confidence",
            "allow_degraded",
            "require_independent_fallback",
        },
        profile_path,
    )
    suggestion = _optional_string(item.get("suggested_entity_id"), f"{path}.suggested_entity_id")
    precision = item.get("suggested_display_precision")
    if precision is not None:
        precision = _integer(precision, f"{path}.suggested_display_precision")
        if not 0 <= precision <= 9:
            raise ConfigurationError(f"{path}.suggested_display_precision", "must be in 0..9")
    if suggestion is not None:
        validate_entity_id(suggestion)
    return PublicationOptions(
        enabled=_boolean(item.get("enabled", True), f"{path}.enabled"),
        display_name=_optional_string(item.get("display_name"), f"{path}.display_name"),
        suggested_entity_id=suggestion,
        platform=_optional_string(item.get("platform"), f"{path}.platform"),
        device_class=_optional_string(item.get("device_class"), f"{path}.device_class"),
        state_class=_optional_string(item.get("state_class"), f"{path}.state_class"),
        suggested_display_precision=precision,
        diagnostics=_boolean(item.get("diagnostics", True), f"{path}.diagnostics"),
        profile=EligibilityProfile(
            "publication",
            maximum_age=_optional_duration(
                profile.get("maximum_age_seconds"), f"{profile_path}.maximum_age_seconds"
            ),
            required_tag=_optional_string(
                profile.get("required_tag"), f"{profile_path}.required_tag"
            ),
            minimum_confidence=_number(
                profile.get("minimum_confidence", 0), f"{profile_path}.minimum_confidence"
            ),
            allow_degraded=_boolean(
                profile.get("allow_degraded", False), f"{profile_path}.allow_degraded"
            ),
            require_independent_fallback=_boolean(
                profile.get("require_independent_fallback", False),
                f"{profile_path}.require_independent_fallback",
            ),
        ),
    )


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
        "measurement_kind",
        "measurement_scope",
        "conflict_policy",
        "conflict_tolerance",
        "publication",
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
            measurement_kind=_enum(
                item.get("measurement_kind", "unspecified"),
                MeasurementKind,
                f"{path}.measurement_kind",
            ),
            measurement_scope=_optional_string(
                item.get("measurement_scope"), f"{path}.measurement_scope"
            ),
            conflict_policy=_enum(
                item.get("conflict_policy", "prefer_priority"),
                ConflictPolicy,
                f"{path}.conflict_policy",
            ),
            conflict_tolerance=_number(
                item.get("conflict_tolerance", 0), f"{path}.conflict_tolerance"
            ),
            publication=_parse_publication(item.get("publication", {}), f"{path}.publication"),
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
        "categorical_mapping",
        "depends_on_entities",
        "entity_attribute",
        "timestamp_attribute",
        "registry_id",
    }
    _strict_keys(item, allowed, path)
    categories = _object(item.get("categorical_mapping", {}), f"{path}.categorical_mapping")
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
            categorical_mapping=tuple(
                (key, _string(categories[key], f"{path}.categorical_mapping"))
                for key in sorted(categories)
            ),
            depends_on_entities=_string_set(
                item.get("depends_on_entities", []), f"{path}.depends_on_entities"
            ),
            entity_attribute=_optional_string(
                item.get("entity_attribute"), f"{path}.entity_attribute"
            ),
            timestamp_attribute=_optional_string(
                item.get("timestamp_attribute"), f"{path}.timestamp_attribute"
            ),
            registry_id=_optional_string(item.get("registry_id"), f"{path}.registry_id"),
        )
    except ContractError as err:
        raise ConfigurationError(path, str(err)) from err


def _duplicates(values: list[str]) -> list[str]:
    return sorted(value for value, count in Counter(values).items() if count > 1)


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
        if logical_input.domain != "custom" and logical_input.domain not in known_domains:
            raise ConfigurationError(
                f"$.logical_inputs[{index}].domain", "references an unconfigured domain"
            )

    boundaries = {
        item.identifier: item.measurement_scope
        for item in configuration.logical_inputs
        if item.measurement_scope is not None
    }
    physical_inputs: set[tuple[str, str]] = set()
    entity_inputs: set[tuple[str, str]] = set()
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
        if mapping.categorical_mapping:
            if contract.data_type is DataType.BOOLEAN:
                if any(
                    not key.strip()
                    or key.casefold() in {"unknown", "unavailable", "none", "null"}
                    or value not in {"true", "false"}
                    for key, value in mapping.categorical_mapping
                ):
                    raise ConfigurationError(
                        f"{path}.categorical_mapping",
                        "boolean transforms require known tokens and true/false outputs",
                    )
            elif contract.data_type is not DataType.CATEGORICAL or any(
                value not in contract.allowed_values for _, value in mapping.categorical_mapping
            ):
                raise ConfigurationError(
                    f"{path}.categorical_mapping", "must map to a declared category"
                )
        if not mapping.enabled:
            continue
        if not compatible_units(mapping.source_unit, contract.unit):
            raise ConfigurationError(f"{path}.source_unit", "incompatible canonical unit")
        if (
            boundaries.setdefault(contract.identifier, mapping.measurement_boundary)
            != mapping.measurement_boundary
        ):
            raise ConfigurationError(
                f"{path}.measurement_boundary", "incompatible measurement boundary"
            )
        for field_name, value, keys in (
            ("physical_source_id", mapping.physical_source_id, physical_inputs),
            ("entity_id", mapping.entity_id, entity_inputs),
        ):
            key = (contract.identifier, value)
            if key in keys:
                raise ConfigurationError(
                    f"{path}.{field_name}", "duplicate source for logical input"
                )
            keys.add(key)

    suggestions = [
        (item.publication.suggested_entity_id, item.identifier)
        for item in configuration.logical_inputs
        if item.publication.enabled and item.publication.suggested_entity_id is not None
    ]
    if _duplicates([entity for entity, _ in suggestions]):
        raise ConfigurationError("$.logical_inputs", "duplicate suggested publication entity ID")
    try:
        validate_feedback(configuration.source_mappings, dict(suggestions))
    except ContractError as err:
        raise ConfigurationError("$.source_mappings", str(err)) from err


def measurement_scopes(configuration: EDEConfiguration) -> dict[str, str]:
    """Get the explicit scope, or infer one from compatible enabled mappings."""
    scopes = {
        item.logical_input_id: item.measurement_boundary
        for item in configuration.source_mappings
        if item.enabled
    }
    scopes.update(
        {
            item.identifier: item.measurement_scope
            for item in configuration.logical_inputs
            if item.measurement_scope is not None
        }
    )
    return scopes


def _validate_replacement(current: EDEConfiguration, previous: EDEConfiguration) -> None:
    old_inputs = {item.identifier: item for item in previous.logical_inputs}
    old_scopes = measurement_scopes(previous)
    scopes = measurement_scopes(current)
    for index, item in enumerate(current.logical_inputs):
        old = old_inputs.get(item.identifier)
        if old is None:
            continue
        old_scope, scope = old_scopes.get(item.identifier), scopes.get(item.identifier)
        if (
            item.data_type is not old.data_type
            or item.unit != old.unit
            or item.measurement_kind is not old.measurement_kind
            or item.measurement_semantics != old.measurement_semantics
            or (old_scope is not None and scope is not None and scope != old_scope)
        ):
            raise ConfigurationError(
                f"$.logical_inputs[{index}]",
                "incompatible logical input or measurement boundary requires migration "
                "or a new logical ID",
            )


def _assurance(value: object) -> AssuranceSettings:
    path = "$.assurance"
    item = _object(value, path)
    _strict_keys(
        item,
        {
            "retention_days",
            "max_records",
            "maximum_gap_seconds",
            "failure_threshold",
            "published_sources",
            "published_inputs",
            "publish_incidents",
        },
        path,
    )
    retention = _integer(item.get("retention_days", 90), f"{path}.retention_days")
    capacity = _integer(item.get("max_records", 500_000), f"{path}.max_records")
    threshold = _integer(item.get("failure_threshold", 3), f"{path}.failure_threshold")
    if not 1 <= retention <= 366 or not 1 <= capacity <= 2_000_000 or threshold < 1:
        raise ConfigurationError(path, "retention, capacity or failure threshold is out of range")
    return AssuranceSettings(
        retention,
        capacity,
        _duration(item.get("maximum_gap_seconds", 300), f"{path}.maximum_gap_seconds"),
        threshold,
        _string_set(item.get("published_sources", []), f"{path}.published_sources"),
        _string_set(item.get("published_inputs", []), f"{path}.published_inputs"),
        _boolean(item.get("publish_incidents", True), f"{path}.publish_incidents"),
    )


def _parse_rules(
    raw: list[object], inputs: tuple[LogicalInputContract, ...]
) -> tuple[ShadowRule, ...]:
    """Load only finite comparisons against known, typed logical inputs."""
    if len(raw) > 16:
        raise ConfigurationError("$.rules", "at most 16 shadow rules are supported")
    by_id = {item.identifier: item for item in inputs}

    def slug(value: object, path: str) -> str:
        try:
            return validate_domain(_string(value, path))
        except ContractError as err:
            raise ConfigurationError(path, str(err)) from err

    def known(value: object, path: str) -> str:
        identifier = _string(value, path)
        if identifier not in by_id:
            raise ConfigurationError(path, "unknown logical input")
        return identifier

    def array(value: object, path: str, maximum: int) -> list[object]:
        items = _list(value, path)
        if not 1 <= len(items) <= maximum:
            raise ConfigurationError(path, f"must contain between 1 and {maximum} items")
        return items

    def parse_condition(value: object, path: str) -> Condition:
        check = _object(value, path)
        _strict_keys(check, {"input", "op", "value"}, path)
        key = known(_required(check, "input", path), f"{path}.input")
        raw_value = _required(check, "value", path)
        kind = by_id[key].data_type
        if not scalar_matches(raw_value, kind):
            raise ConfigurationError(f"{path}.value", f"must be a finite {kind.value} value")
        try:
            operator = Comparison(_string(_required(check, "op", path), f"{path}.op"))
        except (ValueError, TypeError) as err:
            raise ConfigurationError(f"{path}.op", "unsupported comparison") from err
        if operator not in (Comparison.EQ, Comparison.NE) and kind != DataType.NUMBER:
            raise ConfigurationError(f"{path}.op", "ordered comparison requires numeric input")
        if kind == DataType.CATEGORICAL and raw_value not in by_id[key].allowed_values:
            raise ConfigurationError(f"{path}.value", "unknown categorical value")
        return Condition(key, operator, cast(ScalarValue, raw_value), kind)

    rules: list[ShadowRule] = []
    for index, raw_rule in enumerate(raw):
        path = f"$.rules[{index}]"
        rule = _object(raw_rule, path)
        _strict_keys(rule, {"id", "mode", "output", "required_inputs", "clauses", "priority"}, path)
        priority = _integer(rule.get("priority", 100), f"{path}.priority")
        if not 1 <= priority <= 1000:
            raise ConfigurationError(f"{path}.priority", "must be between 1 and 1000")
        identifier = slug(_required(rule, "id", path), f"{path}.id")
        if _required(rule, "mode", path) != "shadow":
            raise ConfigurationError(f"{path}.mode", "only explicit shadow mode is supported")
        output = known(_required(rule, "output", path), f"{path}.output")
        if not by_id[output].publication.enabled:
            raise ConfigurationError(f"{path}.output", "output must be published")
        required = tuple(
            known(key, f"{path}.required_inputs[{ri}]")
            for ri, key in enumerate(
                array(_required(rule, "required_inputs", path), f"{path}.required_inputs", 16)
            )
        )
        if _duplicates(list(required)):
            raise ConfigurationError(f"{path}.required_inputs", "duplicate required input")
        clauses: list[Clause] = []
        for ci, raw_clause in enumerate(
            array(_required(rule, "clauses", path), f"{path}.clauses", 16)
        ):
            cp = f"{path}.clauses[{ci}]"
            clause = _object(raw_clause, cp)
            _strict_keys(clause, {"id", "outcome", "when"}, cp)
            try:
                outcome = Outcome(_string(_required(clause, "outcome", cp), f"{cp}.outcome"))
            except (ValueError, TypeError) as err:
                raise ConfigurationError(f"{cp}.outcome", "unsupported shadow outcome") from err
            clauses.append(
                Clause(
                    slug(_required(clause, "id", cp), f"{cp}.id"),
                    outcome,
                    tuple(
                        parse_condition(check, f"{cp}.when[{wi}]")
                        for wi, check in enumerate(
                            array(_required(clause, "when", cp), f"{cp}.when", 8)
                        )
                    ),
                )
            )
        if _duplicates([clause.identifier for clause in clauses]):
            raise ConfigurationError(f"{path}.clauses", "duplicate clause identifier")
        rules.append(
            ShadowRule(identifier, output, tuple(sorted(required)), tuple(clauses), priority)
        )
    if _duplicates([rule.identifier for rule in rules]):
        raise ConfigurationError("$.rules", "duplicate rule identifier")
    return tuple(rules)


def load_configuration(
    value: object, *, previous: EDEConfiguration | None = None
) -> EDEConfiguration:
    """Validate an untrusted configuration without activating it."""
    original = _object(value, "$")
    root = expand_registered_inputs(original)
    registered_inputs = (
        freeze_json(original["registered_inputs"]) if "registered_inputs" in original else None
    )
    references: tuple[str, ...] = ()
    if isinstance(registered_inputs, FrozenJsonArray):
        references = tuple(
            _string(_object(item, "$.source_mappings")["registered_input_id"], "$.source_mappings")
            for item in _list(original.get("source_mappings", []), "$.source_mappings")
        )
    _strict_keys(
        root,
        {
            "schema_version",
            "revision",
            "domains",
            "logical_inputs",
            "source_mappings",
            "rules",
            "assurance",
            "calculated_inputs",
        },
        "$",
    )
    schema_version = _integer(_required(root, "schema_version", "$"), "$.schema_version")
    if schema_version != CONFIGURATION_SCHEMA_VERSION:
        raise ConfigurationError(
            "$.schema_version",
            f"unsupported version {schema_version}; expected {CONFIGURATION_SCHEMA_VERSION}",
        )
    logical_inputs = tuple(
        _parse_logical_input(item, f"$.logical_inputs[{index}]")
        for index, item in enumerate(_list(root.get("logical_inputs", []), "$.logical_inputs"))
    )
    rules = _parse_rules(_list(root.get("rules", []), "$.rules"), logical_inputs)
    configuration = EDEConfiguration(
        schema_version=schema_version,
        revision=_string(_required(root, "revision", "$"), "$.revision"),
        domains=tuple(
            _parse_domain(item, f"$.domains[{index}]")
            for index, item in enumerate(_list(root.get("domains", []), "$.domains"))
        ),
        logical_inputs=logical_inputs,
        rules=rules,
        calculated_inputs=parse_calculations(root.get("calculated_inputs", [])),
        source_mappings=tuple(
            _parse_source_mapping(item, f"$.source_mappings[{index}]")
            for index, item in enumerate(
                _list(root.get("source_mappings", []), "$.source_mappings")
            )
        ),
        assurance=_assurance(root.get("assurance", {})),
        registered_inputs=registered_inputs
        if isinstance(registered_inputs, FrozenJsonArray)
        else None,
        registered_references=references,
    )
    _validate_semantics(configuration)
    for domain in configuration.domains:
        if domain.identifier == SMART_AC_DOMAIN and domain.enabled:
            parse_smart_ac(thaw_json(domain.settings), configuration.logical_inputs)
    calculation_order(
        configuration.logical_inputs, configuration.source_mappings, configuration.calculated_inputs
    )
    if (
        any(
            mapping.integration_domain == "ede_peer" or mapping.entity_id.startswith("ede_peer.")
            for mapping in configuration.source_mappings
        )
        and registered_inputs is None
    ):
        raise ConfigurationError(
            "$.source_mappings", "peer mappings require a registered peer input"
        )
    recipes = {item.identifier: item for item in configuration.calculated_inputs}
    for row in _list(original.get("registered_inputs", []), "$.registered_inputs"):
        reading = _object(row, "$.registered_inputs")
        entity = reading.get("entity_id")
        if reading.get("integration_domain") == "calculated" or (
            isinstance(entity, str) and entity.startswith("calculated.")
        ):
            recipe = recipes.get(entity) if isinstance(entity, str) else None
            if (
                recipe is None
                or reading.get("integration_domain") != "calculated"
                or reading.get("data_type") != "number"
                or reading.get("source_unit") != recipe.result_contract[1]
                or any(
                    reading.get(field) is not None
                    for field in ("registry_id", "entity_attribute", "timestamp_attribute")
                )
            ):
                raise ConfigurationError("$.registered_inputs", "invalid calculation registration")
    if configuration.assurance.published_inputs - {
        item.identifier for item in configuration.logical_inputs
    }:
        raise ConfigurationError(
            "$.assurance.published_inputs", "contains an unknown logical input"
        )
    if configuration.assurance.published_sources - {
        item.physical_source_id for item in configuration.source_mappings
    }:
        raise ConfigurationError(
            "$.assurance.published_sources", "contains an unknown physical source"
        )
    if previous is not None:
        _validate_replacement(configuration, previous)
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
        "measurement_kind": value.measurement_kind.value,
        "measurement_scope": value.measurement_scope,
        "conflict_policy": value.conflict_policy.value,
        "conflict_tolerance": value.conflict_tolerance,
        "publication": _publication_to_dict(value.publication),
    }


def _publication_to_dict(options: PublicationOptions) -> dict[str, object]:
    profile = options.profile
    return {
        "enabled": options.enabled,
        "display_name": options.display_name,
        "suggested_entity_id": options.suggested_entity_id,
        "platform": options.platform,
        "device_class": options.device_class,
        "state_class": options.state_class,
        "suggested_display_precision": options.suggested_display_precision,
        "diagnostics": options.diagnostics,
        "profile": {
            "maximum_age_seconds": _seconds(profile.maximum_age)
            if profile.maximum_age is not None
            else None,
            "required_tag": profile.required_tag,
            "minimum_confidence": profile.minimum_confidence,
            "allow_degraded": profile.allow_degraded,
            "require_independent_fallback": profile.require_independent_fallback,
        },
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
        "categorical_mapping": dict(value.categorical_mapping),
        "depends_on_entities": sorted(value.depends_on_entities),
        "entity_attribute": value.entity_attribute,
        "timestamp_attribute": value.timestamp_attribute,
        "registry_id": value.registry_id,
    }
