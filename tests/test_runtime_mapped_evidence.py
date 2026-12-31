"""Native runtime worker -> immutable EDE mapped evidence, synthetic HA registry only."""

from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant, State

from custom_components.ede.core.assurance import Assurance
from custom_components.ede.peer_mapped_projection import DirectSource
from custom_components.ede.runtime import EDEEntry, Runtime
from tests.unit.test_mapped_exchange import LOGICAL, MAPPING, A, config, t


def test_native_batch_uses_accepted_report_and_event_registry_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = config(timestamp_attribute="observed_at")
    entity_id = "sensor.synthetic_test_temperature"
    entry = SimpleNamespace(
        id="reg",
        entity_id=entity_id,
        config_entry_id="cfg",
        device_id="dev",
        platform="test",
        disabled_by=None,
    )
    registry = SimpleNamespace(async_get=lambda _: entry)
    state = State(
        entity_id,
        "20",
        {"unit_of_measurement": "C", "observed_at": t(1).isoformat()},
        last_updated=t(2),
        last_reported=t(2),
    )
    hass = cast(
        HomeAssistant,
        SimpleNamespace(
            config=SimpleNamespace(
                path=lambda *_: str(tmp_path / "synthetic.sqlite3"), time_zone="UTC"
            ),
            states=SimpleNamespace(get=lambda _: state),
        ),
    )
    config_entry = cast(EDEEntry, SimpleNamespace(entry_id="synthetic"))
    monkeypatch.setattr("custom_components.ede.runtime.er.async_get", lambda _: registry)
    monkeypatch.setattr("custom_components.ede.runtime.describe_configuration", lambda *_: ())
    runtime = Runtime(hass, config_entry, document)
    monkeypatch.setattr(runtime, "_wake", Mock())
    runtime._clock = t(0)
    runtime._next_cleanup = t(1000)
    runtime._sources = {entity_id: [MAPPING]}
    direct = DirectSource(MAPPING, "reg", "test", "cfg", "dev")
    with Assurance.open(document, tmp_path / "history.db", t(0)) as monitor:
        runtime._monitor = monitor
        runtime._receive(entity_id, state, t(2))
        runtime._native_snapshot = runtime._take_snapshot(tuple(runtime._reports), t(2), False)[3]
        runtime._reports.clear()
        offers = runtime.mapped_candidates({LOGICAL: direct}, identity=A, now=t(3))
        assert len(offers) == 1
        offer = offers[0].offer
        assert offer.reading.observed_at == t(1)
        assert offer.reading.value == 20
        # The exact registry identity at event time matters, not just the current matching name.
        entry.config_entry_id = "replacement"
        replacement = DirectSource(MAPPING, "reg", "test", "replacement", "dev")
        assert not runtime.mapped_candidates({LOGICAL: direct}, identity=A, now=t(3))
        assert not runtime.mapped_candidates({LOGICAL: replacement}, identity=A, now=t(3))
        entry.config_entry_id = "cfg"
        # A fresh HA poll carrying the same old provider timestamp is rejected by Assurance.
        state = State(
            entity_id,
            "20",
            {"unit_of_measurement": "C", "observed_at": t(1).isoformat()},
            last_updated=t(4),
            last_reported=t(4),
        )
        runtime._receive(entity_id, state, t(4))
        runtime._native_snapshot = runtime._take_snapshot(tuple(runtime._reports), t(4), False)[3]
        runtime._reports.clear()
        assert runtime._report_times[MAPPING] == t(4)
        assert not runtime._native_snapshot
        assert not runtime.mapped_candidates({LOGICAL: direct}, identity=A, now=t(4))
        # A newly measured event can recover, a queue gap must withhold it again.
        state = State(
            entity_id,
            "21",
            {"unit_of_measurement": "C", "observed_at": t(5).isoformat()},
            last_updated=t(6),
            last_reported=t(6),
        )
        runtime._receive(entity_id, state, t(6))
        runtime._native_snapshot = runtime._take_snapshot(tuple(runtime._reports), t(6), False)[3]
        runtime._reports.clear()
        assert runtime.mapped_candidates({LOGICAL: direct}, identity=A, now=t(6))
        # A genuinely received, but delayed event is not made fresh by the
        # current worker clock even when its provider reports a usable value.
        runtime._take_snapshot((), t(8), False)
        delayed = State(
            entity_id,
            "23",
            {"unit_of_measurement": "C", "observed_at": t(7).isoformat()},
            last_updated=t(7),
            last_reported=t(7),
        )
        runtime._receive(entity_id, delayed, t(7))
        runtime._native_snapshot = runtime._take_snapshot(tuple(runtime._reports), t(9), False)[3]
        runtime._reports.clear()
        assert runtime._report_times[MAPPING] == t(7)
        assert monitor.last_successful_observation(MAPPING) == t(5)
        assert monitor.result(LOGICAL).value is None
        assert not runtime.mapped_candidates({LOGICAL: direct}, identity=A, now=t(9))
        # A state whose receipt is absent cannot enter the queue as fresh.
        runtime._receive(entity_id, delayed, None)
        assert not runtime._reports
        runtime._native_snapshot = runtime._take_snapshot((), t(10), True)[3]
        assert not runtime.mapped_candidates({LOGICAL: direct}, identity=A, now=t(10))
    runtime._executor.shutdown(wait=True)
