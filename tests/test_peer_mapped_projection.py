"""Exact registry/report correspondence tests, without household HA interaction."""

from dataclasses import replace
from types import SimpleNamespace
from typing import cast

import pytest
from homeassistant.core import HomeAssistant

from custom_components.ede.core.mapped_exchange import LocalMappedOffer
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.observation import ObservationProvenance
from custom_components.ede.core.source_manager import SourceManager
from custom_components.ede.peer_mapped_projection import (
    AcceptedNativeEvidence,
    DirectSource,
    project_verified_source,
)
from tests.unit.test_mapped_exchange import LOGICAL, MAPPING, A, config, t


def test_native_report_time_not_replaced_by_read_time(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = config()
    raw = SourceReport(
        "20",
        "C",
        t(5),
        valid_until=t(20),
        provenance=ObservationProvenance.REPORTED,
        reported_entity_id="sensor.synthetic_test_temperature",
    )
    manager = SourceManager(doc)
    assert manager.ingest(MAPPING, raw)
    resolved = manager.resolve(LOGICAL, t(5), "publication")
    enrollment = DirectSource(MAPPING, "reg", "test", "config", "device")
    evidence = AcceptedNativeEvidence(MAPPING, raw, t(4), enrollment)
    entry = SimpleNamespace(
        id="reg",
        entity_id="sensor.synthetic_test_temperature",
        platform="test",
        config_entry_id="config",
        device_id="device",
        disabled_by=None,
    )
    state = SimpleNamespace(last_reported=t(4), attributes={"unit_of_measurement": "C"}, state="20")
    registry = SimpleNamespace(async_get=lambda _: entry)
    hass = cast(HomeAssistant, SimpleNamespace(states=SimpleNamespace(get=lambda _: state)))
    monkeypatch.setattr(
        "custom_components.ede.peer_mapped_projection.er.async_get", lambda _: registry
    )

    def run(
        ev: AcceptedNativeEvidence = evidence, direct: DirectSource = enrollment
    ) -> LocalMappedOffer | None:
        return project_verified_source(
            hass,
            doc,
            resolved,
            direct,
            ev,
            direct_platforms=frozenset({"test"}),
            identity=A,
            now=t(6),
        )

    offer = run()
    assert offer is not None
    assert offer.offer.reading.observed_at == t(4)
    assert offer.offer.reading.timestamp_kind == "ha_state_report"
    # A later state read must wait for a new accepted evidence/result pair.
    state.last_reported = t(6)
    assert run() is None
    state.last_reported = t(4)
    state.state = "21"
    assert run() is None
    state.state = "20"
    assert run(replace(evidence, report=replace(raw, value=21))) is None
    assert run(replace(evidence, report=replace(raw, received_at=t(6)))) is None
    entry.platform = "template"
    assert run() is None
    entry.platform = "test"
    assert run(direct=replace(enrollment, config_entry_id="other")) is None
    state.attributes["restored"] = True
    assert run() is None


def test_native_provider_timestamp_remains_authoritative(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = config(timestamp_attribute="observed_at")
    raw = SourceReport(
        "0",
        "C",
        t(5),
        observed_at=t(1),
        valid_until=t(20),
        provenance=ObservationProvenance.MEASURED,
        reported_entity_id="sensor.synthetic_test_temperature",
    )
    manager = SourceManager(doc)
    assert manager.ingest(MAPPING, raw)
    resolved = manager.resolve(LOGICAL, t(5), "publication")
    entry = SimpleNamespace(
        id="reg",
        entity_id="sensor.synthetic_test_temperature",
        platform="test",
        config_entry_id="config",
        device_id="device",
        disabled_by=None,
    )
    state = SimpleNamespace(
        last_reported=t(4),
        attributes={"unit_of_measurement": "C", "observed_at": t(1).isoformat()},
        state="0",
    )
    hass = cast(HomeAssistant, SimpleNamespace(states=SimpleNamespace(get=lambda _: state)))
    monkeypatch.setattr(
        "custom_components.ede.peer_mapped_projection.er.async_get",
        lambda _: SimpleNamespace(async_get=lambda _: entry),
    )
    result = project_verified_source(
        hass,
        doc,
        resolved,
        DirectSource(MAPPING, "reg", "test", "config", "device"),
        AcceptedNativeEvidence(
            MAPPING, raw, t(4), DirectSource(MAPPING, "reg", "test", "config", "device")
        ),
        direct_platforms=frozenset({"test"}),
        identity=A,
        now=t(6),
    )
    assert result is not None and result.offer.reading.value == 0
    assert result.offer.reading.observed_at == t(1)
    assert result.offer.reading.timestamp_kind == "provider_observation"
