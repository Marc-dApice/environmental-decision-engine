"""Peer display receipts cannot become decision inputs."""

import asyncio
import socket
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Interface
from json import dumps, loads
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import aiohttp
import pytest
from homeassistant import components
from homeassistant.helpers import entity_registry as er

from custom_components.ede import passive_mqtt_display, peer_lan
from custom_components.ede.core.connections import (
    InputSpec,
    LocalReading,
    SharedReading,
    build_snapshot,
)
from custom_components.ede.core.contracts import DataType, ExpectedUpdateBehavior
from custom_components.ede.core.errors import ContractError
from custom_components.ede.core.observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)
from custom_components.ede.core.peer_display import DisplayReading, decode_display, encode_display
from custom_components.ede.peer_identity import server_certificate
from custom_components.ede.peer_store import PeerStore
from custom_components.ede.peer_transport import PeerTransportError


def source(identity: UUID, name: str = "ede_input.example_zone") -> LocalReading:
    spec = InputSpec(
        name, "Synthetic", DataType.TEXT, None, (), ExpectedUpdateBehavior.ON_DEMAND, None, 120
    )
    return LocalReading(
        identity,
        SharedReading(
            spec,
            datetime.now(UTC) - timedelta(minutes=10),
            ObservationStatus.UNAVAILABLE,
            None,
            QualityClassification.STALE,
            ObservationProvenance.SYNTHETIC,
            "ha_state_report",
            0.0,
        ),
    )


def test_native_mqtt_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    src = source(uuid4())
    spec = src.reading.spec
    registry = MagicMock()
    registry.async_get.return_value = SimpleNamespace(platform="mqtt")
    monkeypatch.setattr(er, "async_get", lambda hass: registry)
    callbacks: dict[str, Callable[[Any], None]] = {}
    disconnected: list[str] = []

    async def sub(hass: Any, topic: str, callback: Callable[[Any], None]) -> Callable[[], None]:
        callbacks[topic] = callback
        return lambda: disconnected.append(topic)

    def conn(hass: Any, callback: Callable[[Any], None]) -> Callable[[], None]:
        callbacks["connection"] = callback
        return lambda: disconnected.append("connection")

    mqtt = SimpleNamespace(
        async_subscribe=sub, async_subscribe_connection_status=conn, is_connected=lambda hass: True
    )
    monkeypatch.setattr(components, "mqtt", mqtt, raising=False)
    row = {
        "input_id": spec.input_id,
        "registry_id": "synthetic",
        "spec_revision": spec.revision,
        "topic": "unit/zone3",
        "kind": "zone",
    }

    async def run() -> None:
        adapter = passive_mqtt_display.PassiveMQTTDisplay(MagicMock())
        with pytest.raises(ContractError):
            await adapter.start([dict(row, topic="unit/#")], (src,), {spec.input_id: "synthetic"})
        with pytest.raises(ContractError):
            await adapter.start([row], (src,), {spec.input_id: "different"})
        await adapter.start([row], (src,), {spec.input_id: "synthetic"})

        def message(payload: str = "ON", retain: bool = False, topic: str = "unit/zone3") -> None:
            callbacks["unit/zone3"](
                SimpleNamespace(topic=topic, payload=payload, retain=retain, timestamp=monotonic())
            )

        message(retain=True)
        assert not adapter.snapshot()
        message(topic="unit/zone2")
        assert not adapter.snapshot()
        message()
        first = adapter.snapshot()[0]
        assert first.value == "ON" and first.connected
        await asyncio.sleep(0.01)
        message()
        second = adapter.snapshot()[0]
        assert second.mqtt_received_at > first.mqtt_received_at
        assert second.present(datetime.now(UTC))["decision_eligible"] is False
        assert second.present(datetime.now(UTC) + timedelta(seconds=121))["last_known"] == "ON"
        callbacks["connection"](False)
        assert not adapter.snapshot()[0].connected
        callbacks["connection"](True)
        message(retain=True)
        assert not adapter.snapshot()[0].connected
        message(payload="OFF")
        assert adapter.snapshot()[0].connected
        message(payload="invalid")
        assert not adapter.snapshot()[0].connected
        adapter.stop()
        assert not adapter.snapshot()
        message()
        assert not adapter.snapshot()
        assert set(disconnected) == {"connection", "unit/zone3"}

    asyncio.run(run())


