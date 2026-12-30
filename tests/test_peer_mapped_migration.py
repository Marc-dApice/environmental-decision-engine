"""Only synthetic v1 stores: rehearse backup, additive migration and fail-closed rollback."""

from contextlib import closing
from datetime import UTC, datetime
from os import O_CREAT, O_EXCL, O_WRONLY, close
from os import open as os_open
from pathlib import Path
from sqlite3 import Connection, connect
from uuid import uuid4

import pytest

from custom_components.ede.core.connections import LocalReading
from custom_components.ede.core.errors import ContractError
from custom_components.ede.peer_mapped_migrate import migrate, rollback_unactivated
from custom_components.ede.peer_mapped_store import MappedPeerStore, _create_mapped_schema
from custom_components.ede.peer_store import PeerStore
from tests.test_peer_transport import TEMP, A, B, make_certificate, read


def tables(db: Connection) -> dict[str, str]:
    return dict(db.execute("SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL"))


def healthy(db: Connection) -> None:
    assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def copy(source: Path, target: Path) -> None:
    """SQLite-consistent backup with exclusive file creation; never touch source."""
    with closing(connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        healthy(src)
        fd = os_open(target, O_CREAT | O_EXCL | O_WRONLY, 0o600)
        close(fd)
        with closing(connect(target)) as dst:
            src.backup(dst)
            healthy(dst)


def raw_rows(db: Connection) -> tuple[list[tuple[object, ...]], ...]:
    return tuple(
        db.execute(query).fetchall()
        for query in (
            "SELECT * FROM meta",
            "SELECT * FROM peer ORDER BY id",
            "SELECT * FROM accepted ORDER BY peer,input_id",
        )
    )


def rehearse(source: PeerStore, empty_reference: PeerStore, root: Path) -> tuple[Path, Path]:
    """Exercise the proposed migration on disposable synthetic copies only."""
    backup, candidate = root / "backup.db", root / "candidate.db"
    with closing(connect(source.path.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(connect(empty_reference.path.as_uri() + "?mode=ro", uri=True)) as reference:
            if tables(src) != tables(reference) or src.execute("SELECT * FROM meta").fetchall() != [
                (1, str(source.identity), 0)
            ]:
                raise ContractError("incompatible normal v1 schema or identity")
        before = raw_rows(src)
        healthy(src)
    if backup.exists() or candidate.exists():
        raise FileExistsError("copy destination already exists")
    copy(source.path, backup)
    copy(backup, candidate)
    with closing(connect(candidate)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        try:
            _create_mapped_schema(db)
            assert raw_rows(db) == before
            assert db.execute("SELECT version FROM mapped_meta").fetchall() == [(2,)]
            for name in ("mapped_export", "mapped_receive", "mapped_export_review"):
                assert db.execute(f"SELECT COUNT(*) FROM {name}").fetchone() == (0,)
            healthy(db)
            db.commit()
        except BaseException:
            db.rollback()
            raise
    return backup, candidate


def test_normal_copy_additive_v2_and_rollback_requires_repair(tmp_path: Path) -> None:
    _, _, cert, pin = make_certificate(tmp_path, "synthetic")
    source = PeerStore.create(tmp_path / "normal.db", identity=B)
    publisher = PeerStore.create(tmp_path / "publisher.db", identity=A)
    reference = PeerStore.create(tmp_path / "reference.db", identity=B)
    name = TEMP.input_id
    token = publisher.pair_export(B, "192.168.7.6", frozenset({name}))
    source.pair_import(A, "https://192.168.7.5:8446", token, cert, pin)
    reverse_token = source.pair_export(A, "192.168.7.5", frozenset({name}))
    version = source.pull_configuration(A)[4]
    now = datetime.now(UTC)
    payload = publisher.export_snapshot(
        B, "192.168.7.6", token, lambda: (LocalReading(A, read(TEMP, 7)),), now=now
    )
    source.receive(A, payload, now=now, expected_pin=pin, expected_version=version)
    source.accept(A, name, TEMP.revision, maximum_age_seconds=120, now=now)
    original = source.path.read_bytes()
    backup, candidate = rehearse(source, reference, tmp_path)
    current = PeerStore(candidate, identity=B)
    assert current.accepted_reading(A, name, now=now) == source.accepted_reading(A, name, now=now)
    assert current.accepted_reading(A, name, now=now) is not None
    with pytest.raises(ContractError, match="isolated-only"):
        MappedPeerStore(current)
    with pytest.raises(ContractError, match="isolated-only"):
        MappedPeerStore.provision(current)
    rollback = tmp_path / "rollback.db"
    copy(backup, rollback)
    restored = PeerStore(rollback, identity=B)
    with restored._transaction() as db:
        before = db.execute("SELECT send_sequence,recv_sequence FROM peer").fetchall()
    restored.revoke(A, exporting=True, receiving=True)
    assert restored.accepted_reading(A, name, now=now) is None
    with pytest.raises(PermissionError):
        restored.export_snapshot(A, "192.168.7.5", reverse_token, lambda: (), now=now)
    with restored._transaction() as db:
        assert db.execute("SELECT send_sequence,recv_sequence FROM peer").fetchall() == before
        assert db.execute("SELECT pull_version FROM peer").fetchall() == [(version + 1,)]
        assert not db.execute("SELECT * FROM accepted").fetchall()
    assert source.path.read_bytes() == original
    assert PeerStore(backup, identity=B).accepted_reading(A, name, now=now) is not None


@pytest.mark.parametrize("invalid", ["version", "identity", "unexpected_table", "existing_copy"])
def test_migration_rehearsal_rejects_invalid_source_or_destination(
    tmp_path: Path, invalid: str
) -> None:
    source = PeerStore.create(tmp_path / "normal.db", identity=B)
    reference = PeerStore.create(tmp_path / "reference.db", identity=B)
    with source._transaction() as db:
        if invalid == "version":
            db.execute("UPDATE meta SET version=99")
        elif invalid == "identity":
            db.execute("UPDATE meta SET identity=?", (str(A),))
        elif invalid == "unexpected_table":
            db.execute("CREATE TABLE unsupported(x)")
    target = tmp_path / "candidate.db"
    if invalid == "existing_copy":
        target.write_bytes(b"untouched")
    original = source.path.read_bytes()
    with pytest.raises(FileExistsError if invalid == "existing_copy" else ContractError):
        rehearse(source, reference, tmp_path)
    assert not (tmp_path / "backup.db").exists()
    if invalid == "existing_copy":
        assert target.read_bytes() == b"untouched"
    else:
        assert not target.exists()
    assert source.path.read_bytes() == original


def test_explicit_normal_receive_only_migration(tmp_path: Path) -> None:
    base = PeerStore.create(tmp_path / "normal-live-synthetic.db", identity=B)
    backup = tmp_path / "backup.db"
    assert MappedPeerStore.open_pilot(base) is None
    with pytest.raises(ContractError):
        migrate(base, expected_identity=uuid4(), backup=backup)
    assert not backup.exists()
    migrate(base, expected_identity=B, backup=backup)
    restored = PeerStore(backup, identity=B)
    assert MappedPeerStore.open_pilot(restored) is None
    pilot = MappedPeerStore.open_pilot(base)
    assert pilot is not None and pilot.receive_only
    with pytest.raises(PermissionError, match="receive-only"):
        pilot.enable_export(A, frozenset())
    with pytest.raises(PermissionError, match="receive-only"):
        pilot.preview_export(A, {}, now=datetime.now(UTC))
    with pytest.raises(ContractError):
        migrate(base, expected_identity=B, backup=tmp_path / "another.db")
    assert not (tmp_path / "another.db").exists()
    with base._transaction() as db:
        db.execute("UPDATE mapped_pilot SET mode='unknown'")
    with pytest.raises(ContractError, match="not authorized"):
        MappedPeerStore.open_pilot(base)


def test_rollback_unused_pilot_preserves_new_raw_watermarks(tmp_path: Path) -> None:
    base = PeerStore.create(tmp_path / "normal.db", identity=B)
    backup = tmp_path / "before.db"
    migrate(base, expected_identity=B, backup=backup)
    with base._transaction() as db:
        db.execute(
            "INSERT INTO peer(id,send_sequence,recv_sequence) VALUES (?,?,?)", (str(A), 8, 11)
        )
        after = raw_rows(db)
    rollback_unactivated(base, expected_identity=B, backup=backup)
    assert MappedPeerStore.open_pilot(base) is None
    with base._transaction() as db:
        assert raw_rows(db) == after
    assert MappedPeerStore.open_pilot(PeerStore(backup, identity=B)) is None


def test_rollback_refuses_used_pilot(tmp_path: Path) -> None:
    base = PeerStore.create(tmp_path / "normal.db", identity=B)
    backup = tmp_path / "before.db"
    migrate(base, expected_identity=B, backup=backup)
    with base._transaction() as db:
        db.execute("INSERT INTO peer(id) VALUES (?)", (str(A),))
        db.execute("INSERT INTO mapped_receive VALUES (?,?,?,?,?)", (str(A), 1, 0, 0, b"opaque"))
    with pytest.raises(ContractError, match="coordinated recovery"):
        rollback_unactivated(base, expected_identity=B, backup=backup)
    assert MappedPeerStore.open_pilot(base) is not None
