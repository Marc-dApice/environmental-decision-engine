"""Synthetic peer topology and negative contract tests; never contact a live HA."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from json import dumps, loads
from uuid import UUID

import pytest

from custom_components.ede.core.connections import (
    MAX_BYTES,
    IncomingInputs,
    InputSpec,
    LocalReading,
    PeerSnapshot,
    SharedReading,
    build_snapshot,
    lan_endpoint,
)
from custom_components.ede.core.contracts import DataType, ExpectedUpdateBehavior
from custom_components.ede.core.errors import ContractError
from custom_components.ede.core.observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)

A = UUID("10000000-0000-4000-8000-000000000001")
B = UUID("10000000-0000-4000-8000-000000000002")
C = UUID("10000000-0000-4000-8000-000000000003")
NOW = datetime(2026, 1, 1, tzinfo=UTC)
TEMP = InputSpec(
    "ede_input.temperature",
    "Temperature",
    DataType.NUMBER,
    "°C",
    (),
    ExpectedUpdateBehavior.POLLING,
    30,
    90,
)
ACTIVE = InputSpec(
    "ede_input.active",
    "Active",
    DataType.BOOLEAN,
    None,
    (),
    ExpectedUpdateBehavior.EVENT_DRIVEN,
    None,
    90,
)


def reading(spec: InputSpec = TEMP, value: float | bool = 0) -> SharedReading:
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


def wire(
    sender: UUID = A,
    receiver: UUID = B,
    sequence: int = 1,
    rows: tuple[SharedReading, ...] = (reading(),),
) -> bytes:
    return PeerSnapshot(sender, receiver, sequence, rows).encode()


def incoming() -> IncomingInputs:
    hub = IncomingInputs(B)
    hub.enable_peer(A)
    hub.enable_peer(C)
    return hub


def test_one_to_many_independent_sharing() -> None:
    candidates = (
        LocalReading(A, reading()),
        LocalReading(A, reading(ACTIVE, False)),
        LocalReading(C, reading()),
    )
    first = build_snapshot(A, B, 1, frozenset({TEMP.input_id}), candidates, now=NOW)
    second = build_snapshot(A, C, 1, frozenset({ACTIVE.input_id}), candidates, now=NOW)
    assert PeerSnapshot.decode(first, authenticated_sender=A, receiver=B, now=NOW).readings == (
        reading(),
    )
    assert PeerSnapshot.decode(second, authenticated_sender=A, receiver=C, now=NOW).readings == (
        reading(ACTIVE, False),
    )
    assert (
        PeerSnapshot.decode(
            build_snapshot(A, B, 2, frozenset(), candidates, now=NOW),
            authenticated_sender=A,
            receiver=B,
            now=NOW,
        ).readings
        == ()
    )


def test_many_to_one_same_name_and_separate_approval() -> None:
    hub = incoming()
    hub.receive(wire(), authenticated_sender=A, now=NOW)
    hub.receive(wire(C, B, rows=(reading(value=20),)), authenticated_sender=C, now=NOW)
    assert len(hub.offered()) == 2 and len(hub.offered(A)) == 1
    assert hub.usable(A, TEMP.input_id, now=NOW) is None
    one = hub.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=90)
    two = hub.accept(C, TEMP.input_id, TEMP.revision, maximum_age_seconds=90)
    assert one != two and one.startswith("ede_input.peer_")
    assert hub.usable(A, TEMP.input_id, now=NOW) == reading()
    assert hub.usable(C, TEMP.input_id, now=NOW) == reading(value=20)
    hub.receive(wire(sequence=2, rows=()), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None
    assert hub.usable(C, TEMP.input_id, now=NOW) == reading(value=20)
    hub.receive(wire(sequence=3), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None


def test_spec_change_requires_new_acceptance_even_if_reverted() -> None:
    hub = incoming()
    hub.receive(wire(), authenticated_sender=A, now=NOW)
    stable = hub.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=60)
    changed = replace(TEMP, expected_interval_seconds=20)
    hub.receive(wire(sequence=2, rows=(reading(changed),)), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None
    with pytest.raises(ContractError, match="changed"):
        hub.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=60)
    assert hub.accept(A, TEMP.input_id, changed.revision, maximum_age_seconds=60) == stable
    hub.receive(wire(sequence=3), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None


def test_source_freshness_not_renewed_by_receipt_and_false_is_valid() -> None:
    hub = incoming()
    rows = (reading(ACTIVE, False), reading())
    hub.receive(wire(rows=rows), authenticated_sender=A, now=NOW)
    hub.accept(A, ACTIVE.input_id, ACTIVE.revision, maximum_age_seconds=60)
    hub.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=120)
    assert hub.usable(A, ACTIVE.input_id, now=NOW) == reading(ACTIVE, False)
    later = NOW + timedelta(seconds=61)
    hub.receive(wire(sequence=2, rows=rows), authenticated_sender=A, now=later)
    assert hub.usable(A, ACTIVE.input_id, now=later) is None
    assert hub.usable(A, TEMP.input_id, now=later) == reading()
    assert hub.usable(A, TEMP.input_id, now=NOW + timedelta(seconds=91)) is None
    assert hub.usable(A, TEMP.input_id, now=NOW - timedelta(seconds=1)) is None
    hub.reject(A, TEMP.input_id)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None


@pytest.mark.parametrize("status", [ObservationStatus.UNKNOWN, ObservationStatus.UNAVAILABLE])
def test_unavailable_recovers_without_losing_approval(status: ObservationStatus) -> None:
    hub = incoming()
    hub.receive(wire(), authenticated_sender=A, now=NOW)
    hub.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=60)
    missing = SharedReading(
        TEMP,
        None,
        status,
        None,
        QualityClassification.MISSING,
        ObservationProvenance.SYNTHETIC,
        "unknown",
        0.0,
    )
    hub.receive(wire(sequence=2, rows=(missing,)), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None
    hub.receive(wire(sequence=3), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) == reading()


def test_replay_and_peer_revocation_are_atomic() -> None:
    hub = incoming()
    hub.receive(wire(sequence=3), authenticated_sender=A, now=NOW)
    hub.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=60)
    with pytest.raises(ContractError, match="replayed"):
        hub.receive(wire(sequence=2, rows=()), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) == reading()
    with pytest.raises(ContractError, match="moved backwards"):
        hub.receive(
            wire(sequence=4, rows=(replace(reading(), observed_at=NOW - timedelta(seconds=1)),)),
            authenticated_sender=A,
            now=NOW,
        )
    hub.revoke_peer(A)
    with pytest.raises(ContractError, match="not enabled"):
        hub.receive(wire(sequence=4), authenticated_sender=A, now=NOW)
    hub.enable_peer(A)
    with pytest.raises(ContractError, match="replayed"):
        hub.receive(wire(sequence=3), authenticated_sender=A, now=NOW)
    hub.receive(wire(sequence=4), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None
    with pytest.raises(ContractError, match="invalid peer"):
        hub.enable_peer(B)


@pytest.mark.parametrize(
    "payload",
    [
        b"\xff",
        b"{",
        b"[]",
        b'{"version":1,"version":1}',
        pytest.param(b"x" * (MAX_BYTES + 1), id="oversized"),
    ],
)
def test_invalid_payload(payload: bytes) -> None:
    with pytest.raises(ContractError):
        PeerSnapshot.decode(payload, authenticated_sender=A, receiver=B, now=NOW)


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("version", 2),
        ("sender", str(C)),
        ("sender", "invalid"),
        ("receiver", str(A)),
        ("receiver", str(C)),
        ("sequence", 0),
        ("sequence", True),
        ("readings", {}),
        ("readings", [None] * 201),
    ],
)
def test_malformed_envelope(field: str, value: object) -> None:
    packet = loads(wire())
    packet[field] = value
    with pytest.raises(ContractError):
        PeerSnapshot.decode(dumps(packet).encode(), authenticated_sender=A, receiver=B, now=NOW)


@pytest.mark.parametrize(
    "field,value",
    [
        ("value", True),
        ("value", "0"),
        ("value", float("nan")),
        ("value", float("inf")),
        ("observed_at", None),
        ("observed_at", "tomorrow"),
        ("observed_at", "2026-01-01T00:01:00+00:00"),
        ("observed_at", "2026-01-01T00:00:00"),
        ("status", "unknown"),
        ("status", "unavailable"),
        ("status", "bogus"),
        ("spec_revision", "bogus"),
    ],
)
def test_invalid_reading(field: str, value: object) -> None:
    packet = loads(wire())
    packet["readings"][0][field] = value
    with pytest.raises(ContractError):
        PeerSnapshot.decode(dumps(packet).encode(), authenticated_sender=A, receiver=B, now=NOW)


@pytest.mark.parametrize(
    "field,value",
    [
        ("input_id", "ede_output.test"),
        ("input_id", "INVALID"),
        ("display_name", ""),
        ("data_type", "bad"),
        ("unit", 3),
        ("allowed_values", ["a"]),
        ("allowed_values", {}),
        ("update_behavior", "bad"),
        ("expected_interval_seconds", None),
        ("maximum_age_seconds", -1),
        ("maximum_age_seconds", True),
    ],
)
def test_invalid_spec(field: str, value: object) -> None:
    packet = TEMP.to_wire()
    packet[field] = value
    with pytest.raises(ContractError):
        InputSpec.from_wire(packet)


def test_category_and_text() -> None:
    category = replace(ACTIVE, data_type=DataType.CATEGORICAL, allowed_values=("on", "off"))
    assert InputSpec.from_wire(category.to_wire()) == category
    assert category.accepts("on") and not category.accepts("bogus")
    assert not category.accepts("unknown") and not category.accepts(False)
    text = replace(ACTIVE, data_type=DataType.TEXT)
    assert text.accepts("safe text") and not text.accepts("unavailable")
    assert not text.accepts("x" * 1025) and not ACTIVE.accepts(1)
    for bad in (
        replace(category, allowed_values=("on", "on")),
        replace(category, allowed_values=("unknown",)),
        replace(ACTIVE, unit="C"),
    ):
        with pytest.raises(ContractError):
            InputSpec.from_wire(bad.to_wire())


def test_duplicate_input_ids_denied() -> None:
    with pytest.raises(ContractError, match="duplicate input"):
        PeerSnapshot.decode(
            wire(rows=(reading(), reading())), authenticated_sender=A, receiver=B, now=NOW
        )


def test_invalid_quality_cannot_drive_decisions() -> None:
    hub = incoming()
    bad = replace(reading(), quality=QualityClassification.INVALID)
    hub.receive(wire(rows=(bad,)), authenticated_sender=A, now=NOW)
    hub.accept(A, TEMP.input_id, TEMP.revision, maximum_age_seconds=60)
    assert hub.usable(A, TEMP.input_id, now=NOW) is None
    hub.receive(wire(sequence=2), authenticated_sender=A, now=NOW)
    assert hub.usable(A, TEMP.input_id, now=NOW) == reading()


def test_machine_readable_schema_matches_wire() -> None:
    from pathlib import Path

    from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

    schema_path = (
        Path(__file__).resolve().parents[2]
        / "custom_components"
        / "ede"
        / "schemas"
        / "connection-snapshot-v1.schema.json"
    )
    schema = loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(loads(wire(rows=(reading(), reading(ACTIVE, False)))))
    validator.validate(loads(wire(rows=())))
    invalid = loads(wire())
    invalid["readings"][0]["spec"]["expected_interval_seconds"] = None
    assert not validator.is_valid(invalid)


@pytest.mark.parametrize(
    "address",
    [
        "https://192.168.0.19:8444",
        "https://10.1.0.20:8444",
        "https://172.16.5.9:443",
        "https://[fd00::19]:8444",
    ],
)
def test_private_lan_route(address: str) -> None:
    assert lan_endpoint(address) == address
    assert lan_endpoint(address + "/") == address


@pytest.mark.parametrize(
    "address",
    [
        "http://192.168.0.19:8444",
        "https://192.168.0.19",
        "https://8.8.8.8:443",
        "https://127.0.0.1:443",
        "https://[::1]:443",
        "https://169.254.0.19:443",
        "https://224.0.0.19:443",
        "https://192.168.0.19:65536",
        "https://192.168.0.19:0",
        "https://peer.example:443",
        "https://localhost:8444",
        "https://other@192.168.0.19:443",
        "https://192.168.0.19:443/path",
        "https://192.168.0.19:443?redirect=1",
        "https://192.168.0.19:443#fragment",
        "https://[fe80::1%25eth0]:443",
        "https://192.168.0.19:443 ",
        "https://192.168.0.19:0443",
        "https://[::ffff:192.168.0.19]:443",
    ],
)
def test_no_unsafe_routes(address: str) -> None:
    with pytest.raises(ContractError):
        lan_endpoint(address)


@pytest.mark.parametrize("confidence", [True, -0.01, 1.01, "0.5", float("nan")])
def test_invalid_confidence(confidence: object) -> None:
    packet = loads(wire())
    packet["readings"][0]["confidence"] = confidence
    with pytest.raises(ContractError, match="confidence"):
        PeerSnapshot.decode(dumps(packet).encode(), authenticated_sender=A, receiver=B, now=NOW)
