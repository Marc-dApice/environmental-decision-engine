"""Durable, scoped peer state for the EDE connection reference transport.

Called only by a trusted local owner or adapter; no remote configuration API.
No automatic database creation on open. Secrets remain in a private store.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from ipaddress import ip_address
from json import dumps, loads
from os import O_CREAT, O_EXCL, O_WRONLY, close
from os import open as os_open
from pathlib import Path
from secrets import token_urlsafe
from sqlite3 import Connection, connect
from urllib.parse import urlsplit
from uuid import UUID

from .core.connections import (
    IncomingInputs,
    LocalReading,
    PeerSnapshot,
    SharedReading,
    build_snapshot,
    lan_endpoint,
)
from .core.errors import ContractError
from .core.identifiers import validate_dotted_identifier
from .core.normalization import SourceReport

MAX_PEERS = 32
MAX_SEQUENCE = 2**63 - 1


def _valid_peer(peer: UUID, identity: UUID) -> None:
    if peer == identity or peer.version != 4:
        raise ContractError("invalid peer identity")


def _token(raw: str) -> str:
    if (
        not isinstance(raw, str)
        or len(raw) != 43
        or not all(ch.isascii() and (ch.isalnum() or ch in "-_") for ch in raw)
    ):
        raise ContractError("invalid scoped credential")
    return raw


def _digest(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()


class PeerRateLimited(ContractError):
    """A paired requester exceeded the configured transport cadence."""


@dataclass(frozen=True, slots=True)
class AcceptedPeerReading:
    reading: SharedReading
    local_id: str
    received_at: datetime
    valid_until: datetime

    def source_report(self) -> SourceReport:
        """Preserve source observation time and confidence, never substitute poll time."""
        return SourceReport(
            value=self.reading.value,
            unit=self.reading.spec.unit,
            received_at=self.received_at,
            observed_at=self.reading.observed_at,
            valid_until=self.valid_until,
            status=self.reading.status,
            provenance=self.reading.provenance,
            quality=self.reading.quality,
            confidence=self.reading.confidence,
            reported_entity_id="ede_peer." + self.local_id.split(".", 1)[1],
        )


class PeerStore:
    """SQLite transactions bind approval, sharing, replay and revocation to one peer.

    The owner must protect the config directory (including SQLite sidecars).
    The reference store is not an HA integration lifecycle implementation.
    """

    def __init__(self, path: Path, *, identity: UUID, isolated: bool = False) -> None:
        self.path = path.resolve()
        self.identity = identity
        self.isolated = isolated
        if not self.path.is_file():
            raise ContractError("peer database missing; re-pair required")
        with self._transaction() as db:
            if db.execute("SELECT version, identity, isolated FROM meta").fetchall() != [
                (1, str(identity), int(isolated))
            ]:
                raise ContractError("peer store identity or version mismatch")

    @classmethod
    def create(cls, path: Path, *, identity: UUID, isolated: bool = False) -> PeerStore:
        if identity.version != 4:
            raise ContractError("invalid local identity")
        # Explicit provisioning, never overwrite or recreate after corruption.
        fd = os_open(path, O_CREAT | O_EXCL | O_WRONLY, 0o600)
        close(fd)
        db = connect(path)
        try:
            db.executescript("""
                CREATE TABLE meta (version INTEGER NOT NULL, identity TEXT NOT NULL,
                                  isolated INTEGER NOT NULL);
                CREATE TABLE peer (
                  id TEXT PRIMARY KEY, display_name TEXT NOT NULL DEFAULT 'Unnamed peer',
                  export_hash TEXT, export_ip TEXT, export_expires TEXT,
                  share_ids TEXT NOT NULL DEFAULT '[]',
                  send_sequence INTEGER NOT NULL DEFAULT 0,
                  pull_token TEXT, endpoint TEXT, certificate TEXT, pin TEXT,
                  pull_version INTEGER NOT NULL DEFAULT 0,
                  recv_sequence INTEGER NOT NULL DEFAULT 0,
                  snapshot BLOB, receipt TEXT, link_valid INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE accepted (
                  peer TEXT NOT NULL REFERENCES peer(id), input_id TEXT NOT NULL,
                  revision TEXT NOT NULL, max_age INTEGER NOT NULL,
                  PRIMARY KEY(peer, input_id)
                );
            """)
            db.execute("INSERT INTO meta VALUES (1, ?, ?)", (str(identity), int(isolated)))
            db.commit()
        finally:
            db.close()
        return cls(path, identity=identity, isolated=isolated)

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        # mode=rw prevents implicit sqlite creation, including after deletion.
        db = connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _ensure_peer(self, db: Connection, peer: UUID) -> None:
        _valid_peer(peer, self.identity)
        if db.execute("SELECT 1 FROM peer WHERE id=?", (str(peer),)).fetchone() is None:
            if db.execute("SELECT count(*) FROM peer").fetchone()[0] >= MAX_PEERS:
                raise ContractError("peer limit reached; review pairings")
            db.execute("INSERT INTO peer(id) VALUES (?)", (str(peer),))

    def set_peer_name(self, peer: UUID, name: str) -> None:
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ContractError("invalid peer display name")
        with self._transaction() as db:
            if (
                db.execute(
                    "UPDATE peer SET display_name=? WHERE id=?",
                    (name.strip(), str(peer)),
                ).rowcount
                != 1
            ):
                raise ContractError("unknown peer")

    def overview(self) -> tuple[dict[str, object], ...]:
        """Local admin presentation projection; never accesses credential columns."""
        with self._transaction() as db:
            records = db.execute(
                """SELECT id,display_name,export_hash IS NOT NULL,pull_token IS NOT NULL,
                endpoint,pin,share_ids,receipt,link_valid FROM peer ORDER BY display_name,id"""
            ).fetchall()
            return tuple(
                {
                    "peer_id": identity,
                    "display_name": name,
                    "sharing": bool(sharing),
                    "receiving": bool(receiving),
                    "endpoint": endpoint,
                    "fingerprint": pin,
                    "shared_input_ids": loads(shares),
                    "last_successful_sync": receipt,
                    "last_sync_ok": bool(link_valid),
                }
                for (
                    identity,
                    name,
                    sharing,
                    receiving,
                    endpoint,
                    pin,
                    shares,
                    receipt,
                    link_valid,
                ) in records
            )

    def _route(self, origin: str) -> str:
        if self.isolated:
            route = urlsplit(origin)
            try:
                if (
                    route.hostname == "127.0.0.1"
                    and route.port is not None
                    and 1 <= route.port <= 65535
                    and origin == f"https://127.0.0.1:{route.port}"
                ):
                    return origin
            except ValueError as exc:
                raise ContractError("invalid isolated route") from exc
            raise ContractError("isolated transport is loopback only")
        return lan_endpoint(origin)

    def _address(self, address: str) -> str:
        try:
            ip = ip_address(address)
        except ValueError as exc:
            raise ContractError("invalid peer address") from exc
        if self.isolated:
            if str(ip) != "127.0.0.1":
                raise ContractError("isolated transport is loopback only")
        else:
            host = f"[{ip}]" if ip.version == 6 else str(ip)
            lan_endpoint(f"https://{host}:443")
        if str(ip) != address:
            raise ContractError("noncanonical peer address")
        return address

    @staticmethod
    def _shares(share_ids: frozenset[str]) -> str:
        if len(share_ids) > 200:
            raise ContractError("too many shared inputs")
        for item in share_ids:
            validate_dotted_identifier(item)
            if not item.startswith("ede_input.") or item.startswith("ede_input.peer_"):
                raise ContractError("only local registered inputs may be shared")
        return dumps(sorted(share_ids))

    def update_shares(self, peer: UUID, share_ids: frozenset[str]) -> None:
        shares = self._shares(share_ids)
        with self._transaction() as db:
            if (
                db.execute(
                    "UPDATE peer SET share_ids=? WHERE id=? AND export_hash IS NOT NULL",
                    (shares, str(peer)),
                ).rowcount
                != 1
            ):
                raise PermissionError("peer not paired for exporting")

    def pair_export(self, peer: UUID, address: str, share_ids: frozenset[str]) -> str:
        """Owner creates or rotates a receiver's scoped credential; returned once."""
        address = self._address(address)
        shares = self._shares(share_ids)
        credential = token_urlsafe(32)
        with self._transaction() as db:
            self._ensure_peer(db, peer)
            db.execute(
                "UPDATE peer SET export_hash=?, export_ip=?, share_ids=?, "
                "export_expires=? WHERE id=?",
                (
                    _digest(credential),
                    address,
                    shares,
                    (datetime.now(UTC) + timedelta(days=90)).isoformat(),
                    str(peer),
                ),
            )
        return credential

    def pair_import(
        self,
        peer: UUID,
        origin: str,
        credential: str,
        certificate_pem: str,
        fingerprint: str,
    ) -> None:
        """Owner verifies the independent fingerprint before enrolling the remote publisher."""
        import ssl

        route = self._route(origin)
        if not isinstance(certificate_pem, str) or len(certificate_pem) > 16384:
            raise ContractError("invalid peer certificate")
        try:
            certificate = ssl.PEM_cert_to_DER_cert(certificate_pem)
        except ValueError as exc:
            raise ContractError("invalid peer certificate") from exc
        if (
            len(certificate_pem) > 16384
            or len(fingerprint) != 64
            or not compare_digest(sha256(certificate).hexdigest(), fingerprint)
        ):
            raise ContractError("certificate fingerprint mismatch")
        with self._transaction() as db:
            self._ensure_peer(db, peer)
            db.execute(
                """UPDATE peer SET pull_token=?, endpoint=?, certificate=?, pin=?,
                snapshot=NULL, receipt=NULL, link_valid=0,
                pull_version=pull_version+1 WHERE id=?""",
                (_token(credential), route, certificate_pem, fingerprint, str(peer)),
            )
            # A new pairing/rotation is a new consent decision. Replay watermark survives.
            db.execute("DELETE FROM accepted WHERE peer=?", (str(peer),))

    def export_snapshot(
        self,
        peer: UUID,
        address: str,
        token: str,
        candidates: Callable[[], tuple[LocalReading, ...]],
        *,
        now: datetime,
        allow_request: Callable[[], bool] = lambda: True,
    ) -> bytes:
        """Authenticate by paired identity, exact source address and scoped secret."""
        try:
            token_hash = _digest(_token(token))
        except ContractError:
            raise PermissionError("peer authentication failed") from None
        with self._transaction() as db:
            row = db.execute(
                "SELECT export_hash,export_ip,share_ids,send_sequence,export_expires "
                "FROM peer WHERE id=?",
                (str(peer),),
            ).fetchone()
            if (
                row is None
                or row[0] is None
                or not compare_digest(row[0], token_hash)
                or row[1] != address
                or row[4] is None
                or now >= datetime.fromisoformat(row[4])
            ):
                raise PermissionError("peer authentication failed")
            if not allow_request():
                raise PeerRateLimited("peer rate limited")
            sequence = row[3] + 1
            if sequence > MAX_SEQUENCE:
                raise ContractError("sequence exhausted")
            payload = build_snapshot(
                self.identity,
                peer,
                sequence,
                frozenset(loads(row[2])),
                candidates(),
                now=now,
            )
            db.execute("UPDATE peer SET send_sequence=? WHERE id=?", (sequence, str(peer)))
            return payload

    def pull_configuration(self, peer: UUID) -> tuple[str, str, str, str, int]:
        """Trusted local adapter only; never expose this tuple in diagnostics or UI."""
        with self._transaction() as db:
            row = db.execute(
                "SELECT endpoint,pull_token,certificate,pin,pull_version FROM peer WHERE id=?",
                (str(peer),),
            ).fetchone()
            if row is None or any(part is None for part in row):
                raise PermissionError("peer not paired for receiving")
            return (str(row[0]), str(row[1]), str(row[2]), str(row[3]), int(row[4]))

    def receive(
        self,
        peer: UUID,
        payload: bytes,
        *,
        now: datetime,
        expected_pin: str,
        expected_version: int,
    ) -> None:
        """Only the authenticated transport calls this; recheck pairing before commit."""
        snapshot = PeerSnapshot.decode(
            payload,
            authenticated_sender=peer,
            receiver=self.identity,
            now=now,
        )
        with self._transaction() as db:
            row = db.execute(
                "SELECT pull_token,pin,recv_sequence,snapshot,pull_version FROM peer WHERE id=?",
                (str(peer),),
            ).fetchone()
            if (
                row is None
                or row[0] is None
                or row[1] != expected_pin
                or row[4] != expected_version
            ):
                raise PermissionError("peer pairing changed")
            if snapshot.sequence <= row[2]:
                raise ContractError("replayed or out-of-order snapshot")
            if row[3] is not None:
                model = IncomingInputs(self.identity)
                model.enable_peer(peer)
                model.receive(row[3], authenticated_sender=peer, now=now)
                model.receive(payload, authenticated_sender=peer, now=now)
            # Invalidate consent for any absent or changed specification atomically.
            revisions = {r.spec.input_id: r.spec.revision for r in snapshot.readings}
            for name, revision in db.execute(
                "SELECT input_id,revision FROM accepted WHERE peer=?",
                (str(peer),),
            ).fetchall():
                if revisions.get(name) != revision:
                    db.execute(
                        "DELETE FROM accepted WHERE peer=? AND input_id=?",
                        (str(peer), name),
                    )
            db.execute(
                "UPDATE peer SET recv_sequence=?, snapshot=?, receipt=?, link_valid=1 WHERE id=?",
                (snapshot.sequence, payload, now.isoformat(), str(peer)),
            )

    def offered(self, peer: UUID, *, now: datetime) -> tuple[SharedReading, ...]:
        with self._transaction() as db:
            row = db.execute(
                "SELECT snapshot FROM peer WHERE id=? AND pull_token IS NOT NULL",
                (str(peer),),
            ).fetchone()
            if row is None or row[0] is None:
                return ()
            return PeerSnapshot.decode(
                row[0],
                authenticated_sender=peer,
                receiver=self.identity,
                now=now,
            ).readings

    def accept(
        self,
        peer: UUID,
        name: str,
        revision: str,
        *,
        maximum_age_seconds: int,
        now: datetime,
    ) -> str:
        with self._transaction() as db:
            row = db.execute(
                "SELECT snapshot FROM peer WHERE id=? AND pull_token IS NOT NULL",
                (str(peer),),
            ).fetchone()
            if row is None or row[0] is None:
                raise ContractError("incoming specification missing")
            model = IncomingInputs(self.identity)
            model.enable_peer(peer)
            model.receive(row[0], authenticated_sender=peer, now=now)
            local = model.accept(peer, name, revision, maximum_age_seconds=maximum_age_seconds)
            db.execute(
                "INSERT OR REPLACE INTO accepted VALUES (?,?,?,?)",
                (str(peer), name, revision, maximum_age_seconds),
            )
            return local

    def accepted_reading(
        self,
        peer: UUID,
        name: str,
        *,
        now: datetime,
    ) -> AcceptedPeerReading | None:
        with self._transaction() as db:
            row = db.execute(
                "SELECT snapshot,receipt,link_valid FROM peer "
                "WHERE id=? AND pull_token IS NOT NULL",
                (str(peer),),
            ).fetchone()
            approval = db.execute(
                "SELECT revision,max_age FROM accepted WHERE peer=? AND input_id=?",
                (str(peer), name),
            ).fetchone()
            if row is None or row[0] is None or row[1] is None or not row[2] or approval is None:
                return None
            # Link receipt is a separate upper bound, never a replacement for observation time.
            age = now - datetime.fromisoformat(row[1])
            if not timedelta(0) <= age <= timedelta(seconds=90):
                return None
            model = IncomingInputs(self.identity)
            model.enable_peer(peer)
            model.receive(row[0], authenticated_sender=peer, now=now)
            model.accept(peer, name, approval[0], maximum_age_seconds=approval[1])
            reading = model.usable(peer, name, now=now)
            if reading is None or reading.observed_at is None:
                return None
            receipt = datetime.fromisoformat(row[1])
            if reading.observed_at > receipt:
                # A tolerated clock skew is not proof of an observation before receipt.
                return None
            expiry = min(
                reading.observed_at
                + timedelta(
                    seconds=min(reading.spec.maximum_age_seconds, approval[1]),
                ),
                receipt + timedelta(seconds=90),
            )
            return AcceptedPeerReading(
                reading,
                model.local_identifier(peer, name),
                receipt,
                expiry,
            )

    def usable(self, peer: UUID, name: str, *, now: datetime) -> SharedReading | None:
        accepted = self.accepted_reading(peer, name, now=now)
        return accepted.reading if accepted is not None else None

    def approved(self, peer: UUID, name: str, revision: str) -> bool:
        with self._transaction() as db:
            return (
                db.execute(
                    "SELECT 1 FROM accepted WHERE peer=? AND input_id=? AND revision=?",
                    (str(peer), name, revision),
                ).fetchone()
                is not None
            )

    def reject(self, peer: UUID, name: str) -> None:
        with self._transaction() as db:
            db.execute("DELETE FROM accepted WHERE peer=? AND input_id=?", (str(peer), name))

    def invalidate_link(self, peer: UUID, *, expected_version: int) -> None:
        """Withhold on failed transport without letting an old connection disable a new pairing."""
        with self._transaction() as db:
            db.execute(
                "UPDATE peer SET link_valid=0 WHERE id=? AND pull_version=?",
                (str(peer), expected_version),
            )

    def revoke(self, peer: UUID, *, exporting: bool, receiving: bool) -> None:
        with self._transaction() as db:
            if exporting:
                db.execute(
                    "UPDATE peer SET export_hash=NULL,export_ip=NULL,export_expires=NULL, "
                    "share_ids='[]' WHERE id=?",
                    (str(peer),),
                )
            if receiving:
                db.execute(
                    """UPDATE peer SET pull_token=NULL,endpoint=NULL,certificate=NULL,
                    pin=NULL,snapshot=NULL,receipt=NULL,link_valid=0,
                    pull_version=pull_version+1 WHERE id=?""",
                    (str(peer),),
                )
                db.execute("DELETE FROM accepted WHERE peer=?", (str(peer),))
            # Deliberately retain the peer row and both high watermarks.
