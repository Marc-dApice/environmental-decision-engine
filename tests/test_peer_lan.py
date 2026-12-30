"""Native async peer transport, registry projection and scope regression checks."""

import asyncio
import socket
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Interface
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock
from uuid import uuid4

import aiohttp
import pytest
from homeassistant.core import State

from custom_components.ede import peer_lan, peer_projection
from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.connections import InputSpec, LocalReading, SharedReading
from custom_components.ede.core.contracts import DataType, ExpectedUpdateBehavior
from custom_components.ede.core.errors import ConfigurationError, ContractError
from custom_components.ede.core.observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)
from custom_components.ede.core.registered_inputs import expand_registered_inputs
from custom_components.ede.peer_identity import certificate_info, open_store, server_certificate
from custom_components.ede.peer_lan import LANListener, check_peer_address, local_network, pull_peer
from custom_components.ede.peer_store import PeerStore
from custom_components.ede.peer_transport import SNAPSHOT_PATH, PeerTransportError


def test_network_scope() -> None:
    adapters = [{"enabled": True, "ipv4": [{"address": "192.168.7.5", "network_prefix": 24}]}]
    network = local_network("192.168.7.5", adapters)
    assert check_peer_address(network, "192.168.7.6") == "192.168.7.6"
    for bad in ("192.168.7.5", "192.168.7.255", "192.168.8.6", "8.8.8.8", "127.0.0.1"):
        with pytest.raises(ContractError):
            check_peer_address(network, bad)
    with pytest.raises(ContractError):
        local_network("192.168.7.6", adapters)
    with pytest.raises(ContractError):
        local_network("192.168.7.5", [{**adapters[0], "enabled": False}])


def test_private_identity_and_tls(tmp_path: Path) -> None:
    store = open_store(tmp_path / "store")
    assert open_store(tmp_path / "store").identity == store.identity
    _, pem, pin = server_certificate(tmp_path / "store", "192.168.7.5")
    assert certificate_info(pem, "192.168.7.5") == pin
    assert server_certificate(tmp_path / "store", "192.168.7.5")[2] == pin
    with pytest.raises(ContractError):
        certificate_info(pem, "192.168.7.6")


def test_native_tls_scope_and_revoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The fixture replaces the physical-interface boundary only; no listener can reach the LAN.
    def loopback(network: IPv4Interface, addr: str) -> str:
        assert network.ip.is_loopback and addr == "127.0.0.1"
        return addr

    monkeypatch.setattr(peer_lan, "check_peer_address", loopback)
    sender = PeerStore.create(tmp_path / "sender.sqlite3", identity=uuid4(), isolated=True)
    receivers = [
        PeerStore.create(tmp_path / f"receiver-{i}.sqlite3", identity=uuid4(), isolated=True)
        for i in range(2)
    ]
    context, pem, pin = server_certificate(tmp_path, "127.0.0.1")
    spec = InputSpec(
        "ede_input.synthetic_temp",
        "Synthetic temperature",
        DataType.NUMBER,
        "C",
        (),
        ExpectedUpdateBehavior.POLLING,
        5,
        120,
    )
    reading = LocalReading(
        sender.identity,
        SharedReading(
            spec,
            datetime.now(UTC) - timedelta(seconds=1),
            ObservationStatus.AVAILABLE,
            0,
            QualityClassification.VALID,
            ObservationProvenance.SYNTHETIC,
            "ha_state_report",
            0.8,
        ),
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    network = IPv4Interface("127.0.0.1/8")

    async def run() -> None:
        server = LANListener(sender, network, lambda: (reading,))
        await server.start(port, context)
        try:
            origin = f"https://127.0.0.1:{port}"
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    origin + SNAPSHOT_PATH, ssl=aiohttp.Fingerprint(bytes.fromhex(pin))
                ) as response:
                    assert response.status == 401
                async with session.post(
                    origin + SNAPSHOT_PATH, ssl=aiohttp.Fingerprint(bytes.fromhex(pin))
                ) as response:
                    assert response.status == 405
                for i, receiver in enumerate(receivers):
                    token = sender.pair_export(
                        receiver.identity, "127.0.0.1", frozenset({spec.input_id} if i == 0 else ())
                    )
                    receiver.pair_import(sender.identity, origin, token, pem, pin)
                    await pull_peer(session, receiver, sender.identity, network)
                    offered = receiver.offered(sender.identity, now=datetime.now(UTC))
                    assert len(offered) == (1 if i == 0 else 0)
                first = receivers[0]
                first.accept(
                    sender.identity,
                    spec.input_id,
                    spec.revision,
                    maximum_age_seconds=120,
                    now=datetime.now(UTC),
                )
                accepted = first.accepted_reading(
                    sender.identity, spec.input_id, now=datetime.now(UTC)
                )
                assert (
                    accepted and accepted.reading.value == 0 and accepted.reading.confidence == 0.8
                )
                sender.revoke(first.identity, exporting=True, receiving=False)
                with pytest.raises(PeerTransportError):
                    await pull_peer(session, first, sender.identity, network)
                assert (
                    first.accepted_reading(sender.identity, spec.input_id, now=datetime.now(UTC))
                    is None
                )
        finally:
            await server.close()
        assert server.runner is None

    asyncio.run(run())


