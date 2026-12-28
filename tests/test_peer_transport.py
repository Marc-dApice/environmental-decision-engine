"""Real TLS loopback transport with disposable synthetic EDE stores; no household access."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import ip_address
from pathlib import Path
from ssl import PEM_cert_to_DER_cert
from uuid import UUID

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.connections import (
    InputSpec,
    LocalReading,
    PeerSnapshot,
    SharedReading,
)
from custom_components.ede.core.contracts import DataType, ExpectedUpdateBehavior
from custom_components.ede.core.errors import ContractError
from custom_components.ede.core.observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)
from custom_components.ede.core.source_manager import SourceManager
from custom_components.ede.peer_store import PeerRateLimited, PeerStore
from custom_components.ede.peer_transport import LoopbackPeerServer, PeerTransportError, pull_once

A = UUID("10000000-0000-4000-8000-000000000001")
B = UUID("10000000-0000-4000-8000-000000000002")
C = UUID("10000000-0000-4000-8000-000000000003")
NOW = datetime.now(UTC)
TEMP = InputSpec(
    "ede_input.temperature",
    "Temperature",
    DataType.NUMBER,
    "°C",
    (),
    ExpectedUpdateBehavior.POLLING,
    30,
    120,
)
ACTIVE = InputSpec(
    "ede_input.active",
    "Active",
    DataType.BOOLEAN,
    None,
    (),
    ExpectedUpdateBehavior.EVENT_DRIVEN,
    None,
    120,
)


def read(spec: InputSpec = TEMP, value: int | bool = 0) -> SharedReading:
    return SharedReading(
        spec,
        NOW,
        ObservationStatus.AVAILABLE,
        value,
        QualityClassification.VALID,
        ObservationProvenance.SYNTHETIC,
        "ha_state_report",
        0.85,
    )


def make_certificate(path: Path, name: str) -> tuple[Path, Path, str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW - timedelta(days=1))
        .not_valid_after(NOW + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    cert = path / f"{name}.pem"
    private = path / f"{name}.key"
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    cert.write_bytes(pem)
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    text = pem.decode("ascii")
    return cert, private, text, sha256(PEM_cert_to_DER_cert(text)).hexdigest()


def stores(path: Path) -> tuple[PeerStore, PeerStore, PeerStore]:
    return tuple(
        PeerStore.create(path / f"{name}.sqlite", identity=identity, isolated=True)
        for name, identity in (("a", A), ("b", B), ("c", C))
    )  # type: ignore[return-value]


def provider(identity: UUID, *rows: SharedReading) -> Callable[[], tuple[LocalReading, ...]]:
    return lambda: tuple(LocalReading(identity, row) for row in rows)


def test_tls_many_to_one_and_one_to_many(tmp_path: Path) -> None:
    a, b, c = stores(tmp_path)
    ac, ak, ap, af = make_certificate(tmp_path, "a")
    cc, ck, cp, cf = make_certificate(tmp_path, "c")
    ab = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    atoc = a.pair_export(C, "127.0.0.1", frozenset({ACTIVE.input_id}))
    cb = c.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    assert len({ab, atoc, cb}) == 3
    with (
        LoopbackPeerServer(a, ac, ak, provider(A, read(), read(ACTIVE, False)), lambda: NOW) as sa,
        LoopbackPeerServer(c, cc, ck, provider(C, read(value=17)), lambda: NOW) as sc,
    ):
        b.pair_import(A, sa.origin, ab, ap, af)
        c.pair_import(A, sa.origin, atoc, ap, af)
        b.pair_import(C, sc.origin, cb, cp, cf)
        pull_once(b, A, now=NOW)
        pull_once(c, A, now=NOW)
        pull_once(b, C, now=NOW)
        assert b.offered(A, now=NOW) == (read(),)
        assert b.offered(C, now=NOW) == (read(value=17),)
        assert c.offered(A, now=NOW) == (read(ACTIVE, False),)
        assert b.usable(A, TEMP.input_id, now=NOW) is None
        bid = b.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=120, now=NOW)
        cid = b.accept(C, TEMP.input_id, TEMP.revision, maximum_age_seconds=120, now=NOW)
        assert bid != cid
        c.accept(A, ACTIVE.input_id, ACTIVE.revision, maximum_age_seconds=120, now=NOW)
        assert c.usable(A, ACTIVE.input_id, now=NOW) == read(ACTIVE, False)
        assert b.usable(A, TEMP.input_id, now=NOW) == read()
        # Durable consent and sequence survive re-opening the store.
        b = PeerStore(b.path, identity=B, isolated=True)
        assert b.usable(A, TEMP.input_id, now=NOW) == read()
        a.update_shares(B, frozenset())
        pull_once(b, A, now=NOW)
        assert b.offered(A, now=NOW) == ()
        assert b.usable(A, TEMP.input_id, now=NOW) is None
        assert b.usable(C, TEMP.input_id, now=NOW) == read(value=17)
        pull_once(c, A, now=NOW)
        assert c.usable(A, ACTIVE.input_id, now=NOW) == read(ACTIVE, False)
        # Regrant does not restore prior recipient approval.
        a.update_shares(B, frozenset({TEMP.input_id}))
        pull_once(b, A, now=NOW)
        assert b.usable(A, TEMP.input_id, now=NOW) is None


def test_replay_and_repair_persist(tmp_path: Path) -> None:
    a, b, _ = stores(tmp_path)
    _, _, pem, pin = make_certificate(tmp_path, "a")
    key = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    b.pair_import(A, "https://127.0.0.1:8444", key, pem, pin)
    version = b.pull_configuration(A)[4]
    first = a.export_snapshot(B, "127.0.0.1", key, provider(A, read()), now=NOW)
    b.receive(A, first, now=NOW, expected_pin=pin, expected_version=version)
    b.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=60, now=NOW)
    a = PeerStore(a.path, identity=A, isolated=True)
    b = PeerStore(b.path, identity=B, isolated=True)
    with pytest.raises(ContractError, match="replayed"):
        b.receive(A, first, now=NOW, expected_pin=pin, expected_version=version)
    second = a.export_snapshot(B, "127.0.0.1", key, provider(A, read()), now=NOW)
    assert PeerSnapshot.decode(second, authenticated_sender=A, receiver=B, now=NOW).sequence == 2
    b.receive(A, second, now=NOW, expected_pin=pin, expected_version=version)
    b.revoke(A, exporting=False, receiving=True)
    assert b.usable(A, TEMP.input_id, now=NOW) is None
    with pytest.raises(PermissionError):
        b.pull_configuration(A)
    b.pair_import(A, "https://127.0.0.1:8444", key, pem, pin)
    new_version = b.pull_configuration(A)[4]
    assert new_version > version
    with pytest.raises(PermissionError):
        b.receive(A, second, now=NOW, expected_pin=pin, expected_version=version)
    with pytest.raises(ContractError, match="replayed"):
        b.receive(A, second, now=NOW, expected_pin=pin, expected_version=new_version)


def test_tls_and_auth_fail_closed_before_data(tmp_path: Path) -> None:
    a, b, c = stores(tmp_path)
    cert, private, pem, pin = make_certificate(tmp_path, "a")
    _, _, fake_pem, fake_pin = make_certificate(tmp_path, "other")
    key = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    calls = 0

    def records() -> tuple[LocalReading, ...]:
        nonlocal calls
        calls += 1
        return provider(A, read())()

    with LoopbackPeerServer(a, cert, private, records, lambda: NOW) as server:
        with pytest.raises(ContractError, match="fingerprint"):
            b.pair_import(A, server.origin, key, pem, fake_pin)
        # Wrong trusted certificate: TLS rejects before sending scoped credentials.
        b.pair_import(A, server.origin, key, fake_pem, fake_pin)
        with pytest.raises(PeerTransportError):
            pull_once(b, A, now=NOW)
        assert calls == 0
        # Correct pin but credential is bound to an independent peer identity.
        c.pair_import(A, server.origin, key, pem, pin)
        with pytest.raises(PeerTransportError, match="401"):
            pull_once(c, A, now=NOW)
        assert calls == 0
        b.pair_import(A, server.origin, key, pem, pin)
        pull_once(b, A, now=NOW)
        b.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=120, now=NOW)
        assert b.usable(A, TEMP.input_id, now=NOW) == read()
        assert calls == 1
        rotated = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
        with pytest.raises(PeerTransportError, match="401"):
            pull_once(b, A, now=NOW)
        assert b.usable(A, TEMP.input_id, now=NOW) is None
        assert calls == 1
        b.pair_import(A, server.origin, rotated, pem, pin)
        pull_once(b, A, now=NOW)
        assert b.usable(A, TEMP.input_id, now=NOW) is None
        b.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=120, now=NOW)
        a.revoke(B, exporting=True, receiving=False)
        with pytest.raises(PeerTransportError, match="401"):
            pull_once(b, A, now=NOW)
        assert b.usable(A, TEMP.input_id, now=NOW) is None
        assert calls == 2


def test_revision_staleness_and_link_failure(tmp_path: Path) -> None:
    a, b, _ = stores(tmp_path)
    cert, private, pem, pin = make_certificate(tmp_path, "a")
    key = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    rows = [read()]
    with LoopbackPeerServer(
        a,
        cert,
        private,
        lambda: (LocalReading(A, rows[0]),),
        lambda: NOW,
    ) as server:
        b.pair_import(A, server.origin, key, pem, pin)
        pull_once(b, A, now=NOW)
        b.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=120, now=NOW)
        assert b.usable(A, TEMP.input_id, now=NOW + timedelta(seconds=91)) is None
        pull_once(b, A, now=NOW + timedelta(seconds=91))
        assert b.usable(A, TEMP.input_id, now=NOW + timedelta(seconds=91)) == read()
        assert b.usable(A, TEMP.input_id, now=NOW + timedelta(seconds=121)) is None
        changed = replace(TEMP, expected_interval_seconds=20)
        rows[0] = read(changed)
        pull_once(b, A, now=NOW + timedelta(seconds=1))
        assert b.offered(A, now=NOW)[0].spec == changed
        assert b.usable(A, TEMP.input_id, now=NOW + timedelta(seconds=1)) is None
        b.accept(A, TEMP.input_id, changed.revision, maximum_age_seconds=120, now=NOW)
    with pytest.raises(PeerTransportError):
        pull_once(b, A, now=NOW + timedelta(seconds=2))
    assert b.usable(A, TEMP.input_id, now=NOW + timedelta(seconds=2)) is None


def test_rate_limit_before_source_read_and_sequence_allocation(tmp_path: Path) -> None:
    a, b, _ = stores(tmp_path)
    cert, private, pem, pin = make_certificate(tmp_path, "a")
    key = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    calls = 0

    def records() -> tuple[LocalReading, ...]:
        nonlocal calls
        calls += 1
        return provider(A, read())()

    with LoopbackPeerServer(a, cert, private, records, lambda: NOW, minimum_interval=60) as s:
        b.pair_import(A, s.origin, key, pem, pin)
        pull_once(b, A, now=NOW)
        with pytest.raises(PeerTransportError, match="429"):
            pull_once(b, A, now=NOW)
        assert calls == 1
    with pytest.raises(PeerRateLimited):
        a.export_snapshot(B, "127.0.0.1", key, records, now=NOW, allow_request=lambda: False)
    assert calls == 1
    payload = a.export_snapshot(B, "127.0.0.1", key, records, now=NOW)
    assert PeerSnapshot.decode(payload, authenticated_sender=A, receiver=B, now=NOW).sequence == 2


def test_durable_store_missing_and_nonisolated_refusal(tmp_path: Path) -> None:
    path = tmp_path / "missing.sqlite"
    with pytest.raises(ContractError, match="missing"):
        PeerStore(path, identity=A)
    assert not path.exists()
    real = PeerStore.create(path, identity=A)
    with pytest.raises(FileExistsError):
        PeerStore.create(path, identity=A)
    with pytest.raises(ContractError, match="identity"):
        PeerStore(path, identity=B)
    cert, private, _, _ = make_certificate(tmp_path, "a")
    with pytest.raises(PeerTransportError, match="isolated"):
        LoopbackPeerServer(real, cert, private, provider(A, read()), lambda: NOW)
    with pytest.raises(PeerTransportError, match="isolated"):
        pull_once(real, B, now=NOW)


def test_local_management_projection_excludes_credentials(tmp_path: Path) -> None:
    a, b, _ = stores(tmp_path)
    _, _, pem, pin = make_certificate(tmp_path, "a")
    token = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    b.pair_import(A, "https://127.0.0.1:8444", token, pem, pin)
    b.set_peer_name(A, "Home")
    version = b.pull_configuration(A)[4]
    data = a.export_snapshot(B, "127.0.0.1", token, provider(A, read()), now=NOW)
    b.receive(A, data, now=NOW, expected_pin=pin, expected_version=version)
    b.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=120, now=NOW)
    assert b.overview()[0]["display_name"] == "Home"
    assert b.overview()[0]["last_sync_ok"] is True
    assert token not in repr(b.overview()) and pem not in repr(b.overview())
    assert token not in repr(a.overview())
    b.reject(A, TEMP.input_id)
    assert b.usable(A, TEMP.input_id, now=NOW) is None
    b.invalidate_link(A, expected_version=version)
    assert b.overview()[0]["last_sync_ok"] is False
    assert b.overview()[0]["last_successful_sync"] == NOW.isoformat()


def test_pair_scope_and_route_denials(tmp_path: Path) -> None:
    a, b, _ = stores(tmp_path)
    _, _, pem, pin = make_certificate(tmp_path, "a")
    with pytest.raises(ContractError):
        a.pair_export(A, "127.0.0.1", frozenset({TEMP.input_id}))
    with pytest.raises(ContractError):
        a.pair_export(B, "192.168.0.19", frozenset({TEMP.input_id}))
    with pytest.raises(ContractError):
        a.pair_export(B, "127.0.0.1", frozenset({"ede_input.peer_no"}))
    with pytest.raises(ContractError):
        b.pair_import(A, "https://192.168.0.19:8444", "x" * 43, pem, pin)
    token = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    with pytest.raises(PermissionError):
        a.export_snapshot(B, "192.168.0.19", token, provider(A, read()), now=NOW)
    with pytest.raises(PermissionError):
        a.update_shares(C, frozenset({TEMP.input_id}))
    with pytest.raises(ContractError):
        b.set_peer_name(A, "No connection")


def test_imported_source_report_preserves_origin_time_and_confidence(tmp_path: Path) -> None:
    a, b, _ = stores(tmp_path)
    _, _, pem, pin = make_certificate(tmp_path, "a")
    token = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    b.pair_import(A, "https://127.0.0.1:8444", token, pem, pin)
    version = b.pull_configuration(A)[4]
    receipt = NOW + timedelta(seconds=20)
    data = a.export_snapshot(B, "127.0.0.1", token, provider(A, read()), now=NOW)
    b.receive(A, data, now=receipt, expected_pin=pin, expected_version=version)
    local = b.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=60, now=receipt)
    projected = b.accepted_reading(A, TEMP.input_id, now=receipt)
    assert projected is not None and projected.local_id == local
    report = projected.source_report()
    assert report.observed_at == NOW and report.received_at == receipt
    assert report.valid_until == NOW + timedelta(seconds=60)
    assert report.confidence == 0.85 and report.value == 0
    assert report.provenance is ObservationProvenance.SYNTHETIC
    assert b.accepted_reading(A, TEMP.input_id, now=NOW + timedelta(seconds=61)) is None
    # Exercise the normal EDE registration expansion and source manager with the
    # accepted input using the reserved native virtual binding.
    logical = "custom.remote_temperature"
    mapping = "mapping.peer.temperature"
    config = load_configuration(
        {
            "schema_version": 1,
            "revision": "synthetic-peer",
            "registered_inputs": [
                {
                    "identifier": local,
                    "integration_domain": "ede_peer",
                    "entity_id": "ede_peer." + local.split(".", 1)[1],
                    "display_name": TEMP.display_name,
                    "data_type": "number",
                    "source_unit": TEMP.unit,
                }
            ],
            "logical_inputs": [
                {
                    "identifier": logical,
                    "domain": "custom",
                    "display_name": TEMP.display_name,
                    "data_type": "number",
                    "unit": TEMP.unit,
                    "measurement_semantics": "synthetic temperature",
                    "freshness_seconds": 120,
                }
            ],
            "source_mappings": [
                {
                    "identifier": mapping,
                    "logical_input_id": logical,
                    "physical_source_id": local,
                    "registered_input_id": local,
                    "data_type": "number",
                    "source_unit": TEMP.unit,
                    "measurement_boundary": "synthetic peer",
                    "semantically_verified": True,
                    "expected_update_interval_seconds": 30,
                    "freshness_seconds": 120,
                }
            ],
        }
    )
    manager = SourceManager(config)
    assert manager.ingest(mapping, report)
    assert manager.resolve(logical, receipt).value == 0
    projected_later = replace(report, received_at=receipt + timedelta(seconds=5))
    assert not manager.ingest(mapping, projected_later)
    assert not manager.resolve(logical, NOW + timedelta(seconds=61)).available


def test_http_scope_and_failure_no_data(tmp_path: Path) -> None:
    from http.client import HTTPSConnection
    from ssl import PROTOCOL_TLS_CLIENT, SSLContext
    from urllib.parse import urlsplit

    a, b, _ = stores(tmp_path)
    cert, private, pem, pin = make_certificate(tmp_path, "a")
    token = a.pair_export(B, "127.0.0.1", frozenset({TEMP.input_id}))
    calls = 0

    def unavailable_provider() -> tuple[LocalReading, ...]:
        nonlocal calls
        calls += 1
        raise ValueError("synthetic provider error")

    with LoopbackPeerServer(a, cert, private, unavailable_provider, lambda: NOW) as server:
        route = urlsplit(server.origin)
        context = SSLContext(PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=pem)

        def request(method: str, path: str, headers: dict[str, str]) -> tuple[int, bytes]:
            assert route.hostname is not None
            conn = HTTPSConnection(route.hostname, route.port, context=context, timeout=3)
            try:
                conn.request(method, path, headers=headers)
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()

        path = "/ede/peers/v1/snapshot"
        headers = {"Authorization": f"Bearer {token}", "X-EDE-Receiver": str(B)}
        assert request("GET", "/api/states", headers) == (404, b"")
        assert request("POST", path, headers) == (405, b"")
        assert request("GET", path, {}) == (401, b"")
        assert request("GET", path, headers | {"X-EDE-Receiver": "broken"}) == (401, b"")
        assert request("GET", path, headers | {"Authorization": "Bearer short"}) == (401, b"")
        assert request("GET", path, headers | {"Content-Length": "1"}) == (400, b"")
        assert calls == 0
        b.pair_import(A, server.origin, token, pem, pin)
        with pytest.raises(PeerTransportError, match="503"):
            pull_once(b, A, now=NOW)
        assert calls == 1
        assert b.offered(A, now=NOW) == ()
    payload = a.export_snapshot(B, "127.0.0.1", token, provider(A, read()), now=NOW)
    assert PeerSnapshot.decode(payload, authenticated_sender=A, receiver=B, now=NOW).sequence == 1


def test_certificate_pin_checked_before_request(tmp_path: Path) -> None:
    from urllib.parse import urlsplit

    from custom_components.ede.peer_transport import _PinnedConnection

    a, _, _ = stores(tmp_path)
    cert, private, pem, _ = make_certificate(tmp_path, "a")
    with LoopbackPeerServer(a, cert, private, provider(A, read()), lambda: NOW) as server:
        route = urlsplit(server.origin)
        assert route.hostname is not None and route.port is not None
        # The CA certificate is trusted, but the pinned leaf is different.
        connection = _PinnedConnection(route.hostname, route.port, pem, "0" * 64)
        with pytest.raises(PeerTransportError, match="fingerprint"):
            connection.connect()
        assert connection.sock is None
