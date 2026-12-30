"""Read-only versioned observations for separate, trusted local applications."""

from dataclasses import dataclass
from datetime import datetime

from .contracts import DataType, ScalarValue
from .rules import eligible_value
from .source_manager import ResolvedInput

CONSUMER_API_VERSION = 1
MAX_CONSUMER_INPUTS = 128


@dataclass(frozen=True, slots=True)
class ConsumerContract:
    identifier: str
    data_type: DataType
    unit: str | None


@dataclass(frozen=True, slots=True)
class ConsumerReading:
    contract: ConsumerContract
    value: ScalarValue | None
    selected_source: str | None
    source_entity: str | None
    source_integration: str | None
    quality: str
    reason: str
    provenance: str | None
    observed_at: datetime | None
    received_at: datetime | None
    valid_until: datetime | None

    def eligible_at(self, at: datetime) -> ScalarValue | None:
        """Consumers cannot reuse a formerly eligible observation after expiry."""
        if (
            self.value is None
            or self.observed_at is None
            or self.received_at is None
            or self.valid_until is None
            or not self.observed_at <= at < self.valid_until
            or self.received_at > at
        ):
            return None
        return self.value


@dataclass(frozen=True, slots=True)
class ConsumerSnapshot:
    api_version: int
    entry_id: str
    configuration_revision: str
    captured_at: datetime
    readings: tuple[ConsumerReading, ...]

    def reading(self, logical_id: str) -> ConsumerReading:
        for reading in self.readings:
            if reading.contract.identifier == logical_id:
                return reading
        raise KeyError(logical_id)


def project_consumer_reading(value: ResolvedInput, at: datetime) -> ConsumerReading:
    """Project only the existing engine's eligible value and its exact evidence."""
    o = value.observation
    return ConsumerReading(
        ConsumerContract(value.logical_input_id, value.data_type, value.unit),
        eligible_value(value, at),
        value.selected_source_id,
        o.source_entity_id if o else None,
        o.source_integration if o else None,
        value.quality.value,
        value.reason.value,
        o.provenance.value if o else None,
        o.effective_timestamp if o else None,
        o.received_at if o else None,
        value.valid_until,
    )