def test_local_projection_and_virtual_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    hass = MagicMock()
    registry = MagicMock()
    registry.async_get.return_value = None
    monkeypatch.setattr(
        "custom_components.ede.peer_projection.er.async_get", lambda _hass: registry
    )
    now = datetime.now(UTC) - timedelta(seconds=2)
    state = State(
        "sensor.synthetic_temperature",
        "0",
        {"unit_of_measurement": "C"},
        last_updated=now,
        last_reported=now,
    )
    hass.states.get.return_value = state
    document = load_configuration(
        {
            "schema_version": 1,
            "revision": "synthetic",
            "registered_inputs": [
                {
                    "identifier": "ede_input.synthetic_temperature",
                    "entity_id": "sensor.synthetic_temperature",
                    "integration_domain": "sensor",
                    "data_type": "number",
                    "display_name": "Temperature",
                    "source_unit": "C",
                },
                {
                    "identifier": "ede_input.peer_" + "a" * 64,
                    "entity_id": "ede_peer.peer_" + "a" * 64,
                    "integration_domain": "ede_peer",
                    "data_type": "number",
                },
            ],
        }
    )
    readings = peer_projection.project_local(hass, document, uuid4())
    assert len(readings) == 1
    assert readings[0].reading.value == 0 and readings[0].reading.observed_at == now
    assert readings[0].reading.spec.expected_interval_seconds is None
    with pytest.raises(ConfigurationError):
        expand_registered_inputs(
            {
                "registered_inputs": [
                    {
                        "identifier": "ede_input.forged",
                        "entity_id": "ede_peer.peer_" + "a" * 64,
                        "integration_domain": "ede_peer",
                    }
                ]
            }
        )


