"""Bounded local history with atomic SQLite transactions and explicit recovery."""

import json
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol, cast

from .errors import EDEError
from .observation import require_aware

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_SECOND = timedelta(seconds=1)
_VERSION = 2
_MAX_PAYLOAD = 65_536
_PERSISTENT_KINDS = "'incident_active','diagnostic_key','monitoring_pause','cadence_override'"


def utc_us(at: datetime) -> int:
    require_aware(at, "history timestamp")
    return (at.astimezone(UTC) - _EPOCH) // timedelta.resolution


def from_us(value: int) -> datetime:
    return _EPOCH + value * timedelta.resolution


def duration_us(value: timedelta) -> int:
    return value // timedelta.resolution


class HistoryError(EDEError):
    """History is unreadable, unsupported or could not be written."""


@dataclass(frozen=True, slots=True)
class HistoryRecord:
    kind: str
    scope: str
    key: str
    start: int
    end: int
    data: dict[str, object]


class HistoryStore(Protocol):
    @property
    def floor(self) -> int | None: ...

    def write(self, records: Sequence[HistoryRecord]) -> None: ...

    def read(
        self,
        kind: str,
        scope: str | None = None,
        *,
        since: int | None = None,
        until: int | None = None,
        limit: int | None = None,
    ) -> tuple[HistoryRecord, ...]: ...

    def prune(self, at: datetime) -> None: ...

    def transaction(self) -> AbstractContextManager[None]: ...

    def get(self, kind: str, scope: str, key: str) -> HistoryRecord | None: ...

    def delete(self, kind: str, scope: str, key: str) -> None: ...