def test_tls_display_v1_compat_share_and_revoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(peer_lan, "check_peer_address", lambda net, addr: addr)
    sender = PeerStore.create(tmp_path / "s.sqlite3", identity=uuid4(), isolated=True)
    receiver = PeerStore.create(tmp_path / "r.sqlite3", identity=uuid4(), isolated=True)
    other = PeerStore.create(tmp_path / "r2.sqlite3", identity=uuid4(), isolated=True)
    src = source(sender.identity)
    private = source(sender.identity, "ede_input.private")
    context, pem, pin = server_certificate(tmp_path, "127.0.0.1")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    net = IPv4Interface("127.0.0.1/8")

    def read(src: LocalReading) -> DisplayReading:
        return DisplayReading(
            src.reading.spec.input_id,
            src.reading.spec.revision,
            "zone",
            "ON",
            datetime.now(UTC) - timedelta(seconds=1),
            True,
        )

    async def run() -> None:
        listener = peer_lan.LANListener(
            sender,
            net,
            lambda: (src, private),
            display_readings=lambda peer: (read(src), read(private))
            if peer == receiver.identity
            else (),
        )
        await listener.start(port, context)
        try:
            for r in (receiver, other):
                token = sender.pair_export(
                    r.identity, "127.0.0.1", frozenset({src.reading.spec.input_id})
                )
                r.pair_import(sender.identity, f"https://127.0.0.1:{port}", token, pem, pin)
            async with aiohttp.ClientSession() as session:
                assert await peer_lan.pull_peer(session, receiver, sender.identity, net) == ()
                assert len(receiver.offered(sender.identity, now=datetime.now(UTC))) == 1
                receiver.accept(
                    sender.identity,
                    src.reading.spec.input_id,
                    src.reading.spec.revision,
                    maximum_age_seconds=120,
                    now=datetime.now(UTC),
                )
                listener.last_seen.clear()
                result = await peer_lan.pull_peer(
                    session, receiver, sender.identity, net, display=True
                )
                assert len(result) == 1 and result[0].input_id == src.reading.spec.input_id
                assert (
                    receiver.accepted_reading(
                        sender.identity, src.reading.spec.input_id, now=datetime.now(UTC)
                    )
                    is None
                )
                assert (
                    await peer_lan.pull_peer(session, other, sender.identity, net, display=True)
                    == ()
                )
                sender.revoke(receiver.identity, exporting=True, receiving=False)
                listener.last_seen.clear()
                with pytest.raises(PeerTransportError):
                    await peer_lan.pull_peer(session, receiver, sender.identity, net, display=True)
        finally:
            await listener.close()

    asyncio.run(run())


def test_malformed_optional_display_preserves_valid_raw_snapshot() -> None:
    sender, receiver = uuid4(), uuid4()
    src = source(sender)
    now = datetime.now(UTC)
    snapshot = build_snapshot(
        sender, receiver, 1, frozenset({src.reading.spec.input_id}), (src,), now=now
    )
    record = DisplayReading(
        src.reading.spec.input_id,
        src.reading.spec.revision,
        "zone",
        "ON",
        now - timedelta(seconds=1),
        True,
    )
    wire = encode_display(snapshot, (record,), sender=sender, receiver=receiver, now=now)
    raw, display = decode_display(wire, sender=sender, receiver=receiver, now=now)
    assert loads(raw) == loads(snapshot) and len(display) == 1
    for bad in (
        {"value": "bad"},
        {"input_id": "ede_input.private"},
        {"mqtt_received_at": (now + timedelta(seconds=1)).isoformat()},
        {"connected": "true"},
        {"spec_revision": "wrong"},
    ):
        envelope = loads(wire)
        envelope["display"][0].update(bad)
        raw, display = decode_display(
            dumps(envelope).encode(), sender=sender, receiver=receiver, now=now
        )
        assert loads(raw) == loads(snapshot) and not display
    envelope = loads(wire)
    envelope["snapshot"]["sender"] = str(uuid4())
    with pytest.raises(ContractError):
        decode_display(dumps(envelope).encode(), sender=sender, receiver=receiver, now=now)