def test_native_mapped_route_is_independent_and_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real async TLS listener/puller reuse one port; only interface scope is substituted."""
    from custom_components.ede.core.mapped_exchange import LocalMappedOffer
    from custom_components.ede.peer_mapped_store import MappedPeerStore
    from custom_components.ede.peer_transport import MAPPED_PATH
    from tests.test_peer_mapped_store import LOGICAL, NOW, offer
    from tests.test_peer_transport import ACTIVE, read

    def loopback(network: IPv4Interface, addr: str) -> str:
        assert network.ip.is_loopback and addr == "127.0.0.1"
        return addr

    monkeypatch.setattr(peer_lan, "check_peer_address", loopback)
    sender = PeerStore.create(tmp_path / "sender.db", identity=uuid4(), isolated=True)
    receiver = PeerStore.create(tmp_path / "receiver.db", identity=uuid4(), isolated=True)
    outbound = MappedPeerStore.provision(sender)
    inbound = MappedPeerStore.provision(receiver)
    context, pem, pin = server_certificate(tmp_path, "127.0.0.1")
    network = IPv4Interface("127.0.0.1/8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    candidate = LocalReading(sender.identity, read(ACTIVE, True))
    samples = []

    def mapped() -> tuple[LocalMappedOffer, ...]:
        samples.append("project")
        age = int((datetime.now(UTC) - NOW).total_seconds())
        return (LocalMappedOffer(sender.identity, offer(20, at=age)),)

    async def run() -> None:
        origin = f"https://127.0.0.1:{port}"
        token = sender.pair_export(receiver.identity, "127.0.0.1", frozenset({ACTIVE.input_id}))
        receiver.pair_import(sender.identity, origin, token, pem, pin)
        inbound.enable(sender.identity)
        async with aiohttp.ClientSession() as session:
            legacy = LANListener(sender, network, lambda: (candidate,))
            await legacy.start(port, context)
            try:
                # A v1-only server does not expose the mapped endpoint. Never downgrade.
                with pytest.raises(PeerTransportError):
                    await peer_lan.pull_mapped_peer(session, inbound, sender.identity, network)
                assert not inbound.offered(sender.identity, now=datetime.now(UTC))
                await pull_peer(session, receiver, sender.identity, network)
            finally:
                await legacy.close()
            listener = LANListener(
                sender, network, lambda: (candidate,), mapped_store=outbound, mapped_offers=mapped
            )
            await listener.start(port, context)
            try:
                async with session.get(
                    origin + MAPPED_PATH, ssl=aiohttp.Fingerprint(bytes.fromhex(pin))
                ) as response:
                    assert response.status == 401
                with pytest.raises(PeerTransportError):
                    await peer_lan.pull_mapped_peer(session, inbound, sender.identity, network)
                assert not samples
                reviewed = {LOGICAL: offer().spec.revision}
                now = datetime.now(UTC)
                confirmation = outbound.preview_export(receiver.identity, reviewed, now=now)
                outbound.enable_reviewed_export(
                    receiver.identity, reviewed, confirmation=confirmation, now=now
                )
                await peer_lan.pull_mapped_peer(session, inbound, sender.identity, network)
                assert len(samples) == 1
                assert (
                    inbound.offered(sender.identity, now=datetime.now(UTC))[0].reading.value == 20
                )
                # v1 and v2 have distinct per-peer throttle/receipt state on the same port.
                await pull_peer(session, receiver, sender.identity, network)
                raw = receiver.offered(sender.identity, now=datetime.now(UTC))
                assert raw and raw[0].spec.input_id == ACTIVE.input_id
                receiver.accept(
                    sender.identity,
                    ACTIVE.input_id,
                    raw[0].spec.revision,
                    maximum_age_seconds=120,
                    now=datetime.now(UTC),
                )
                outbound.revoke_export(receiver.identity)
                with pytest.raises(PeerTransportError):
                    await peer_lan.pull_mapped_peer(session, inbound, sender.identity, network)
                assert receiver.accepted_reading(
                    sender.identity, ACTIVE.input_id, now=datetime.now(UTC)
                )
            finally:
                await listener.close()

    asyncio.run(run())


@pytest.mark.parametrize("interval, expected_count", [(5, 1), (5.5, 0)])
def test_v1_registered_mapped_input_serialized_duration(
    monkeypatch: pytest.MonkeyPatch,
    interval: float,
    expected_count: int,
) -> None:
    hass = MagicMock()
    registry = MagicMock()
    registry.async_get.return_value = None
    monkeypatch.setattr("custom_components.ede.peer_projection.er.async_get", lambda _: registry)
    stamp = datetime.now(UTC) - timedelta(seconds=2)
    hass.states.get.return_value = State(
        "sensor.synthetic_test_temperature",
        "20",
        {"unit_of_measurement": "C"},
        last_updated=stamp,
        last_reported=stamp,
    )
    from tests.unit.test_mapped_exchange import config

    document = config(expected_update_interval_seconds=interval).to_runtime_dict()
    document["registered_inputs"] = [
        {
            "identifier": "ede_input.synthetic_temperature",
            "entity_id": "sensor.synthetic_test_temperature",
            "integration_domain": "test",
            "data_type": "number",
            "source_unit": "C",
        }
    ]
    mapping = cast(list[dict[str, object]], document["source_mappings"])[0]
    for field in (
        "entity_id",
        "integration_domain",
        "registry_id",
        "entity_attribute",
        "timestamp_attribute",
    ):
        mapping.pop(field, None)
    mapping["registered_input_id"] = "ede_input.synthetic_temperature"
    readings = peer_projection.project_local(hass, load_configuration(document), uuid4())
    assert len(readings) == expected_count
    if readings:
        assert readings[0].reading.spec.expected_interval_seconds == 5
        assert readings[0].reading.spec.maximum_age_seconds == 60


@pytest.mark.parametrize(("interval", "expected_count"), [(5, 1), (5.5, 0)])
def test_alpha19_legacy_registered_mapping_preserves_observation_on_wire(
    monkeypatch: pytest.MonkeyPatch, interval: float, expected_count: int
) -> None:
    import json

    from custom_components.ede.core.registered_inputs import register_legacy_inputs

    hass = MagicMock()
    registry = MagicMock()
    registry.async_get.return_value = None
    monkeypatch.setattr("custom_components.ede.peer_projection.er.async_get", lambda _: registry)
    stamp = datetime.now(UTC) - timedelta(seconds=2)
    state = State(
        "sensor.synthetic_test_temperature",
        "20",
        {"unit_of_measurement": "W"},
        last_updated=stamp,
        last_reported=stamp,
    )
    hass.states.get.return_value = state
    fixture = Path(__file__).parent.parent / "examples/configuration.synthetic.json"
    document = register_legacy_inputs(json.loads(fixture.read_text(encoding="utf-8")))
    mapping = cast(list[dict[str, object]], document["source_mappings"])[0]
    original_id = mapping["registered_input_id"]
    row = next(
        r
        for r in cast(list[dict[str, object]], document["registered_inputs"])
        if r["identifier"] == original_id
    )
    row.update(
        identifier="ede_input.synthetic_temperature",
        entity_id=state.entity_id,
        data_type="number",
        source_unit="W",
    )
    mapping.update(
        registered_input_id=row["identifier"],
        expected_update_interval_seconds=interval,
        freshness_seconds=60,
    )
    readings = peer_projection.project_local(hass, load_configuration(document), uuid4())
    assert len(readings) == expected_count
    if readings:
        assert readings[0].reading.spec.expected_interval_seconds == 5
        assert readings[0].reading.spec.maximum_age_seconds == 60
        assert readings[0].reading.observed_at == stamp
