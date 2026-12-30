"""Real SQLite restart and independently pinned pairing tests; no live transport."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.connections import InputSpec, SharedReading
from custom_components.ede.core.contracts import DataType, ExpectedUpdateBehavior, MeasurementKind
from custom_components.ede.core.errors import ContractError
from custom_components.ede.core.mapped_exchange import (
    LocalMappedOffer,
    MappedOffer,
    MappedSpec,
    _alias,
    build_mapped_snapshot,
)
from custom_components.ede.core.observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)
from custom_components.ede.peer_mapped_store import MappedPeerStore
from custom_components.ede.peer_store import PeerStore
from tests.test_peer_transport import make_certificate

A = UUID("10000000-0000-4000-8000-000000000001")
B = UUID("10000000-0000-4000-8000-000000000002")
NOW = datetime.now(UTC)
LOGICAL = "custom.temperature"


def t(n: int) -> datetime:
    return NOW + timedelta(seconds=n)


def offer(value: float = 20, at: int = 0, revision: str = "a" * 64) -> MappedOffer:
    spec = InputSpec(
        _alias(LOGICAL),
        "Temperature",
        DataType.NUMBER,
        "C",
        (),
        ExpectedUpdateBehavior.POLLING,
        30,
        120,
        revision,
    )
    mapped = MappedSpec(
        LOGICAL, spec, "Room temperature", "room", MeasurementKind.INSTANTANEOUS, None
    )
    return MappedOffer(
        mapped,
        SharedReading(
            spec,
            t(at),
            ObservationStatus.AVAILABLE,
            value,
            QualityClassification.VALID,
            ObservationProvenance.MEASURED,
            "provider_observation",
            0.9,
        ),
        t(at + 20),
    )


def payload(seq: int, now: int, item: MappedOffer | None) -> bytes:
    candidates = () if item is None else (LocalMappedOffer(A, item),)
    return build_mapped_snapshot(A, B, seq, frozenset({LOGICAL}), candidates, now=t(now))


@pytest.fixture
def paired(tmp_path: Path) -> tuple[PeerStore, MappedPeerStore, str, str]:
    _, _, cert, pin = make_certificate(tmp_path, "publisher")
    publisher = PeerStore.create(tmp_path / "publisher.db", identity=A, isolated=True)
    receiver = PeerStore.create(tmp_path / "receiver.db", identity=B, isolated=True)
    token = publisher.pair_export(B, "127.0.0.1", frozenset())
    receiver.pair_import(A, "https://127.0.0.1:4431", token, cert, pin)
    store = MappedPeerStore.provision(receiver)
    return receiver, store, cert, pin


def receive(store: MappedPeerStore, pin: str, seq: int, now: int, item: MappedOffer | None) -> None:
    version = store.base.pull_configuration(A)[4]
    store.receive(
        A, payload(seq, now, item), now=t(now), expected_pin=pin, expected_version=version
    )


def test_pending_approval_and_reading_survive_restart(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    base, store, _, pin = paired
    item = offer()
    with pytest.raises(PermissionError):
        receive(store, pin, 1, 0, item)
    store.enable(A)
    receive(store, pin, 1, 0, item)
    plan = store.accept(
        A, LOGICAL, item.spec.revision, destination="mapped", maximum_age=120, now=t(0)
    )
    assert store.report(A, LOGICAL, now=t(0)) is None
    store = MappedPeerStore(PeerStore(base.path, identity=B, isolated=True))
    config = load_configuration({"schema_version": 1, "revision": "receiver"})
    store.activate(plan, previous=config, activated=plan.stage(config), now=t(1))
    store = MappedPeerStore(base)
    r = store.report(A, LOGICAL, now=t(2))
    assert r is not None and r.value == 20 and r.observed_at == t(0)
    assert store.report(A, LOGICAL, now=t(21)) is None
    # A stale poll cannot refresh the provider timestamp or expiry.
    receive(store, pin, 2, 30, item)
    assert store.report(A, LOGICAL, now=t(30)) is None


def test_replay_and_conflicting_evidence_invalidate_link_after_restart(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    base, store, _, pin = paired
    store.enable(A)
    item = offer()
    receive(store, pin, 1, 0, item)
    plan = store.accept(
        A, LOGICAL, item.spec.revision, destination="input", maximum_age=120, now=t(0)
    )
    cfg = load_configuration({"schema_version": 1, "revision": "receiver"})
    store.activate(plan, previous=cfg, activated=plan.stage(cfg), now=t(0))
    store = MappedPeerStore(base)
    with pytest.raises(ContractError):
        receive(store, pin, 1, 1, item)
    assert MappedPeerStore(base).report(A, LOGICAL, now=t(1)) is None
    receive(store, pin, 2, 2, item)
    assert store.report(A, LOGICAL, now=t(2)) is not None
    unavailable = replace(
        item,
        reading=replace(
            item.reading,
            status=ObservationStatus.UNAVAILABLE,
            value=None,
            observed_at=None,
            timestamp_kind="unknown",
            quality=QualityClassification.MISSING,
        ),
        valid_until=None,
    )
    receive(store, pin, 3, 3, unavailable)
    store = MappedPeerStore(base)
    with pytest.raises(ContractError):
        receive(store, pin, 4, 4, offer(21, 0))
    assert MappedPeerStore(base).report(A, LOGICAL, now=t(4)) is None


def test_revision_removal_and_pairing_rotation_fail_closed(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    base, store, cert, pin = paired
    store.enable(A)
    item = offer()
    receive(store, pin, 1, 0, item)
    plan = store.accept(
        A, LOGICAL, item.spec.revision, destination="mapped", maximum_age=120, now=t(0)
    )
    cfg = load_configuration({"schema_version": 1, "revision": "receiver"})
    store.activate(plan, previous=cfg, activated=plan.stage(cfg), now=t(0))
    receive(store, pin, 2, 3, offer(21, 3, "b" * 64))
    assert MappedPeerStore(base).report(A, LOGICAL, now=t(3)) is None
    assert store.offered(A, now=t(3))[0].spec.revision != item.spec.revision
    oldtoken = base.pull_configuration(A)[1]
    base.pair_import(A, "https://127.0.0.1:4431", oldtoken, cert, pin)
    assert store.report(A, LOGICAL, now=t(4)) is None
    with pytest.raises(PermissionError):
        receive(store, pin, 3, 4, offer(21, 4))
    store.enable(A)
    with pytest.raises(ContractError):
        receive(store, pin, 2, 4, offer(21, 4))
    receive(store, pin, 3, 4, offer(21, 4))
    assert store.report(A, LOGICAL, now=t(4)) is None
    store.revoke(A)
    assert MappedPeerStore(base).report(A, LOGICAL, now=t(5)) is None
    store.enable(A)
    with pytest.raises(ContractError):
        receive(store, pin, 3, 5, offer(21, 4))
    receive(store, pin, 4, 5, None)
    assert store.offered(A, now=t(5)) == ()


def test_production_store_cannot_be_migrated(tmp_path: Path) -> None:
    base = PeerStore.create(tmp_path / "prod-like.db", identity=B)
    with pytest.raises(ContractError):
        MappedPeerStore.provision(base)
    with pytest.raises(ContractError):
        MappedPeerStore(base)


def test_v1_receipt_and_mapped_sequence_are_independent(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    from custom_components.ede.core.connections import LocalReading, build_snapshot
    from tests.test_peer_transport import ACTIVE, read

    base, store, _, pin = paired
    version = base.pull_configuration(A)[4]
    v1 = build_snapshot(
        A, B, 7, frozenset({ACTIVE.input_id}), (LocalReading(A, read(ACTIVE, True)),), now=t(0)
    )
    base.receive(A, v1, now=t(0), expected_pin=pin, expected_version=version)
    raw = base.offered(A, now=t(0))[0]
    base.accept(A, raw.spec.input_id, raw.spec.revision, maximum_age_seconds=120, now=t(0))
    assert base.usable(A, raw.spec.input_id, now=t(1)) is not None
    with pytest.raises(PermissionError):
        receive(store, pin, 1, 1, offer())
    store.enable(A)
    receive(store, pin, 1, 1, offer())
    store.disconnect(A, now=t(2), expected_version=version)
    assert base.usable(A, raw.spec.input_id, now=t(2)) is not None
    with pytest.raises(ContractError):
        receive(store, pin, 1, 2, offer())
    receive(store, pin, 2, 2, offer())
    assert base.usable(A, raw.spec.input_id, now=t(2)) is not None


def test_exact_activation_and_corrupt_checkpoint(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    base, store, _, pin = paired
    store.enable(A)
    item = offer()
    receive(store, pin, 1, 0, item)
    plan = store.accept(
        A, LOGICAL, item.spec.revision, destination="input", maximum_age=120, now=t(0)
    )
    cfg = load_configuration({"schema_version": 1, "revision": "receiver"})
    with pytest.raises(ContractError):
        store.activate(plan, previous=cfg, activated=cfg, now=t(1))
    store.activate(plan, previous=cfg, activated=plan.stage(cfg), now=t(1))
    with base._transaction() as db:
        db.execute("UPDATE mapped_receive SET checkpoint=? WHERE peer=?", (b"{}", str(A)))
    with pytest.raises(ContractError):
        MappedPeerStore(base).report(A, LOGICAL, now=t(1))


def test_real_tls_mixed_version_and_many_to_many(tmp_path: Path) -> None:
    from custom_components.ede.peer_transport import (
        LoopbackPeerServer,
        PeerTransportError,
        pull_once,
        pull_once_mapped,
    )
    from tests.test_peer_transport import ACTIVE, provider, read

    c_id = UUID("10000000-0000-4000-8000-000000000003")
    a = PeerStore.create(tmp_path / "a.db", identity=A, isolated=True)
    b = PeerStore.create(tmp_path / "b.db", identity=B, isolated=True)
    c = PeerStore.create(tmp_path / "c.db", identity=c_id, isolated=True)
    am, bm, cm = (MappedPeerStore.provision(x) for x in (a, b, c))
    ac, ak, ap, af = make_certificate(tmp_path, "a")
    cc, ck, cp, cf = make_certificate(tmp_path, "c")
    ab = a.pair_export(B, "127.0.0.1", frozenset({ACTIVE.input_id}))
    atoc = a.pair_export(c_id, "127.0.0.1", frozenset({ACTIVE.input_id}))
    cb = c.pair_export(B, "127.0.0.1", frozenset())
    calls = []

    def maps() -> tuple[LocalMappedOffer, ...]:
        calls.append("a")
        return (LocalMappedOffer(A, offer(20)), LocalMappedOffer(c_id, offer(99)))

    with (
        LoopbackPeerServer(
            a,
            ac,
            ak,
            provider(A, read(ACTIVE, True)),
            lambda: t(0),
            mapped_store=am,
            mapped_offers=maps,
        ) as sa,
        LoopbackPeerServer(
            c,
            cc,
            ck,
            lambda: (),
            lambda: t(0),
            mapped_store=cm,
            mapped_offers=lambda: (LocalMappedOffer(c_id, offer(25)),),
        ) as sc,
    ):
        b.pair_import(A, sa.origin, ab, ap, af)
        c.pair_import(A, sa.origin, atoc, ap, af)
        b.pair_import(c_id, sc.origin, cb, cp, cf)
        pull_once(b, A, now=t(0))
        pull_once(c, A, now=t(0))
        assert len(b.offered(A, now=t(0))) == 1
        with pytest.raises(PermissionError):
            pull_once_mapped(bm, A, now=t(0))
        bm.enable(A)
        with pytest.raises(PeerTransportError):
            pull_once_mapped(bm, A, now=t(0))
        assert calls == []  # v2 consent required on both sides before source read
        am.enable_export(B, frozenset({LOGICAL}))
        am.enable_export(c_id, frozenset())
        cm.enable_export(B, frozenset({LOGICAL}))
        cm.enable(A)
        bm.enable(c_id)
        pull_once_mapped(bm, A, now=t(0))
        pull_once_mapped(cm, A, now=t(0))
        pull_once_mapped(bm, c_id, now=t(0))
        assert [x.reading.value for x in bm.offered(A, now=t(0))] == [20]
        assert bm.offered(c_id, now=t(0))[0].reading.value == 25
        assert cm.offered(A, now=t(0)) == ()
        assert len(c.offered(A, now=t(0))) == 1  # v1 raw sharing unaffected
        cfg = load_configuration({"schema_version": 1, "revision": "receiver"})
        p1 = bm.accept(
            A,
            LOGICAL,
            bm.offered(A, now=t(0))[0].spec.revision,
            destination="input",
            maximum_age=120,
            now=t(0),
        )
        p2 = bm.accept(
            c_id,
            LOGICAL,
            bm.offered(c_id, now=t(0))[0].spec.revision,
            destination="mapped",
            maximum_age=120,
            now=t(0),
        )
        assert p1.local_id != p2.local_id
        first_config = p1.stage(cfg)
        bm.activate(p1, previous=cfg, activated=first_config, now=t(0))
        bm.activate(p2, previous=first_config, activated=p2.stage(first_config), now=t(0))
        am.revoke_export(B)
        with pytest.raises(PeerTransportError):
            pull_once_mapped(bm, A, now=t(1))
        assert bm.report(A, LOGICAL, now=t(1)) is None
        assert bm.report(c_id, LOGICAL, now=t(1)) is not None
        pull_once(b, A, now=t(1))
        assert len(b.offered(A, now=t(1))) == 1


def test_export_credential_rotation_requires_fresh_v2_consent(tmp_path: Path) -> None:
    from custom_components.ede.core.mapped_exchange import MappedSnapshot

    a = PeerStore.create(tmp_path / "a.db", identity=A, isolated=True)
    am = MappedPeerStore.provision(a)
    token = a.pair_export(B, "127.0.0.1", frozenset())
    am.enable_export(B, frozenset({LOGICAL}))

    def f() -> tuple[LocalMappedOffer, ...]:
        return (LocalMappedOffer(A, offer()),)

    first = am.export_snapshot(B, "127.0.0.1", token, f, now=t(0))
    assert MappedSnapshot.decode(first, sender=A, receiver=B, now=t(0)).sequence == 1
    token2 = a.pair_export(B, "127.0.0.1", frozenset())
    with pytest.raises(PermissionError):
        am.export_snapshot(B, "127.0.0.1", token2, f, now=t(1))
    with pytest.raises(PermissionError):
        am.export_snapshot(B, "127.0.0.1", token, f, now=t(1))
    am = MappedPeerStore(a)
    am.enable_export(B, frozenset({LOGICAL}))
    second = am.export_snapshot(B, "127.0.0.1", token2, f, now=t(1))
    assert MappedSnapshot.decode(second, sender=A, receiver=B, now=t(1)).sequence == 2


def test_legacy_server_has_no_v2_and_v1_stays_available(tmp_path: Path) -> None:
    from custom_components.ede.peer_transport import (
        LoopbackPeerServer,
        PeerTransportError,
        pull_once,
        pull_once_mapped,
    )
    from tests.test_peer_transport import ACTIVE, provider, read

    a = PeerStore.create(tmp_path / "a.db", identity=A, isolated=True)
    b = PeerStore.create(tmp_path / "b.db", identity=B, isolated=True)
    bm = MappedPeerStore.provision(b)
    cert, key, pem, pin = make_certificate(tmp_path, "old")
    token = a.pair_export(B, "127.0.0.1", frozenset({ACTIVE.input_id}))
    with LoopbackPeerServer(a, cert, key, provider(A, read(ACTIVE, True)), lambda: t(0)) as server:
        b.pair_import(A, server.origin, token, pem, pin)
        pull_once(b, A, now=t(0))
        raw = b.offered(A, now=t(0))[0]
        b.accept(A, raw.spec.input_id, raw.spec.revision, maximum_age_seconds=120, now=t(0))
        bm.enable(A)
        with pytest.raises(PeerTransportError, match="404"):
            pull_once_mapped(bm, A, now=t(1))
        assert b.usable(A, raw.spec.input_id, now=t(1)) is not None
        assert bm.offered(A, now=t(1)) == ()


def test_export_scope_and_rate_denied_before_projection(tmp_path: Path) -> None:
    from custom_components.ede.peer_store import PeerRateLimited

    a = PeerStore.create(tmp_path / "a.db", identity=A, isolated=True)
    with pytest.raises(ContractError):
        MappedPeerStore(a)
    am = MappedPeerStore.provision(a)
    with pytest.raises(PermissionError):
        am.enable_export(B, frozenset({LOGICAL}))
    token = a.pair_export(B, "127.0.0.1", frozenset())
    with pytest.raises(ContractError):
        am.enable_export(B, frozenset({"ede_input.temperature"}))
    am.enable_export(B, frozenset({LOGICAL}))

    def unexpected() -> tuple[LocalMappedOffer, ...]:
        pytest.fail("unauthorized projection was invoked")

    with pytest.raises(PermissionError):
        am.export_snapshot(B, "127.0.0.1", "not-a-token", unexpected, now=t(0))
    with pytest.raises(PermissionError):
        am.export_snapshot(B, "127.0.0.2", token, unexpected, now=t(0))
    with pytest.raises(PeerRateLimited):
        am.export_snapshot(B, "127.0.0.1", token, unexpected, now=t(0), allow_request=lambda: False)


def test_stale_generation_fence_and_bounded_export(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    from custom_components.ede.core.connections import MAX_READINGS

    base, store, _, pin = paired
    store.enable(A)
    item = offer()
    receive(store, pin, 1, 0, item)
    plan = store.accept(
        A, LOGICAL, item.spec.revision, destination="input", maximum_age=120, now=t(0)
    )
    cfg = load_configuration({"schema_version": 1, "revision": "receiver"})
    store.activate(plan, previous=cfg, activated=plan.stage(cfg), now=t(0))
    store.enable(A)  # idempotent same credential generation
    version = base.pull_configuration(A)[4]
    store.disconnect(A, now=t(1), expected_version=version - 1)
    assert store.report(A, LOGICAL, now=t(1)) is not None
    with pytest.raises(PermissionError):
        store.receive(
            A, payload(2, 1, item), now=t(1), expected_pin=pin, expected_version=version - 1
        )
    assert store.report(A, LOGICAL, now=t(1)) is not None
    with pytest.raises(ContractError):
        store.enable_export(A, frozenset(f"custom.test_{i}" for i in range(MAX_READINGS + 1)))


def test_active_binding_required_and_edit_invalidates_review(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    base, store, _, pin = paired
    store.enable(A)
    item = offer()
    receive(store, pin, 1, 0, item)
    plan = store.accept(
        A, LOGICAL, item.spec.revision, destination="mapped", maximum_age=120, now=t(0)
    )
    cfg = load_configuration({"schema_version": 1, "revision": "receiver"})
    active = plan.stage(cfg)
    assert store.report_bound(A, LOGICAL, active=active, now=t(0)) is None
    store.activate(plan, previous=cfg, activated=active, now=t(0))
    assert store.report_bound(A, LOGICAL, active=active, now=t(1)) is not None
    raw = active.to_dict()
    raw["revision"] = "unrelated-edit"
    for row in cast(list[dict[str, object]], raw["registered_inputs"]):
        row["display_name"] = "Local rename"
    changed = load_configuration(raw)
    assert store.report_bound(A, LOGICAL, active=changed, now=t(1)) is not None
    # Missing live configuration must revoke local acceptance rather than just hide it.
    assert store.report_bound(A, LOGICAL, active=cfg, now=t(1)) is None
    assert MappedPeerStore(base).report_bound(A, LOGICAL, active=active, now=t(2)) is None


def test_admin_status_separates_approval_freshness_and_config(
    paired: tuple[PeerStore, MappedPeerStore, str, str],
) -> None:
    base, store, _, pin = paired
    cfg = load_configuration({"schema_version": 1, "revision": "receiver"})
    assert store.status(active=cfg, now=t(0))[0]["mapped_receive_enabled"] is False
    store.enable(A)
    item = offer()
    receive(store, pin, 1, 0, item)
    r = store.status(active=cfg, now=t(0))[0]
    assert r["mapped_link_ok"] is True
    incoming = cast(list[dict[str, object]], r["mapped_incoming"])
    assert incoming[0]["approval"] == "unreviewed"
    assert incoming[0]["usable"] is False
    plan = store.accept(
        A, LOGICAL, item.spec.revision, destination="mapped", maximum_age=120, now=t(0)
    )
    assert (
        cast(list[dict[str, object]], store.status(active=cfg, now=t(0))[0]["mapped_incoming"])[0][
            "approval"
        ]
        == "pending"
    )
    active = plan.stage(cfg)
    store.activate(plan, previous=cfg, activated=active, now=t(0))
    v = cast(list[dict[str, object]], store.status(active=active, now=t(1))[0]["mapped_incoming"])[
        0
    ]
    assert v["approval"] == "approved" and v["usable"] is True
    v = cast(list[dict[str, object]], store.status(active=cfg, now=t(1))[0]["mapped_incoming"])[0]
    assert v["approval"] == "review_required" and v["usable"] is False
    expired = cast(
        list[dict[str, object]], store.status(active=active, now=t(21))[0]["mapped_incoming"]
    )[0]
    assert expired["approval"] == "approved" and expired["usable"] is False
    rendered = str(store.status(active=active, now=t(1)))
    assert base.pull_configuration(A)[1] not in rendered
