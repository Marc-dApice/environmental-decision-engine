"""Isolated HA Phase 2 owner workflow; never provisions or migrates a live store.

The caller supplies the actual active-config readback and activation callback. All
blocking store operations run outside HA's event loop. This coordinator does not
register an admin websocket handler or authorize a production database migration.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
from re import fullmatch
from typing import cast
from uuid import UUID

from .core.configuration import EDEConfiguration
from .core.connections import MAX_READINGS, _canonical
from .core.errors import ContractError
from .core.mapped_exchange import ImportPlan, LocalMappedOffer
from .core.normalization import SourceReport
from .peer_mapped_store import MappedPeerStore


@dataclass(frozen=True, slots=True)
class ImportPreview:
    previous: EDEConfiguration
    candidate: EDEConfiguration
    plan: ImportPlan
    version: int
    confirmation: str

    def details(self) -> dict[str, object]:
        return {
            "base_revision": self.previous.revision,
            "revision": self.candidate.revision,
            "peer_id": str(self.plan.peer),
            "spec": self.plan.spec.to_wire(),
            "spec_revision": self.plan.spec.revision,
            "registered_input_id": self.plan.local_id,
            "mapped_id": self.plan.logical_id if self.plan.destination == "mapped" else None,
            "maximum_age": self.plan.maximum_age,
            "destination": self.plan.destination,
            "confirmation": self.confirmation,
        }


class NativeMappedCoordinator:
    """Owner-reviewed shares and config-first import commit with isolated persistence."""

    def __init__(
        self,
        store: MappedPeerStore,
        *,
        current: Callable[[], EDEConfiguration],
        activate: Callable[[EDEConfiguration], Awaitable[None]],
        candidates: Callable[[datetime], tuple[LocalMappedOffer, ...]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not store.base.isolated:
            raise ContractError("native mapped coordinator remains isolated-only")
        self.store = store
        self.current = current
        self.activate = activate
        self.candidates = candidates
        self.clock = clock
        self.lock = asyncio.Lock()

    async def _preview(
        self, peer: UUID, logical: str, revision: str, *, destination: str, maximum_age: int
    ) -> ImportPreview:
        base = self.current()
        plan, generation = await asyncio.to_thread(
            self.store.preview_plan,
            peer,
            logical,
            revision,
            destination=destination,
            maximum_age=maximum_age,
            now=self.clock(),
        )
        candidate = plan.stage(base)
        token = sha256(
            _canonical(
                [
                    str(peer),
                    logical,
                    revision,
                    destination,
                    maximum_age,
                    generation,
                    base.to_dict(),
                    candidate.to_dict(),
                ]
            )
        ).hexdigest()
        return ImportPreview(base, candidate, plan, generation, token)

    async def preview_import(
        self, peer: UUID, logical: str, revision: str, *, destination: str, maximum_age: int
    ) -> dict[str, object]:
        async with self.lock:
            preview = await self._preview(
                peer, logical, revision, destination=destination, maximum_age=maximum_age
            )
            return preview.details()

    async def commit_import(
        self,
        peer: UUID,
        logical: str,
        revision: str,
        *,
        destination: str,
        maximum_age: int,
        confirmation: str,
    ) -> dict[str, object]:
        async with self.lock:
            preview = await self._preview(
                peer, logical, revision, destination=destination, maximum_age=maximum_age
            )
            if (
                not isinstance(confirmation, str)
                or not fullmatch(r"[0-9a-f]{64}", confirmation)
                or not compare_digest(preview.confirmation, confirmation)
            ):
                raise ContractError(
                    "Review the current mapped specification and configuration again"
                )
            pending = await asyncio.to_thread(
                self.store.accept,
                peer,
                logical,
                revision,
                destination=destination,
                maximum_age=maximum_age,
                now=self.clock(),
                expected_version=preview.version,
            )
            try:
                if (
                    self.current().to_dict() != preview.previous.to_dict()
                    or pending.stage(preview.previous).to_dict() != preview.candidate.to_dict()
                ):
                    raise ContractError("Configuration changed before mapped activation")
                await self.activate(preview.candidate)
                # This MUST be an independent read of the actually activated HA runtime.
                actual = self.current()
                if actual.to_dict() != preview.candidate.to_dict():
                    raise ContractError("Mapped configuration readback did not match")
                await asyncio.to_thread(
                    self.store.activate,
                    pending,
                    previous=preview.previous,
                    activated=actual,
                    now=self.clock(),
                )
            except (Exception, asyncio.CancelledError):
                # Immutable pending state never publishes. Clear only our pending record;
                # a partially changed config remains inert pending explicit owner review.
                with suppress(PermissionError, ContractError, OSError):
                    await asyncio.to_thread(self.store.cancel_pending, pending, now=self.clock())
                raise
            return {
                "registered_input_id": pending.local_id,
                "mapped_id": pending.logical_id if destination == "mapped" else None,
                "revision": actual.revision,
            }

    def _reviewed_candidates(self, selected: tuple[str, ...]) -> dict[str, LocalMappedOffer]:
        if len(selected) > MAX_READINGS or len(set(selected)) != len(selected):
            raise ContractError("Select distinct eligible local mapped outputs")
        rows = {}
        for item in self.candidates(self.clock()):
            name = item.offer.spec.logical_id
            if item.origin != self.store.base.identity or name not in selected:
                continue
            if name in rows:
                raise ContractError("Mapped output has ambiguous provenance")
            rows[name] = item
        if set(rows) != set(selected):
            raise ContractError("Selected mapped output is not currently eligible")
        return rows

    async def preview_share(self, peer: UUID, selected: tuple[str, ...]) -> dict[str, object]:
        async with self.lock:
            items = self._reviewed_candidates(selected)
            revisions = {key: item.offer.spec.revision for key, item in items.items()}
            token = await asyncio.to_thread(
                self.store.preview_export, peer, revisions, now=self.clock()
            )
            return {
                "peer_id": str(peer),
                "specs": [items[key].offer.spec.to_wire() for key in selected],
                "confirmation": token,
            }

    async def commit_share(
        self, peer: UUID, selected: tuple[str, ...], *, confirmation: str
    ) -> None:
        async with self.lock:
            items = self._reviewed_candidates(selected)
            await asyncio.to_thread(
                self.store.enable_reviewed_export,
                peer,
                {key: item.offer.spec.revision for key, item in items.items()},
                confirmation=confirmation,
                now=self.clock(),
            )

    async def command(self, action: str, data: Mapping[str, object]) -> object:
        """Strict local-admin command contract; caller must enforce HA admin authority."""
        operations = {
            "mapped_enable_receive": set(),
            "mapped_revoke_receive": set(),
            "mapped_revoke_export": set(),
            "mapped_preview_share": {"share_ids"},
            "mapped_commit_share": {"share_ids", "confirmation"},
            "mapped_preview_import": {"logical_id", "revision", "destination", "maximum_age"},
            "mapped_commit_import": {
                "logical_id",
                "revision",
                "destination",
                "maximum_age",
                "confirmation",
            },
            "mapped_reject_import": {"logical_id"},
        }
        if action not in operations or set(data) != operations[action] | {"peer_id"}:
            raise ContractError("Unsupported or malformed mapped connection operation")
        if not isinstance(data["peer_id"], str):
            raise ContractError("Choose an exact paired EDE")
        try:
            peer = UUID(data["peer_id"])
            if peer.version != 4 or str(peer) != data["peer_id"]:
                raise ValueError
        except ValueError as exc:
            raise ContractError("Choose an exact paired EDE") from exc
        if action in {"mapped_preview_share", "mapped_commit_share"}:
            choices = data["share_ids"]
            if not isinstance(choices, list) or any(not isinstance(x, str) for x in choices):
                raise ContractError("Choose exact mapped output identifiers")
            shares = tuple(choices)
            if action == "mapped_preview_share":
                return await self.preview_share(peer, shares)
            await self.commit_share(peer, shares, confirmation=self._confirmation(data))
        elif action in {"mapped_preview_import", "mapped_commit_import"}:
            logical_id, revision, destination, maximum_age = (
                data["logical_id"],
                data["revision"],
                data["destination"],
                data["maximum_age"],
            )
            if (
                not isinstance(logical_id, str)
                or not isinstance(revision, str)
                or destination not in ("mapped", "input")
                or type(maximum_age) is not int
            ):
                raise ContractError("Review exact mapped specification and destination")
            if action == "mapped_preview_import":
                return await self.preview_import(
                    peer,
                    logical_id,
                    revision,
                    destination=cast(str, destination),
                    maximum_age=maximum_age,
                )
            return await self.commit_import(
                peer,
                logical_id,
                revision,
                destination=cast(str, destination),
                maximum_age=maximum_age,
                confirmation=self._confirmation(data),
            )
        else:
            async with self.lock:
                if action == "mapped_enable_receive":
                    await asyncio.to_thread(self.store.enable, peer)
                elif action == "mapped_revoke_receive":
                    await asyncio.to_thread(self.store.revoke, peer)
                elif action == "mapped_revoke_export":
                    await asyncio.to_thread(self.store.revoke_export, peer)
                else:
                    logical = data["logical_id"]
                    if not isinstance(logical, str):
                        raise ContractError("Choose an incoming mapped output")
                    await asyncio.to_thread(
                        self.store.reject_import, peer, logical, now=self.clock()
                    )
        return await self.status()

    @staticmethod
    def _confirmation(data: Mapping[str, object]) -> str:
        token = data.get("confirmation")
        if not isinstance(token, str) or not fullmatch(r"[0-9a-f]{64}", token):
            raise ContractError("Preview this exact change before confirming")
        return token

    async def status(self) -> dict[str, object]:
        now = self.clock()
        return {
            "mapped_protocol": 2,
            "mapped_controls": True,
            "mapped_peers": await asyncio.to_thread(
                self.store.status, active=self.current(), now=now
            ),
            "local_mapped": [
                item.offer.spec.to_wire()
                for item in self.candidates(now)
                if item.origin == self.store.base.identity
            ],
        }

    def bound_reports(self, active: EDEConfiguration, now: datetime) -> dict[str, SourceReport]:
        """Worker-thread only; exact trusted active-config fence, never HA state lookup."""
        reports = {}
        for peer in self.store.status(active=active, now=now):
            if not peer["mapped_receive_enabled"]:
                continue
            owner = UUID(str(peer["peer_id"]))
            for row in cast(list[dict[str, object]], peer["mapped_incoming"]):
                logical = str(cast(Mapping[str, object], row["spec"])["logical_id"])
                report = self.store.report_bound(owner, logical, active=active, now=now)
                if report is not None and report.reported_entity_id is not None:
                    reports[report.reported_entity_id] = report
        return reports
