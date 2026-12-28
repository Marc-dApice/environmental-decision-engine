"""Immutable environmental observation snapshots."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from .calculations import CalculationEvidence
from .contracts import ScalarValue
from .errors import ContractError
from .identifiers import validate_dotted_identifier


class ObservationStatus(StrEnum):
    """Availability state independent from the observation value."""

    AVAILABLE = "available"
    UNKNOWN = "unknown"
    UNAVAILABLE = "unavailable"


class QualityClassification(StrEnum):
    """Quality assigned from available evidence."""

    VERIFIED = "verified"
    VALID = "valid"
    DEGRADED = "degraded"
    INVALID = "invalid"
    STALE = "stale"
    MISSING = "missing"
    CONFLICT = "conflict"


class ObservationProvenance(StrEnum):
    """How an observation was produced."""

    MEASURED = "measured"
    REPORTED = "reported"
    CALCULATED = "calculated"
    ESTIMATED = "estimated"
    SYNTHETIC = "synthetic"


def require_aware(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ContractError(f"{field} must be timezone-aware")


@dataclass(frozen=True, slots=True)
class Observation:
    """One source-specific observation; unknown is never represented as a value."""

    logical_input_id: str
    physical_source_id: str
    source_integration: str
    source_entity_id: str
    raw_value: ScalarValue | None
    normalized_value: ScalarValue | None
    unit: str | None
    observed_at: datetime | None
    received_at: datetime
    valid_until: datetime | None
    status: ObservationStatus
    quality: QualityClassification
    provenance: ObservationProvenance
    evidence_confidence: float
    calculation: CalculationEvidence | None = None

    def __post_init__(self) -> None:
        validate_dotted_identifier(self.logical_input_id, field="logical input identifier")
        validate_dotted_identifier(self.physical_source_id, field="physical source identifier")
        require_aware(self.received_at, "received_at")
        if self.observed_at is not None:
            require_aware(self.observed_at, "observed_at")
        if self.valid_until is not None:
            require_aware(self.valid_until, "valid_until")
            if self.valid_until.astimezone(UTC) < self.effective_timestamp.astimezone(UTC):
                raise ContractError("valid_until cannot precede the effective timestamp")
        if not 0 <= self.evidence_confidence <= 1:
            raise ContractError("evidence_confidence must be between 0 and 1")
        if self.status is ObservationStatus.AVAILABLE and self.normalized_value is None:
            raise ContractError("available observations require a normalized value")
        if self.status is not ObservationStatus.AVAILABLE and self.normalized_value is not None:
            raise ContractError("unknown or unavailable observations cannot carry a value")

    @property
    def effective_timestamp(self) -> datetime:
        """Timestamp used for freshness when provider time is unavailable."""
        return self.observed_at or self.received_at

    def is_fresh(self, at: datetime, maximum_age: timedelta) -> bool:
        """Return whether this observation is available and fresh for one consumer."""
        require_aware(at, "at")
        if maximum_age <= timedelta(0):
            raise ContractError("maximum_age must be positive")
        if self.status is not ObservationStatus.AVAILABLE:
            return False
        at = at.astimezone(UTC)
        if self.valid_until is not None and at > self.valid_until.astimezone(UTC):
            return False
        age = at - self.effective_timestamp.astimezone(UTC)
        return timedelta(0) <= age <= maximum_age
