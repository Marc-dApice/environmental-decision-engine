"""Typed logical-input and source-mapping contracts."""

from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from math import isfinite

from .errors import ContractError
from .identifiers import (
    validate_domain,
    validate_dotted_identifier,
    validate_entity_id,
    validate_logical_identifier,
)

ScalarValue = bool | int | float | str


class DataType(StrEnum):
    """Portable logical value types."""

    BOOLEAN = "boolean"
    CATEGORICAL = "categorical"
    NUMBER = "number"
    TEXT = "text"


class MissingDataPolicy(StrEnum):
    """Required behaviour when no suitable observation exists."""

    NO_RECOMMENDATION = "no_recommendation"
    USE_LAST_KNOWN = "use_last_known"
    SAFE_OFF = "safe_off"
    FAIL_CLOSED = "fail_closed"


class ExpectedUpdateBehavior(StrEnum):
    """Evidence model for expected source updates."""

    POLLING = "polling"
    PUSH_WITH_HEARTBEAT = "push_with_heartbeat"
    EVENT_DRIVEN = "event_driven"
    ON_DEMAND = "on_demand"


class Criticality(StrEnum):
    """Impact of a missing or invalid logical input."""

    ADVISORY = "advisory"
    IMPORTANT = "important"
    CRITICAL = "critical"


class SourceSelectionPolicy(StrEnum):
    """How eligible sources are selected for a logical input."""

    HIGHEST_PRIORITY_ELIGIBLE = "highest_priority_eligible"


@dataclass(frozen=True, slots=True)
class NumericBounds:
    """Inclusive numeric contract bounds."""

    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        for name, value in (("minimum", self.minimum), ("maximum", self.maximum)):
            if value is not None and not isfinite(value):
                raise ContractError(f"numeric {name} must be finite")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ContractError("numeric minimum cannot exceed maximum")

    def contains(self, value: int | float) -> bool:
        """Return whether a non-boolean numeric value satisfies these bounds."""
        if isinstance(value, bool) or not isfinite(float(value)):
            return False
        if self.minimum is not None and value < self.minimum:
            return False
        return self.maximum is None or value <= self.maximum


@dataclass(frozen=True, slots=True)
class LogicalInputContract:
    """Stable semantic contract consumed by rules and domain modules."""

    identifier: str
    display_name: str
    domain: str
    data_type: DataType
    unit: str | None = None
    measurement_semantics: str = ""
    allowed_values: frozenset[str] = field(default_factory=frozenset)
    numeric_bounds: NumericBounds | None = None
    freshness: timedelta = timedelta(minutes=5)
    missing_data_policy: MissingDataPolicy = MissingDataPolicy.NO_RECOMMENDATION
    expected_update_behavior: ExpectedUpdateBehavior = ExpectedUpdateBehavior.EVENT_DRIVEN
    criticality: Criticality = Criticality.ADVISORY
    source_selection_policy: SourceSelectionPolicy = SourceSelectionPolicy.HIGHEST_PRIORITY_ELIGIBLE
    dependent_rules: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        validate_logical_identifier(self.identifier, self.domain)
        if not self.display_name.strip():
            raise ContractError("display_name cannot be blank")
        if not self.measurement_semantics.strip():
            raise ContractError("measurement_semantics cannot be blank")
        if self.freshness <= timedelta(0):
            raise ContractError("freshness must be positive")
        for rule_id in self.dependent_rules:
            validate_dotted_identifier(rule_id, field="dependent rule identifier")

        if self.data_type is DataType.NUMBER:
            if self.allowed_values:
                raise ContractError("numeric inputs cannot define categorical allowed_values")
        elif self.numeric_bounds is not None:
            raise ContractError("numeric_bounds are only valid for numeric inputs")

        if self.data_type is DataType.CATEGORICAL and not self.allowed_values:
            raise ContractError("categorical inputs require at least one allowed value")
        if self.data_type is not DataType.CATEGORICAL and self.allowed_values:
            raise ContractError("allowed_values are only valid for categorical inputs")


@dataclass(frozen=True, slots=True)
class SourceMapping:
    """Versioned mapping from a physical source to one logical input."""

    identifier: str
    logical_input_id: str
    physical_source_id: str
    integration_domain: str
    entity_id: str
    data_type: DataType
    source_unit: str | None
    measurement_boundary: str
    priority: int = 100
    enabled: bool = True
    expected_update_interval: timedelta | None = None
    freshness: timedelta = timedelta(minutes=5)
    conversion_multiplier: float = 1.0
    conversion_offset: float = 0.0
    confidence: float = 1.0
    recovery_observations: int = 3
    failover_eligible: bool = True
    semantically_verified: bool = False
    consumer_tags: frozenset[str] = field(default_factory=frozenset)
    upstream_dependency_id: str | None = None

    def __post_init__(self) -> None:
        validate_dotted_identifier(self.identifier, field="source mapping identifier")
        validate_dotted_identifier(self.logical_input_id, field="logical input identifier")
        validate_dotted_identifier(self.physical_source_id, field="physical source identifier")
        validate_domain(self.integration_domain, field="integration_domain")
        validate_entity_id(self.entity_id)
        if not self.measurement_boundary.strip():
            raise ContractError("measurement_boundary cannot be blank")
        if self.priority < 0:
            raise ContractError("priority cannot be negative")
        if self.expected_update_interval is not None and self.expected_update_interval <= timedelta(
            0
        ):
            raise ContractError("expected_update_interval must be positive")
        if self.freshness <= timedelta(0):
            raise ContractError("freshness must be positive")
        if not isfinite(self.conversion_multiplier) or self.conversion_multiplier == 0:
            raise ContractError("conversion_multiplier must be finite and non-zero")
        if not isfinite(self.conversion_offset):
            raise ContractError("conversion_offset must be finite")
        if not 0 <= self.confidence <= 1:
            raise ContractError("confidence must be between 0 and 1")
        if self.recovery_observations < 1:
            raise ContractError("recovery_observations must be at least one")
        for tag in self.consumer_tags:
            validate_domain(tag, field="consumer tag")
        if self.upstream_dependency_id is not None:
            validate_dotted_identifier(
                self.upstream_dependency_id, field="upstream dependency identifier"
            )


def value_matches_data_type(value: object, data_type: DataType) -> bool:
    """Return whether a normalized value matches a logical contract data type."""
    if data_type is DataType.BOOLEAN:
        return isinstance(value, bool)
    if data_type is DataType.NUMBER:
        return (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and isfinite(float(value))
        )
    if data_type in (DataType.CATEGORICAL, DataType.TEXT):
        return isinstance(value, str)
    return False
