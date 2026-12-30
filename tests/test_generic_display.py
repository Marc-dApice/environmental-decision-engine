"""Peer display receipts cannot become decision inputs."""

import asyncio
import socket
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Interface
from json import dumps, loads
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import aiohttp
import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.ede import peer_lan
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


def source(identity: UUID, name: str = "ede_input.example") -> LocalReading:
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
            DataType.TEXT,
            "reported",
            datetime.now(UTC) - timedelta(seconds=1),
            True,
            "external_report",
            120,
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
        DataType.TEXT,
        "reported",
        now - timedelta(seconds=1),
        True,
        "external_report",
        120,
    )
    wire = encode_display(snapshot, (record,), sender=sender, receiver=receiver, now=now)
    raw, display = decode_display(wire, sender=sender, receiver=receiver, now=now)
    assert loads(raw) == loads(snapshot) and len(display) == 1
    for bad in (
        {"value": 5},
        {"input_id": "ede_input.private"},
        {"received_at": (now + timedelta(seconds=1)).isoformat()},
        {"available": "true"},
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


def test_generic_provider_exact_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.ede.display_provider_api import async_register_display_provider
    from custom_components.ede.display_scope import collect_display_readings, parse_scope

    now = datetime.now(UTC)
    src = source(uuid4())
    spec = src.reading.spec
    peer = uuid4()
    record = {
        "input_id": spec.input_id,
        "registry_id": "synthetic-registry",
        "spec_revision": spec.revision,
        "data_type": "text",
        "value": "reported",
        "received_at": now - timedelta(seconds=1),
        "available": True,
        "provenance": "external_report",
    }
    entry = SimpleNamespace(state=ConfigEntryState.LOADED, domain="synthetic_provider")
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_get_entry.return_value = entry
    registry = MagicMock()
    registry.async_get.return_value = SimpleNamespace(disabled=False, entity_id="sensor.synthetic")
    monkeypatch.setattr(er, "async_get", lambda hass: registry)
    unregister = async_register_display_provider(
        hass, provider_entry_id="provider", snapshot=lambda: (record,)
    )
    with pytest.raises(ValueError):
        async_register_display_provider(hass, provider_entry_id="provider", snapshot=lambda: ())
    options: dict[str, Any] = {
        "version": 1,
        "exports": [
            {
                "peer_id": str(peer),
                "provider_entry_id": "provider",
                "input_id": spec.input_id,
                "registry_id": "synthetic-registry",
                "spec_revision": spec.revision,
                "data_type": "text",
            }
        ],
        "imports": {},
    }
    scope = parse_scope(options)
    rows = {spec.input_id: {"registry_id": "synthetic-registry", "entity_id": "sensor.synthetic"}}
    assert not collect_display_readings(hass, uuid4(), scope, (src,), rows, now)
    (reading,) = collect_display_readings(hass, peer, scope, (src,), rows, now)
    assert (
        reading.present(now)["value"] == "reported"
        and reading.present(now)["decision_eligible"] is False
    )
    assert reading.present(now + timedelta(seconds=121))["last_known"] == "reported"
    assert "registry_id" not in reading.wire()
    record["registry_id"] = "different"
    assert not collect_display_readings(hass, peer, scope, (src,), rows, now)
    record["registry_id"] = "synthetic-registry"
    record["spec_revision"] = "wrong"
    assert not collect_display_readings(hass, peer, scope, (src,), rows, now)
    record["spec_revision"] = spec.revision
    registry.async_get.return_value = SimpleNamespace(disabled=False, entity_id="sensor.replaced")
    assert not collect_display_readings(hass, peer, scope, (src,), rows, now)
    registry.async_get.return_value = SimpleNamespace(disabled=False, entity_id="sensor.synthetic")
    entry.state = ConfigEntryState.NOT_LOADED
    assert not collect_display_readings(hass, peer, scope, (src,), rows, now)
    entry.state = ConfigEntryState.LOADED
    unregister()
    assert not collect_display_readings(hass, peer, scope, (src,), rows, now)
    options["exports"].append(options["exports"][0])
    with pytest.raises(ContractError):
        parse_scope(options)


@pytest.mark.parametrize(
    "kind,allowed,value,invalid",
    [
        (DataType.BOOLEAN, (), False, "false"),
        (DataType.NUMBER, (), 0.0, True),
        (DataType.TEXT, (), "reported", 0),
        (DataType.CATEGORICAL, ("ready", "waiting"), "ready", "other"),
    ],
)
def test_exact_generic_scalar_type_and_missing(
    kind: DataType, allowed: tuple[str, ...], value: object, invalid: object
) -> None:
    from custom_components.ede.core.peer_display import reading_from_record

    now = datetime.now(UTC)
    spec = InputSpec(
        "ede_input.scalar",
        "Synthetic",
        kind,
        None,
        allowed,
        ExpectedUpdateBehavior.ON_DEMAND,
        None,
        120,
    )
    record = {
        "input_id": spec.input_id,
        "spec_revision": spec.revision,
        "data_type": kind.value,
        "value": value,
        "received_at": now,
        "available": True,
        "provenance": "synthetic",
    }
    row = reading_from_record(record, spec, now)
    assert row.present(now)["value"] == value
    assert row.present(now)["decision_eligible"] is False
    with pytest.raises(ValueError):
        reading_from_record(dict(record, value=invalid), spec, now)
    with pytest.raises(ValueError):
        reading_from_record(dict(record, value=None), spec, now)
    missing = reading_from_record(dict(record, value=None, available=False), spec, now)
    assert missing.present(now)["status"] == "unavailable"
