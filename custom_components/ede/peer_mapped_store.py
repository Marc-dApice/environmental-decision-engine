"""Isolated durable Phase 2 store; no HA configuration or listener changes.

An additive local store keeps v2 sequence, evidence watermarks and reviewed
import plans separate from the existing v1 wire/approval records. Pairing
rotation/revocation fails closed; no automatic enrolment or migration.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from json import dumps, loads
from re import fullmatch
from sqlite3 import Connection, OperationalError
from typing import Any
from uuid import UUID

from .core.configuration import EDEConfiguration
from .core.connections import MAX_BYTES, MAX_READINGS, _canonical, _integer
from .core.errors import ContractError
from .core.identifiers import validate_dotted_identifier
from .core.mapped_exchange import (
    ImportPlan,
    LocalMappedOffer,
    MappedInbox,
    MappedOffer,
    build_mapped_snapshot,
)
from .core.normalization import SourceReport
from .core.observation import ObservationStatus, require_aware
from .peer_mapped_binding import binding_matches
from .peer_store import MAX_SEQUENCE, PeerRateLimited, PeerStore, _digest, _token

MAX_CHECKPOINT = MAX_BYTES * 4


def _create_mapped_schema(db: Connection) -> None:
    """Add tables inside caller-owned transaction; never authorise activation."""
    db.execute("CREATE TABLE mapped_meta(version INTEGER NOT NULL)")
    db.execute("INSERT INTO mapped_meta VALUES (2)")
    db.execute("""CREATE TABLE mapped_receive (
        peer TEXT PRIMARY KEY REFERENCES peer(id),
        pull_version INTEGER NOT NULL, enabled INTEGER NOT NULL,
        sequence INTEGER NOT NULL DEFAULT 0,
        checkpoint BLOB NOT NULL
    )""")
    db.execute("""CREATE TABLE mapped_export (
        peer TEXT PRIMARY KEY REFERENCES peer(id),
        export_hash TEXT NOT NULL,
        enabled INTEGER NOT NULL,
        sequence INTEGER NOT NULL DEFAULT 0,
        shares TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE mapped_export_review (
        peer TEXT NOT NULL REFERENCES peer(id), logical TEXT NOT NULL,
        revision TEXT NOT NULL, PRIMARY KEY(peer,logical)
    )""")


class MappedPeerStore:
    """Explicitly provision only in a disposable PeerStore (no live migration)."""

    def __init__(self, base: PeerStore, *, pilot: bool = False) -> None:
        if not base.isolated and not pilot:
            raise ContractError("mapped receiver candidate is isolated-only")
        self.base = base
        self.receive_only = not base.isolated
        try:
            with base._transaction() as db:
                if self.receive_only and db.execute(
                    "SELECT identity,mode FROM mapped_pilot"
                ).fetchall() != [(str(base.identity), "sandbox_receive_only")]:
                    raise ContractError("normal mapped store pilot not authorized")
                if db.execute("SELECT version FROM mapped_meta").fetchall() != [(2,)]:
                    raise ContractError("mapped checkpoint schema mismatch")
        except OperationalError as exc:
            raise ContractError("mapped receiver not provisioned") from exc

    @classmethod
    def open_pilot(cls, base: PeerStore) -> MappedPeerStore | None:
        """Only a separately migrated, explicitly marked normal store is eligible."""
        if base.isolated:
            return None
        with base._transaction() as db:
            if (
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mapped_pilot'"
                ).fetchone()
                is None
            ):
                return None
        return cls(base, pilot=True)

    @classmethod
    def provision(cls, base: PeerStore) -> MappedPeerStore:
        if not base.isolated:
            raise ContractError("mapped receiver candidate is isolated-only")
        with base._transaction() as db:
            _create_mapped_schema(db)
        return cls(base)

    def enable_export(self, peer: UUID, shares: frozenset[str]) -> None:
        """Isolated reference sharing; native route requires exact reviewed revisions."""
        self._enable_export(peer, shares, {})

    @staticmethod
    def _review_token(
        db: Connection, peer: UUID, revisions: Mapping[str, str], now: datetime
    ) -> str:
        require_aware(now, "now")
        if any(
            not isinstance(rev, str) or not fullmatch(r"[0-9a-f]{64}", rev)
            for rev in revisions.values()
        ):
            raise ContractError("invalid reviewed mapped revision")
        pair = db.execute(
            "SELECT export_hash,export_ip,export_expires FROM peer WHERE id=?", (str(peer),)
        ).fetchone()
        if (
            pair is None
            or any(item is None for item in pair)
            or now >= datetime.fromisoformat(pair[2])
        ):
            raise PermissionError("mapped export has no current pairing")
        # The secret-derived marker is opaque, never the bearer/hash itself.
        return sha256(_canonical([str(peer), list(pair), dict(revisions)])).hexdigest()

    def preview_export(self, peer: UUID, revisions: Mapping[str, str], *, now: datetime) -> str:
        """Read-only pairing-bound owner preview; does not enable sharing."""
        if self.receive_only:
            raise PermissionError("sandbox pilot is receive-only")
        with self.base._transaction() as db:
            return self._review_token(db, peer, revisions, now)

    def enable_reviewed_export(
        self, peer: UUID, revisions: Mapping[str, str], *, confirmation: str, now: datetime
    ) -> None:
        """Native consent grants only the exact reviewed mapping and physical binding digest."""
        if not isinstance(confirmation, str) or not fullmatch(r"[0-9a-f]{64}", confirmation):
            raise PermissionError("mapped export preview required")
        self._enable_export(
            peer, frozenset(revisions), revisions, confirmation=confirmation, now=now
        )

    def _enable_export(
        self,
        peer: UUID,
        shares: frozenset[str],
        revisions: Mapping[str, str],
        *,
        confirmation: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Explicit v2 sharing; v1 shares remain unchanged."""
        if self.receive_only:
            raise PermissionError("sandbox pilot is receive-only")
        if len(shares) > MAX_READINGS:
            raise ContractError("too many mapped shares")
        for logical in shares:
            validate_dotted_identifier(logical)
            if logical.startswith(("ede_input.", "custom.remote_mapped_")):
                raise ContractError("only local mapped identities may be shared")
        with self.base._transaction() as db:
            pair = db.execute("SELECT export_hash FROM peer WHERE id=?", (str(peer),)).fetchone()
            if pair is None or pair[0] is None:
                raise PermissionError("mapped export has no base pairing")
            if confirmation is not None and (
                now is None
                or not compare_digest(confirmation, self._review_token(db, peer, revisions, now))
            ):
                raise PermissionError("mapped export preview changed")
            prior = db.execute(
                "SELECT sequence FROM mapped_export WHERE peer=?", (str(peer),)
            ).fetchone()
            seq = int(prior[0]) if prior else 0
            db.execute(
                "INSERT OR REPLACE INTO mapped_export VALUES (?,?,?,?,?)",
                (str(peer), pair[0], 1, seq, dumps(sorted(shares))),
            )
            db.execute("DELETE FROM mapped_export_review WHERE peer=?", (str(peer),))
            db.executemany(
                "INSERT INTO mapped_export_review VALUES (?,?,?)",
                [(str(peer), logical, revision) for logical, revision in revisions.items()],
            )

    def export_snapshot(
        self,
        peer: UUID,
        address: str,
        token: str,
        candidates: Callable[[], tuple[LocalMappedOffer, ...]],
        *,
        now: datetime,
        allow_request: Callable[[], bool] = lambda: True,
        require_reviewed: bool = False,
    ) -> bytes:
        """Authenticate before reading the selected mapped outputs or allocating sequence."""
        if self.receive_only:
            raise PermissionError("sandbox pilot is receive-only")
        require_aware(now, "now")
        try:
            token_hash = _digest(_token(token))
        except ContractError:
            raise PermissionError("mapped peer authentication failed") from None
        with self.base._transaction() as db:
            row = db.execute(
                """SELECT p.export_hash,p.export_ip,p.export_expires,
                m.export_hash,m.enabled,m.sequence,m.shares FROM peer p
                JOIN mapped_export m ON p.id=m.peer WHERE p.id=?""",
                (str(peer),),
            ).fetchone()
            if (
                row is None
                or row[0] is None
                or not compare_digest(row[0], token_hash)
                or not compare_digest(row[0], row[3])
                or not row[4]
                or row[1] != address
                or row[2] is None
                or now >= datetime.fromisoformat(row[2])
            ):
                raise PermissionError("mapped peer authentication or v2 consent failed")
            shares = frozenset(loads(row[6]))
            revisions = dict(
                db.execute(
                    "SELECT logical,revision FROM mapped_export_review WHERE peer=?", (str(peer),)
                ).fetchall()
            )
            if require_reviewed and set(revisions) != shares:
                raise PermissionError("native mapped sharing requires exact reviewed offers")
            if not allow_request():
                raise PeerRateLimited("mapped peer rate limited")
            sequence = int(row[5]) + 1
            if sequence > MAX_SEQUENCE:
                raise ContractError("mapped sequence exhausted")
            items = candidates()
            if require_reviewed:
                items = tuple(
                    item
                    for item in items
                    if revisions.get(item.offer.spec.logical_id) == item.offer.spec.revision
                )
            body = build_mapped_snapshot(self.base.identity, peer, sequence, shares, items, now=now)
            db.execute("UPDATE mapped_export SET sequence=? WHERE peer=?", (sequence, str(peer)))
            return body

    def revoke_export(self, peer: UUID) -> None:
        with self.base._transaction() as db:
            db.execute("UPDATE mapped_export SET enabled=0,shares='[]' WHERE peer=?", (str(peer),))
            db.execute("DELETE FROM mapped_export_review WHERE peer=?", (str(peer),))

    def _pair(self, db: Connection, peer: UUID) -> tuple[int, str]:
        row = db.execute(
            "SELECT pull_version,pin FROM peer WHERE id=? AND pull_token IS NOT NULL",
            (str(peer),),
        ).fetchone()
        if row is None or not isinstance(row[1], str):
            raise PermissionError("mapped peer is not paired")
        return int(row[0]), row[1]

    def enable(self, peer: UUID) -> None:
        """Separate local v2 consent after the existing independently pinned pairing."""
        with self.base._transaction() as db:
            version, _ = self._pair(db, peer)
            prior = db.execute(
                "SELECT pull_version,enabled,sequence FROM mapped_receive WHERE peer=?",
                (str(peer),),
            ).fetchone()
            if prior is not None and prior[0] == version and prior[1]:
                return
            seq = int(prior[2]) if prior is not None else 0
            model = MappedInbox(self.base.identity)
            model.enable(peer)
            model._sequence[peer] = seq
            db.execute(
                "INSERT OR REPLACE INTO mapped_receive VALUES (?,?,?,?,?)",
                (str(peer), version, 1, seq, self._dump(model, peer)),
            )

    @staticmethod
    def _dump(model: MappedInbox, peer: UUID) -> bytes:
        def plans(rows: dict[tuple[UUID, str], ImportPlan]) -> list[dict[str, object]]:
            return [
                {
                    "logical": logical,
                    "revision": plan.spec.revision,
                    "destination": plan.destination,
                    "age": plan.maximum_age,
                    "approval": str(plan.approval_id),
                }
                for (owner, logical), plan in rows.items()
                if owner == peer
            ]

        received = model._received.get(peer)
        data = {
            "received": received.isoformat() if received else None,
            "offers": [
                offer.to_wire() for (owner, _), offer in model._offers.items() if owner == peer
            ],
            "approved": plans(model._approved),
            "pending": plans(model._pending),
            "marks": [
                [logical, rev, stamp.isoformat(), value, deadline.isoformat()]
                for (owner, logical, rev), (stamp, value, deadline) in model._highwater.items()
                if owner == peer
            ],
        }
        payload = dumps(data, separators=(",", ":"), allow_nan=False).encode()
        if len(payload) > MAX_CHECKPOINT:
            raise ContractError("mapped checkpoint exceeds resource limit")
        return payload

    def _restore(self, peer: UUID, sequence: int, payload: bytes, now: datetime) -> MappedInbox:
        require_aware(now, "now")
        if len(payload) > MAX_CHECKPOINT or not 0 <= sequence <= 2**63 - 1:
            raise ContractError("invalid mapped checkpoint")
        model = MappedInbox(self.base.identity)
        model.enable(peer)
        model._sequence[peer] = sequence
        try:
            data: dict[str, Any] = loads(payload)
            if set(data) != {"received", "offers", "approved", "pending", "marks"}:
                raise ContractError("invalid checkpoint fields")
            if any(
                not isinstance(data[k], list) or len(data[k]) > MAX_READINGS
                for k in ("offers", "approved", "pending", "marks")
            ):
                raise ContractError("invalid checkpoint size")
            for raw in data["offers"]:
                offer = MappedOffer.from_wire(raw, now=now)
                key = (peer, offer.spec.logical_id)
                if key in model._offers:
                    raise ContractError("duplicate checkpoint offer")
                model._offers[key] = offer
            if data["received"] is not None:
                received = datetime.fromisoformat(data["received"])
                require_aware(received, "checkpoint receipt")
                if received > now or not sequence:
                    raise ContractError("invalid checkpoint receipt")
                model._received[peer] = received

            for kind, target in (("approved", model._approved), ("pending", model._pending)):
                for raw in data[kind]:
                    key = (peer, raw["logical"])
                    spec = model._offers[key].spec
                    approval = UUID(raw["approval"])
                    if (
                        key in model._approved
                        or key in model._pending
                        or spec.revision != raw["revision"]
                        or raw["destination"] not in ("input", "mapped")
                        or approval.version != 4
                    ):
                        raise ContractError("invalid checkpoint acceptance")
                    target[key] = ImportPlan(
                        peer, spec, raw["destination"], _integer(raw["age"]), approval
                    )

            for logical, rev, stamp, value, deadline in data["marks"]:
                mark_key = (peer, logical, rev)
                spec = model._offers[(peer, logical)].spec
                observed, valid = datetime.fromisoformat(stamp), datetime.fromisoformat(deadline)
                require_aware(observed, "checkpoint observation")
                require_aware(valid, "checkpoint expiry")
                if (
                    mark_key in model._highwater
                    or spec.revision != rev
                    or not spec.value_spec.accepts(value)
                    or not observed
                    <= valid
                    <= observed + timedelta(seconds=spec.value_spec.maximum_age_seconds)
                    or observed > now
                ):
                    raise ContractError("invalid checkpoint evidence watermark")
                model._highwater[mark_key] = (observed, value, valid)
            for (owner, logical), offer in model._offers.items():
                reading = offer.reading
                if reading.status is ObservationStatus.AVAILABLE:
                    mark = model._highwater.get((owner, logical, offer.spec.revision))
                    if mark != (reading.observed_at, reading.value, offer.valid_until):
                        raise ContractError("available checkpoint evidence missing watermark")
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            raise ContractError("mapped checkpoint invalid; review required") from exc
        return model

    @contextmanager
    def _model(self, peer: UUID, now: datetime) -> Iterator[tuple[Connection, MappedInbox]]:
        with self.base._transaction() as db:
            version, _ = self._pair(db, peer)
            row = db.execute(
                "SELECT pull_version,enabled,sequence,checkpoint FROM mapped_receive WHERE peer=?",
                (str(peer),),
            ).fetchone()
            if row is None or row[0] != version or not row[1]:
                raise PermissionError("mapped receiver not independently enabled")
            yield db, self._restore(peer, int(row[2]), row[3], now)

    def _save(self, db: Connection, peer: UUID, model: MappedInbox) -> None:
        db.execute(
            "UPDATE mapped_receive SET sequence=?,checkpoint=? WHERE peer=?",
            (model._sequence.get(peer, 0), self._dump(model, peer), str(peer)),
        )

    def receive(
        self, peer: UUID, payload: bytes, *, now: datetime, expected_pin: str, expected_version: int
    ) -> None:
        """Authenticated transport supplies the same pin and pairing version."""
        failure: ContractError | None = None
        with self._model(peer, now) as (db, model):
            if self._pair(db, peer) != (expected_version, expected_pin):
                raise PermissionError("mapped pairing changed")
            try:
                model.receive(payload, sender=peer, now=now)
            except ContractError as exc:
                # Persist link invalidation, even when payload/replay is rejected.
                model.disconnect(peer)
                failure = exc
            self._save(db, peer, model)
        if failure is not None:
            raise failure

    def pull_configuration(self, peer: UUID) -> tuple[str, str, str, str, int]:
        """Trusted local transport only, with explicit current v2 receiving consent."""
        with self.base._transaction() as db:
            row = db.execute(
                """SELECT p.endpoint,p.pull_token,p.certificate,p.pin,p.pull_version
                FROM peer p JOIN mapped_receive m ON p.id=m.peer
                WHERE p.id=? AND m.enabled=1 AND m.pull_version=p.pull_version""",
                (str(peer),),
            ).fetchone()
            if row is None or any(value is None for value in row):
                raise PermissionError("mapped receiving consent not active")
            return str(row[0]), str(row[1]), str(row[2]), str(row[3]), int(row[4])

    def offered(self, peer: UUID, *, now: datetime) -> tuple[MappedOffer, ...]:
        with self._model(peer, now) as (_, model):
            return tuple(offer for (owner, _), offer in model._offers.items() if owner == peer)

    def preview_plan(
        self,
        peer: UUID,
        logical: str,
        revision: str,
        *,
        destination: str,
        maximum_age: int,
        now: datetime,
    ) -> tuple[ImportPlan, int]:
        """Read-only reviewed import plan; discard the transient in-memory pending change."""
        with self._model(peer, now) as (db, model):
            plan = model.accept(
                peer, logical, revision, destination=destination, maximum_age=maximum_age, now=now
            )
            return plan, self._pair(db, peer)[0]

    def accept(
        self,
        peer: UUID,
        logical: str,
        revision: str,
        *,
        destination: str,
        maximum_age: int,
        now: datetime,
        expected_version: int | None = None,
    ) -> ImportPlan:
        with self._model(peer, now) as (db, model):
            if expected_version is not None and self._pair(db, peer)[0] != expected_version:
                raise PermissionError("mapped pairing changed after preview")
            plan = model.accept(
                peer, logical, revision, destination=destination, maximum_age=maximum_age, now=now
            )
            self._save(db, peer, model)
            return plan

    def activate(
        self,
        plan: ImportPlan,
        *,
        previous: EDEConfiguration,
        activated: EDEConfiguration,
        now: datetime,
    ) -> None:
        # This isolated reference verifies a supplied config. Native adapter must
        # atomically commit its actual config, independently of this candidate.
        with self._model(plan.peer, now) as (db, model):
            model.activate(plan, previous=previous, activated=activated, now=now)
            self._save(db, plan.peer, model)

    def reject_import(self, peer: UUID, logical: str, *, now: datetime) -> None:
        """Withhold this value; the owner's active configuration is never deleted."""
        with self._model(peer, now) as (db, model):
            model.reject(peer, logical)
            self._save(db, peer, model)

    def cancel_pending(self, plan: ImportPlan, *, now: datetime) -> None:
        """Clear only this failed pending approval; never remove a newer owner's review."""
        with self._model(plan.peer, now) as (db, model):
            key = (plan.peer, plan.spec.logical_id)
            if model._pending.get(key) == plan:
                model.reject(plan.peer, plan.spec.logical_id)
                self._save(db, plan.peer, model)

    def report(self, peer: UUID, logical: str, *, now: datetime) -> SourceReport | None:
        try:
            with self._model(peer, now) as (_, model):
                return model.report(peer, logical, now=now)
        except PermissionError:
            return None

    def status(self, *, active: EDEConfiguration, now: datetime) -> list[dict[str, object]]:
        """Local authenticated admin projection. Never expose credential or certificate fields."""
        require_aware(now, "now")
        result: list[dict[str, object]] = []
        with self.base._transaction() as db:
            peers = db.execute("""SELECT p.id,p.export_expires,p.pull_version,
                p.pull_token IS NOT NULL,
                p.export_hash=e.export_hash,e.enabled,e.shares,r.pull_version,
                r.enabled,r.sequence,r.checkpoint
                FROM peer p LEFT JOIN mapped_export e ON e.peer=p.id
                LEFT JOIN mapped_receive r ON r.peer=p.id ORDER BY p.id""").fetchall()
            for (
                peer_id,
                export_expires,
                version,
                paired,
                share_matches,
                export_on,
                shares,
                recv_version,
                recv_on,
                seq,
                payload,
            ) in peers:
                exporting = bool(
                    share_matches
                    and export_on
                    and export_expires
                    and now < datetime.fromisoformat(export_expires)
                )
                receiving = bool(paired and recv_version == version and recv_on)
                peer = UUID(peer_id)
                incoming: list[dict[str, object]] = []
                link_ok = False
                error = None
                model = None
                if receiving:
                    try:
                        model = self._restore(peer, int(seq), payload, now)
                    except ContractError:
                        error = "Mapped checkpoint requires review"
                if model is not None:
                    link_ok = model._link_ok(peer, now)
                    for key, offer in sorted(model._offers.items(), key=lambda item: item[0][1]):
                        approved = model._approved.get(key)
                        pending = model._pending.get(key)
                        matched = approved is not None and binding_matches(approved, active)
                        incoming.append(
                            {
                                "spec": offer.spec.to_wire(),
                                "revision": offer.spec.revision,
                                "state": offer.reading.status.value,
                                "observed_at": offer.reading.to_wire()["observed_at"],
                                "approval": "approved"
                                if matched
                                else "review_required"
                                if approved
                                else "pending"
                                if pending
                                else "unreviewed",
                                "destination": approved.destination
                                if approved
                                else pending.destination
                                if pending
                                else None,
                                "usable": matched
                                and model.report(peer, key[1], now=now) is not None,
                            }
                        )
                result.append(
                    {
                        "peer_id": peer_id,
                        "mapped_export_enabled": exporting,
                        "mapped_receive_enabled": receiving,
                        "mapped_link_ok": link_ok,
                        "mapped_error": error,
                        "mapped_share_ids": loads(shares) if exporting else [],
                        "mapped_incoming": incoming,
                    }
                )
        return result

    def report_bound(
        self, peer: UUID, logical: str, *, active: EDEConfiguration, now: datetime
    ) -> SourceReport | None:
        """Native consumer must supply the current actually activated configuration.

        If an approved binding is edited or removed, require fresh review rather
        than restoring automatic authority when the old configuration returns.
        """
        try:
            with self._model(peer, now) as (db, model):
                plan = model._approved.get((peer, logical))
                if plan is None:
                    return None
                if not binding_matches(plan, active):
                    model.reject(peer, logical)
                    self._save(db, peer, model)
                    return None
                return model.report(peer, logical, now=now)
        except PermissionError:
            return None

    def disconnect(self, peer: UUID, *, now: datetime, expected_version: int) -> None:
        with self._model(peer, now) as (db, model):
            if self._pair(db, peer)[0] == expected_version:
                model.disconnect(peer)
                self._save(db, peer, model)

    def revoke(self, peer: UUID) -> None:
        # Disable regardless of current v1 pairing and retain replay sequence.
        with self.base._transaction() as db:
            row = db.execute(
                "SELECT sequence FROM mapped_receive WHERE peer=?", (str(peer),)
            ).fetchone()
            if row is not None:
                model = MappedInbox(self.base.identity)
                db.execute(
                    "UPDATE mapped_receive SET enabled=0,checkpoint=? WHERE peer=?",
                    (self._dump(model, peer), str(peer)),
                )
