from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from homeassistant.core import State

from custom_components.ede.core.contracts import DataType, SourceMapping
from custom_components.ede.core.observation import ObservationStatus
from custom_components.ede.policy_snapshot import accepts_policy_binding, policy_snapshot


def mapping(**values: Any) -> SourceMapping:
    base: dict[str, Any] = {
        "identifier": "mapping.synthetic_policy",
        "logical_input_id": "custom.policy",
        "physical_source_id": "source.synthetic",
        "integration_domain": "input_number",
        "entity_id": "input_number.synthetic_policy",
        "data_type": DataType.NUMBER,
        "source_unit": "C",
        "measurement_boundary": "synthetic owner configuration",
        "registry_id": "synthetic-id",
        "semantically_verified": True,
        "consumer_tags": frozenset({"owner_policy_snapshot"}),
    }
    return SourceMapping(**{**base, **values})


def registry(platform: str = "input_number", disabled: str | None = None) -> Mock:
    r = Mock()
    r.async_get.return_value = SimpleNamespace(
        platform=platform, domain=platform, disabled_by=disabled
    )
    return r


def test_explicit_pinned_policy_only() -> None:
    assert accepts_policy_binding(registry(), mapping())
    assert not accepts_policy_binding(registry(), mapping(consumer_tags=frozenset()))
    assert not accepts_policy_binding(registry(), mapping(registry_id=None))
    assert not accepts_policy_binding(registry("sensor"), mapping())
    assert not accepts_policy_binding(registry(disabled="user"), mapping())
    assert not accepts_policy_binding(registry("template"), mapping(integration_domain="template"))
    assert not accepts_policy_binding(registry(), mapping(entity_attribute="temperature"))


def test_unknown_and_restored_never_seed() -> None:
    now = datetime.now(UTC)
    m = mapping()
    for state in (
        None,
        State("input_number.synthetic_policy", "unknown"),
        State("input_number.synthetic_policy", "unavailable"),
        State("input_number.synthetic_policy", "22", {"restored": True}),
    ):
        report = policy_snapshot(m, state, now)
        assert report.status is ObservationStatus.UNKNOWN and report.value is None


def test_policy_unit_and_sampling_time() -> None:
    now = datetime.now(UTC)
    m = mapping()
    current = policy_snapshot(m, State("input_number.synthetic_policy", "22"), now)
    assert current.value == "22" and current.unit == "C" and current.received_at == now
    assert current.observed_at is None
    wrong = policy_snapshot(
        m, State("input_number.synthetic_policy", "22", {"unit_of_measurement": "W"}), now
    )
    assert wrong.unit == "W"  # normalization rejects; never hide an explicit unit mismatch
