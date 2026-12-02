"""Observation contract tests, including unknown/unavailable semantics."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.ede.core.errors import ContractError
from custom_components.ede.core.observation import (
    Observation,
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def _observation(**overrides: object) -> Observation:
    values: dict[str, object] = {
        "logical_input_id": "energy.solar.power",
        "physical_source_id": "synthetic.solar_primary",
        "source_integration": "input_number",
        "source_entity_id": "input_number.synthetic_solar_power",
        "raw_value": 2400,
        "normalized_value": 2400.0,
        "unit": "W",
        "observed_at": NOW,
        "received_at": NOW + timedelta(seconds=1),
        "valid_until": NOW + timedelta(seconds=91),
        "status": ObservationStatus.AVAILABLE,
        "quality": QualityClassification.VERIFIED,
        "provenance": ObservationProvenance.SYNTHETIC,
        "evidence_confidence": 1.0,
    }
    values.update(overrides)
    return Observation(**values)  # type: ignore[arg-type]


def test_zero_and_false_remain_available_values() -> None:
    zero = _observation(raw_value=0, normalized_value=0)
    false = _observation(raw_value=False, normalized_value=False)
    assert zero.status is ObservationStatus.AVAILABLE
    assert zero.normalized_value == 0
    assert false.status is ObservationStatus.AVAILABLE
    assert false.normalized_value is False


@pytest.mark.parametrize("status", [ObservationStatus.UNKNOWN, ObservationStatus.UNAVAILABLE])
def test_absent_states_are_distinct_and_carry_no_normalized_value(
    status: ObservationStatus,
) -> None:
    observation = _observation(
        raw_value=status.value,
        normalized_value=None,
        status=status,
        quality=QualityClassification.MISSING,
    )
    assert observation.status is status
    assert observation.normalized_value is None
    assert not observation.is_fresh(NOW + timedelta(seconds=2), timedelta(minutes=1))


def test_available_observation_requires_value() -> None:
    with pytest.raises(ContractError, match="require a normalized value"):
        _observation(normalized_value=None)


def test_unknown_observation_rejects_value() -> None:
    with pytest.raises(ContractError, match="cannot carry"):
        _observation(status=ObservationStatus.UNKNOWN)


def test_provider_timestamp_drives_consumer_specific_freshness() -> None:
    observation = _observation(valid_until=None)
    assert observation.is_fresh(NOW + timedelta(seconds=30), timedelta(seconds=30))
    assert not observation.is_fresh(NOW + timedelta(seconds=31), timedelta(seconds=30))


def test_valid_until_can_expire_before_maximum_age() -> None:
    observation = _observation(valid_until=NOW + timedelta(seconds=10))
    assert not observation.is_fresh(NOW + timedelta(seconds=11), timedelta(minutes=5))


def test_receipt_time_is_fallback_when_provider_time_is_missing() -> None:
    receipt = NOW + timedelta(seconds=10)
    observation = _observation(observed_at=None, received_at=receipt, valid_until=None)
    assert observation.effective_timestamp == receipt
    assert observation.is_fresh(receipt, timedelta(seconds=1))


def test_naive_timestamps_and_invalid_expiry_are_rejected() -> None:
    with pytest.raises(ContractError, match="timezone-aware"):
        _observation(received_at=datetime(2026, 12, 2, 10, 0))
    with pytest.raises(ContractError, match="cannot precede"):
        _observation(valid_until=NOW - timedelta(seconds=1))


def test_freshness_requires_positive_age_and_aware_clock() -> None:
    observation = _observation()
    with pytest.raises(ContractError, match="positive"):
        observation.is_fresh(NOW, timedelta(0))
    with pytest.raises(ContractError, match="timezone-aware"):
        observation.is_fresh(datetime(2026, 12, 2, 10, 0), timedelta(seconds=1))
