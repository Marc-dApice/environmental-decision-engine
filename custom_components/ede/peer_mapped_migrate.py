"""Owner-scoped, offline migration of exactly one normal sandbox receive-only store."""

import os
import tempfile
from contextlib import closing
from pathlib import Path
from sqlite3 import Connection, connect
from uuid import UUID

from .core.errors import ContractError
from .peer_mapped_store import MappedPeerStore, _create_mapped_schema
from .peer_store import PeerStore


def _schema(db: Connection) -> list[tuple[object, ...]]:
    return db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
    ).fetchall()


def _raw(db: Connection) -> tuple[list[tuple[object, ...]], ...]:
    return tuple(
        db.execute(q).fetchall()
        for q in (
            "SELECT * FROM meta",
            "SELECT * FROM peer ORDER BY id",
            "SELECT * FROM accepted ORDER BY peer,input_id",
        )
    )


def _verify(db: Connection) -> None:
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchall()
    ):
        raise ContractError("peer database integrity check failed")


def migrate(base: PeerStore, *, expected_identity: UUID, backup: Path) -> None:
    """Requires stopped HA; exclusive backup then atomic additive change to one store."""
    if base.isolated or base.identity != expected_identity:
        raise ContractError("not the explicitly approved normal sandbox identity")
    if base.path == backup.resolve() or backup.exists():
        raise ContractError("backup must be new and separate")
    with tempfile.TemporaryDirectory() as temp:
        ref = PeerStore.create(Path(temp) / "reference.db", identity=expected_identity)
        with closing(connect(ref.path)) as reference:
            schema = _schema(reference)
    # An exclusive file never overwrites an existing backup; no secrets printed.
    with closing(connect(base.path.as_uri() + "?mode=ro", uri=True)) as src:
        if _schema(src) != schema or src.execute("SELECT * FROM meta").fetchall() != [
            (1, str(expected_identity), 0)
        ]:
            raise ContractError("incompatible v1 schema or identity")
        _verify(src)
        before = _raw(src)
        if src.execute("SELECT 1 FROM peer WHERE export_hash IS NOT NULL").fetchone():
            raise ContractError("sandbox store has an existing export; review scope")
        fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        with closing(connect(backup)) as dst:
            src.backup(dst)
            _verify(dst)
            if _raw(dst) != before or _schema(dst) != schema:
                raise ContractError("backup comparison failed")
    with base._transaction() as db:
        if _raw(db) != before or _schema(db) != schema:
            raise ContractError("store changed after backup; stop HA and retry")
        _create_mapped_schema(db)
        db.execute("CREATE TABLE mapped_pilot(identity TEXT NOT NULL,mode TEXT NOT NULL)")
        db.execute(
            "INSERT INTO mapped_pilot VALUES (?,?)",
            (str(expected_identity), "sandbox_receive_only"),
        )
        if _raw(db) != before:
            raise ContractError("migration altered raw state")
        _verify(db)
    if MappedPeerStore.open_pilot(base) is None:
        raise ContractError("pilot marker verification failed")


def rollback_unactivated(base: PeerStore, *, expected_identity: UUID, backup: Path) -> None:
    """Remove the unused pilot only; never restore stale v1 credentials or watermarks.

    Requires HA entry unloaded and verified no newly imported mapped config.
    Fails if any v2 operation created persistent state; owner-reviewed recovery
    then requires coordinated config cleanup and reciprocal re-pair.
    """
    if base.isolated or base.identity != expected_identity:
        raise ContractError("not the explicitly approved normal sandbox identity")
    if not backup.is_file() or backup.resolve() == base.path:
        raise ContractError("verified original v1 backup required")
    with closing(connect(backup.as_uri() + "?mode=ro", uri=True)) as db:
        _verify(db)
        if db.execute("SELECT * FROM meta").fetchall() != [(1, str(expected_identity), 0)]:
            raise ContractError("rollback backup identity mismatch")
        original_schema = _schema(db)
    with base._transaction() as db:
        _verify(db)
        if db.execute("SELECT identity,mode FROM mapped_pilot").fetchall() != [
            (str(expected_identity), "sandbox_receive_only")
        ] or db.execute("SELECT version FROM mapped_meta").fetchall() != [(2,)]:
            raise ContractError("unknown pilot state")
        for name in ("mapped_export_review", "mapped_export", "mapped_receive"):
            if db.execute(f"SELECT 1 FROM {name}").fetchone():
                raise ContractError("mapped pilot was used; coordinated recovery required")
        before = _raw(db)
        for name in (
            "mapped_export_review",
            "mapped_export",
            "mapped_receive",
            "mapped_meta",
            "mapped_pilot",
        ):
            db.execute(f"DROP TABLE {name}")
        if _raw(db) != before or _schema(db) != original_schema:
            raise ContractError("rollback changed v1 state or preserved unexpected schema")
        _verify(db)