class SQLiteHistory:
    """Single-writer history for a config instance. Use an executor in an async adapter."""

    def __init__(
        self,
        path: Path | str,
        *,
        retention: timedelta = timedelta(days=90),
        max_records: int = 500_000,
    ) -> None:
        if retention < _SECOND or max_records < 1:
            raise ValueError("history requires positive retention and capacity")
        self.retention = retention
        self.max_records = max_records
        self._depth = 0
        try:
            self._db = sqlite3.connect(path)
        except sqlite3.DatabaseError as err:
            raise HistoryError("could not open assurance history") from err
        try:
            self._migrate()
        except (sqlite3.DatabaseError, HistoryError) as err:
            self.close()
            raise HistoryError("invalid or unsupported assurance history") from err

    def _migrate(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1, _VERSION):
            raise HistoryError("unsupported schema version")
        if self._db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise HistoryError("integrity check failed")
        with self._db:
            self._db.execute("BEGIN")
            if version == 0:
                self._db.execute(
                    "CREATE TABLE history(kind TEXT, scope TEXT, key TEXT, start INTEGER, "
                    "end INTEGER, data TEXT, PRIMARY KEY(kind, scope, key))"
                )
            if version < _VERSION:
                self._db.execute("CREATE TABLE history_floor(value INTEGER)")
                self._db.execute("CREATE INDEX history_time ON history(end)")
                self._db.execute(f"PRAGMA user_version = {_VERSION}")
            # Existing v2 stores remain readable by previous releases; this additive
            # partial index covers the exact prunable population without table lookups.
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS history_retained_time ON history(end) "
                f"WHERE kind NOT IN ({_PERSISTENT_KINDS})"
            )
            self._db.execute("SELECT kind, scope, key, start, end, data FROM history LIMIT 0")
            self._db.execute("SELECT value FROM history_floor LIMIT 0")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._depth:
            yield
            return
        try:
            with self._db:
                self._db.execute("BEGIN IMMEDIATE")
                self._depth = 1
                yield
        except sqlite3.DatabaseError as err:
            raise HistoryError("assurance history transaction failed") from err
        finally:
            self._depth = 0

    @property
    def floor(self) -> int | None:
        row = self._db.execute("SELECT value FROM history_floor").fetchone()
        return cast(int, row[0]) if row else None

    def write(self, records: Sequence[HistoryRecord]) -> None:
        rows = []
        for record in records:
            if record.end < record.start:
                raise HistoryError("history record ends before it begins")
            try:
                payload = json.dumps(record.data, allow_nan=False, separators=(",", ":"))
            except (ValueError, TypeError, RecursionError) as err:
                raise HistoryError("history record is not finite JSON") from err
            if len(payload) > _MAX_PAYLOAD:
                raise HistoryError("history record exceeds payload limit")
            rows.append((record.kind, record.scope, record.key, record.start, record.end, payload))
        with self.transaction():
            self._db.executemany(
                "INSERT INTO history VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(kind, scope, key) DO UPDATE SET "
                "start=excluded.start,end=excluded.end,data=excluded.data",
                rows,
            )

    def read(
        self,
        kind: str,
        scope: str | None = None,
        *,
        since: int | None = None,
        until: int | None = None,
        _key: str | None = None,
        limit: int | None = None,
    ) -> tuple[HistoryRecord, ...]:
        filters = ["kind=?"]
        args: list[str | int] = [kind]
        if scope is not None:
            filters.append("scope=?")
            args.append(scope)
        if _key is not None:
            filters.append("key=?")
            args.append(_key)
        if since is not None:
            filters.append("end>=?")
            args.append(since)
        if until is not None:
            filters.append("start<=?")
            args.append(until)
        condition = " AND ".join(filters)
        limit_clause = " LIMIT ?" if limit is not None else ""
        if limit is not None:
            args.append(limit)
        try:
            rows = self._db.execute(
                f"SELECT kind, scope, key, start, end, data FROM history WHERE {condition} "
                f"ORDER BY start, key{limit_clause}",
                args,
            )
            results = []
            for record_kind, record_scope, key, start, end, encoded in rows:
                data: object = json.loads(encoded)
                if not isinstance(data, dict) or end < start:
                    raise ValueError("invalid record")
                results.append(HistoryRecord(record_kind, record_scope, key, start, end, data))
        except (sqlite3.DatabaseError, ValueError, TypeError, RecursionError) as err:
            raise HistoryError("could not read assurance history") from err
        return tuple(results)

    def get(self, kind: str, scope: str, key: str) -> HistoryRecord | None:
        records = self.read(kind, scope, _key=key)
        return records[0] if records else None

    def prune(self, at: datetime) -> None:
        cutoff = utc_us(at) - duration_us(self.retention)
        with self.transaction():
            floor = self.floor
            if floor is not None:
                cutoff = max(floor, cutoff)
            capacity = self._db.execute(
                f"SELECT end FROM history WHERE kind NOT IN ({_PERSISTENT_KINDS}) "
                "ORDER BY end DESC "
                "LIMIT 1 OFFSET ?",
                (self.max_records,),
            ).fetchone()
            if capacity:
                cutoff = max(cutoff, capacity[0] + 1)
            self._db.execute(
                f"DELETE FROM history WHERE end < ? AND kind NOT IN ({_PERSISTENT_KINDS})",
                (cutoff,),
            )
            self._db.execute("DELETE FROM history_floor")
            self._db.execute("INSERT INTO history_floor VALUES (?)", (cutoff,))

    def delete(self, kind: str, scope: str, key: str) -> None:
        with self.transaction():
            self._db.execute(
                "DELETE FROM history WHERE kind=? AND scope=? AND key=?",
                (kind, scope, key),
            )

    @classmethod
    @contextmanager
    def read_snapshot(cls, path: Path, *, timeout: float = 2.0) -> Iterator[SQLiteHistory]:
        """Copy one consistent history snapshot without holding the observation worker.

        The live handle is read-only; bounded online backup yields between pages.
        Only the bounded copy holds a read lock; summaries run against the private copy.
        """
        deadline = time.monotonic() + timeout
        try:
            with TemporaryDirectory(prefix="ede-read-", dir=path.parent) as directory:
                target = Path(directory) / "snapshot.sqlite3"
                with (
                    closing(
                        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)
                    ) as source,
                    closing(sqlite3.connect(target)) as copy,
                ):
                    page_size = source.execute("PRAGMA page_size").fetchone()[0]
                    # Pin the source snapshot while copying. Without a read transaction,
                    # ongoing commits can restart SQLite's online backup indefinitely.
                    # The short copy budget releases this read lock before summarization.
                    source.execute("BEGIN")
                    source.execute("SELECT kind FROM history LIMIT 1").fetchone()

                    def check(_status: int, _remaining: int, total: int) -> None:
                        if time.monotonic() >= deadline or total * page_size > 512 * 1024 * 1024:
                            raise HistoryError("history snapshot exceeded its bounded read budget")

                    source.backup(copy, pages=128, progress=check, sleep=0.01)
                snapshot = cls(target)
                try:
                    snapshot._db.execute("PRAGMA query_only=ON")
                    yield snapshot
                finally:
                    snapshot.close()
        except (OSError, sqlite3.DatabaseError) as err:
            raise HistoryError("historical snapshot unavailable") from err

    def backup_to(self, destination: Path) -> None:
        """Create an independent recovery copy. An existing backup remains intact."""
        with destination.open("xb"):
            pass
        copy = sqlite3.connect(destination)
        try:
            self._db.backup(copy)
        finally:
            copy.close()

    def close(self) -> None:
        self._db.close()
