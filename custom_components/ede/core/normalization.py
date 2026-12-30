"""Validate provider reports and convert compatible scalar units."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite

from .contracts import DataType, LogicalInputContract, ScalarValue, SourceMapping
from .errors import ContractError
from .observation import (
    Observation,
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
    require_aware,
)

# (dimension, scale, origin) into a common reference unit.
_UNITS = {
    "°C": ("temperature", 1.0, 0.0),
    "°F": ("temperature", 5 / 9, 32.0),
    "K": ("temperature", 1.0, 273.15),
    "mW": ("power", 0.001, 0.0),
    "W": ("power", 1.0, 0.0),
    "kW": ("power", 1000.0, 0.0),
    "MW": ("power", 1_000_000.0, 0.0),
    "Wh": ("energy", 1.0, 0.0),
    "kWh": ("energy", 1000.0, 0.0),
    "MWh": ("energy", 1_000_000.0, 0.0),
}
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_BOOLEAN = {"on": True, "off": False, "true": True, "false": False}


class ReportIssue(StrEnum):
    CACHED = "cached"
    INVALID_VALUE = "invalid_value"
    UNIT_MISMATCH = "unit_mismatch"
    UNEXPECTED_CATEGORY = "unexpected_category"
    OUT_OF_BOUNDS = "out_of_bounds"
    MISSING_ATTRIBUTES = "missing_attributes"
    INVALID_TRANSFORMATION = "invalid_transformation"
    UNSUPPORTED_CONTRACT = "unsupported_contract"


@dataclass(frozen=True, slots=True)
class SourceReport:
    """Evidence from an adapter. A cache read can never serve as a fresh report."""

    value: object
    unit: str | None
    received_at: datetime
    observed_at: datetime | None = None
    valid_until: datetime | None = None
    status: ObservationStatus = ObservationStatus.AVAILABLE
    provenance: ObservationProvenance = ObservationProvenance.REPORTED
    quality: QualityClassification = QualityClassification.VALID
    confidence: float = 1.0
    cached: bool = False
    boundary_issue: ReportIssue | None = None
    reported_entity_id: str | None = None

    def __post_init__(self) -> None:
        require_aware(self.received_at, "received_at")
        if self.observed_at is not None:
            require_aware(self.observed_at, "observed_at")
            if self.observed_at.astimezone(UTC) > self.received_at.astimezone(UTC):
                raise ContractError("observed_at cannot follow received_at")
        if self.valid_until is not None:
            require_aware(self.valid_until, "valid_until")
            if self.valid_until.astimezone(UTC) < (self.observed_at or self.received_at).astimezone(
                UTC
            ):
                raise ContractError("valid_until cannot precede the evidence")
        if not 0 <= self.confidence <= 1:
            raise ContractError("report confidence must be between 0 and 1")


def compatible_units(source: str | None, target: str | None) -> bool:
    """An identical custom unit is valid; conversion requires a known dimension."""
    if source == target:
        return True
    return (
        source is not None
        and target is not None
        and source in _UNITS
        and target in _UNITS
        and _UNITS[source][0] == _UNITS[target][0]
    )


def _convert(value: float, source: str | None, target: str | None) -> float:
    if source == target:
        return value
    assert source is not None and target is not None  # Checked before converting.
    _, source_scale, source_origin = _UNITS[source]
    _, target_scale, target_origin = _UNITS[target]
    return (value - source_origin) * source_scale / target_scale + target_origin


def _value(
    report: SourceReport, mapping: SourceMapping, contract: LogicalInputContract
) -> tuple[ScalarValue | None, ReportIssue | None]:
    raw = report.value
    if report.unit != mapping.source_unit or not compatible_units(report.unit, contract.unit):
        return None, ReportIssue.UNIT_MISMATCH
    if contract.data_type is DataType.NUMBER:
        if isinstance(raw, bool) or not isinstance(raw, int | float | str):
            return None, ReportIssue.INVALID_VALUE
        if isinstance(raw, str) and not _NUMBER.fullmatch(raw.strip()):
            return None, ReportIssue.INVALID_VALUE
        try:
            value = float(raw)
            if mapping.conversion_multiplier == 1.0 and mapping.conversion_offset == 0.0:
                value = _convert(value, mapping.source_unit, contract.unit)
            else:
                # Explicit v1 coefficients are the complete conversion to the canonical unit.
                value = value * mapping.conversion_multiplier + mapping.conversion_offset
        except OverflowError:
            return None, ReportIssue.INVALID_VALUE
        if not isfinite(value):
            return None, ReportIssue.INVALID_VALUE
        if contract.numeric_bounds is not None and not contract.numeric_bounds.contains(value):
            return None, ReportIssue.OUT_OF_BOUNDS
        return value, None
    if contract.data_type is DataType.BOOLEAN:
        if mapping.categorical_mapping:
            # A reviewed categorical-to-boolean transform is exhaustive, never a truthiness cast.
            if not isinstance(raw, str) or raw.casefold() in {
                "unknown",
                "unavailable",
                "none",
                "null",
            }:
                return None, ReportIssue.INVALID_TRANSFORMATION
            transformed = dict(mapping.categorical_mapping).get(raw)
            if transformed not in {"true", "false"}:
                return None, ReportIssue.INVALID_TRANSFORMATION
            return transformed == "true", None
        if isinstance(raw, bool):
            return raw, None
        if isinstance(raw, str) and raw in _BOOLEAN:
            return _BOOLEAN[raw], None
        return None, ReportIssue.INVALID_VALUE
    if not isinstance(raw, str):
        return None, ReportIssue.INVALID_VALUE
    if contract.data_type is DataType.CATEGORICAL:
        raw = dict(mapping.categorical_mapping).get(raw, raw)
        if raw not in contract.allowed_values:
            return None, ReportIssue.UNEXPECTED_CATEGORY
    return raw, None


def normalize_report(
    report: SourceReport, mapping: SourceMapping, contract: LogicalInputContract
) -> tuple[Observation, ReportIssue | None]:
    """Preserve source evidence while recording validation failures separately."""
    status = report.status
    quality = report.quality
    value = None
    issue = None
    if report.cached:
        status, quality, issue = (
            ObservationStatus.UNAVAILABLE,
            QualityClassification.STALE,
            ReportIssue.CACHED,
        )
    elif report.boundary_issue is not None:
        status, quality, issue = (
            ObservationStatus.UNAVAILABLE,
            QualityClassification.INVALID,
            report.boundary_issue,
        )
    elif status is not ObservationStatus.AVAILABLE:
        quality = QualityClassification.MISSING
    else:
        value, issue = _value(report, mapping, contract)
        if issue is not None:
            status, quality = ObservationStatus.UNAVAILABLE, QualityClassification.INVALID

    return Observation(
        logical_input_id=contract.identifier,
        physical_source_id=mapping.physical_source_id,
        source_integration=mapping.integration_domain,
        source_entity_id=report.reported_entity_id or mapping.entity_id,
        raw_value=report.value if isinstance(report.value, bool | int | float | str) else None,
        normalized_value=value,
        unit=contract.unit,
        observed_at=report.observed_at,
        received_at=report.received_at,
        valid_until=report.valid_until,
        status=status,
        quality=quality,
        provenance=report.provenance,
        evidence_confidence=min(report.confidence, mapping.confidence),
    ), issue
