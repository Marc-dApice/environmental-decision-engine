"""Admin-owned EDE LAN connection lifecycle. Disabled until explicitly activated."""

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from ipaddress import IPv4Interface
from json import dumps
from pathlib import Path
from sqlite3 import Error as SQLiteError
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit
from uuid import UUID

from homeassistant.components.network import async_get_adapters
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .core.configuration import EDEConfiguration
from .core.connections import IncomingInputs, LocalReading
from .core.errors import ContractError
from .core.mapped_exchange import LocalMappedOffer
from .core.normalization import SourceReport
from .core.peer_display import DisplayReading
from .display_provider_api import provider_registered
from .display_scope import DisplayScope, collect_display_readings, parse_scope
from .legacy_export_alias import OPTION as ALIAS_OPTION
from .legacy_export_alias import ExportAlias, digest, effective_aliases, parse_aliases, peer_allowed
from .peer_identity import certificate_info, open_store, server_certificate
from .peer_lan import LANListener, check_peer_address, local_network, pull_mapped_peer, pull_peer
from .peer_mapped_native import NativeMappedCoordinator
from .peer_mapped_store import MappedPeerStore
from .peer_projection import project_local, remote_registration
from .peer_store import AcceptedPeerReading, PeerStore
from .peer_transport import PeerTransportError

if TYPE_CHECKING:
    from .runtime import Runtime


_ACTIVE = "ede_peer_active_in_session"


class Connections:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.hass = runtime.hass
        self.directory = Path(
            self.hass.config.path(".storage", "ede_connections", runtime.entry.entry_id)
        )
        self.store: PeerStore | None = None
        self.network: IPv4Interface | None = None
        self.listener: LANListener | None = None
        self.port = 0
        self.certificate = ""
        self.fingerprint = ""
        self.local: tuple[LocalReading, ...] = ()
        self.mapped: NativeMappedCoordinator | None = None
        self.mapped_local: tuple[LocalMappedOffer, ...] = ()
        self._mapped_link_current = False
        self.accepted: dict[str, AcceptedPeerReading] = {}
        self.lock = asyncio.Lock()
        self.task: asyncio.Task[None] | None = None
        self.error: str | None = None
        self.display_scope = DisplayScope()
        self.display: dict[UUID, tuple[DisplayReading, ...]] = {}
        self.display_import: dict[UUID, frozenset[str]] = {}

    def install_isolated_mapped(self, coordinator: NativeMappedCoordinator) -> None:
        """Test/isolated provisioning hook only; never an admin or automatic migration path."""
        if (
            self.network is not None
            or self.store is not coordinator.store.base
            or not coordinator.store.base.isolated
        ):
            raise ContractError(
                "Mapped capability needs an independently provisioned isolated store"
            )
        self.mapped = coordinator

    def clear_mapped_local(self) -> None:
        self.mapped_local = ()

    def refresh_mapped_local(self) -> None:
        # A worker thread receives this immutable projection; it never reads HA state directly.
        if self.mapped is not None and self.network is not None and self.listener is not None:
            try:
                self.mapped_local = self.mapped.candidates(datetime.now(UTC))
            except (ContractError, ValueError):
                self.clear_mapped_local()

    def bound_mapped_reports(
        self, active: EDEConfiguration, now: datetime
    ) -> dict[str, SourceReport]:
        if self.mapped is None or self.network is None or not self._mapped_link_current:
            return {}
        try:
            return self.mapped.bound_reports(active, now)
        except (ContractError, OSError, PermissionError, SQLiteError):
            # Mapped store damage does not invalidate v1 raw imports.
            return {}

    async def prepare(self) -> None:
        if self.store is None:
            self.store = await asyncio.to_thread(open_store, self.directory)
        if self.mapped is None and not self.store.isolated:
            try:
                mapped = await asyncio.to_thread(MappedPeerStore.open_pilot, self.store)
            except (ContractError, OSError, SQLiteError):
                # Raw v1 remains independent of malformed pilot state.
                return
            if mapped is not None:
                from .panel import _activate
                from .runtime import runtime_for

                entry = self.runtime.entry

                async def activate(candidate: EDEConfiguration) -> None:
                    await _activate(self.hass, entry, candidate, restoring=False)

                self.mapped = NativeMappedCoordinator(
                    mapped,
                    current=lambda: runtime_for(entry).document,
                    activate=activate,
                    candidates=lambda now: (),
                )

    async def start(self, address: str, port: int) -> None:
        if self.network is not None:
            raise ContractError("Disable the existing connection interface first")
        await self.prepare()
        assert self.store is not None
        if self.mapped is not None and self.mapped.store.receive_only and port:
            raise ContractError("Sandbox mapped pilot is receive-only; select port zero")
        adapters = await async_get_adapters(self.hass)
        network = local_network(address, adapters)
        self.local = self._project()
        listener = None
        self.display_scope = DisplayScope()
        self.display_import = {}
        try:
            scope = parse_scope(self.runtime.entry.options.get("display_provider_scope"))
            peers = await asyncio.to_thread(self.store.overview)
            grants = {
                UUID(str(peer["peer_id"])): set(cast(list[str], peer["shared_input_ids"]))
                for peer in peers
                if peer["sharing"]
            }
            if any(
                row.peer_id not in grants or row.input_id not in grants[row.peer_id]
                for row in scope.exports
            ):
                raise ContractError("Generic display export must already be explicitly raw-shared")
            self.display_scope = scope
            self.display_import = dict(scope.imports)
        except (ContractError, ValueError, TypeError, KeyError):
            # Optional scope cannot break the established raw or mapped link.
            self.display_scope = DisplayScope()
            self.display_import = {}
        if port:
            context, pem, pin = await asyncio.to_thread(server_certificate, self.directory, address)
            listener = LANListener(
                self.store,
                network,
                lambda: self.local,
                display_readings=self._display_for_peer if self.display_scope.exports else None,
                peer_readings=self._raw_for_peer,
                mapped_store=self.mapped.store if self.mapped is not None else None,
                mapped_offers=(lambda: self.mapped_local) if self.mapped is not None else None,
            )
            await listener.start(port, context)
            self.certificate, self.fingerprint = pem, pin
        self.network, self.listener, self.port = network, listener, port
        self.hass.data.setdefault(_ACTIVE, {})[self.runtime.entry.entry_id] = (address, port)
        self.task = self.runtime.entry.async_create_background_task(
            self.hass, self._poll(), "EDE peer snapshots"
        )

    def _aliases(self) -> tuple[ExportAlias, ...]:
        try:
            return parse_aliases(self.runtime.entry.options.get(ALIAS_OPTION))
        except ContractError:
            return ()

    def _project(self, aliases: tuple[ExportAlias, ...] | None = None) -> tuple[LocalReading, ...]:
        assert self.store is not None
        return project_local(
            self.hass,
            self.runtime.document,
            self.store.identity,
            self._aliases() if aliases is None else aliases,
        )

    def _raw_for_peer(self, peer: UUID) -> tuple[LocalReading, ...]:
        aliases = self._aliases()
        rows = cast(
            list[dict[str, Any]], self.runtime.document.to_dict().get("registered_inputs", [])
        )
        reserved = {a.input_id for a in aliases}
        canonical = {r["identifier"] for r in rows if r["identifier"] not in reserved}
        qualified = {
            a.input_id for a in effective_aliases(rows, aliases).values() if a.peer == peer
        }
        return tuple(
            r
            for r in self.local
            if r.reading.spec.input_id in canonical or r.reading.spec.input_id in qualified
        )

    def _display_registrations(self, peer: UUID) -> dict[str, dict[str, Any]]:
        rows = cast(
            list[dict[str, Any]], self.runtime.document.to_dict().get("registered_inputs", [])
        )
        aliases = self._aliases()
        reserved = {a.input_id for a in aliases}
        registrations = {r["identifier"]: r for r in rows if r["identifier"] not in reserved}
        for local_id, alias in effective_aliases(rows, aliases).items():
            if alias.peer == peer:
                registrations[alias.input_id] = registrations[local_id]
        return registrations

    def _display_for_peer(self, peer: UUID) -> tuple[DisplayReading, ...]:
        return collect_display_readings(
            self.hass,
            peer,
            self.display_scope,
            self._raw_for_peer(peer),
            self._display_registrations(peer),
            datetime.now(UTC),
        )

    async def restore_session(self) -> None:
        """Keep intentional activation during config reload; cold start needs owner action."""
        configured = self.hass.data.get(_ACTIVE, {}).get(self.runtime.entry.entry_id)
        if configured is not None:
            try:
                await self.start(*configured)
            except (ContractError, OSError, ValueError):
                self.error = "Connection interface could not restart; review configuration"
                await self.stop(disable=True)

    async def stop(self, *, disable: bool = False) -> None:
        if disable:
            self.hass.data.get(_ACTIVE, {}).pop(self.runtime.entry.entry_id, None)
        self.network = None
        self.display_scope = DisplayScope()
        self.display_import = {}
        self.display = {}
        self.accepted = {}
        self.local = ()
        self.clear_mapped_local()
        self._mapped_link_current = False
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        if self.listener is not None:
            await self.listener.close()
            self.listener = None
        self.runtime._wake()

    async def _poll(self) -> None:
        while self.network is not None:
            try:
                async with self.lock:
                    await self._refresh()
                self.error = None
            except Exception:
                # Never include private payloads, endpoints or credentials in logs.
                self.error = "Connection refresh failed; imported inputs withheld"
                self.accepted = {}
                self.display = {}
                self.local = ()
                self.clear_mapped_local()
                self._mapped_link_current = False
                self.runtime._wake()
            await asyncio.sleep(10)

    async def _refresh(self) -> None:
        assert self.store is not None and self.network is not None
        # Revalidate the selected interface if addressing changes.
        if local_network(str(self.network.ip), await async_get_adapters(self.hass)) != self.network:
            raise ContractError("LAN interface changed")
        self.local = self._project()
        self.refresh_mapped_local()
        peers = await asyncio.to_thread(self.store.overview)
        current_receiving = {UUID(str(row["peer_id"])) for row in peers if row["receiving"]}
        self.display = {
            peer: rows for peer, rows in self.display.items() if peer in current_receiving
        }
        if not any(row["receiving"] for row in peers):
            self.accepted = {}
            self._mapped_link_current = False
            return
        # Limited parallelism so one unresponsive peer cannot starve every other peer.
        semaphore = asyncio.Semaphore(4)
        network = self.network
        store = self.store
        session = async_get_clientsession(self.hass)

        async def fetch(row: dict[str, object]) -> None:
            if row["receiving"]:
                async with semaphore:
                    peer = UUID(str(row["peer_id"]))
                    try:
                        records = await pull_peer(
                            session, store, peer, network, display=peer in self.display_import
                        )
                    except (PeerTransportError, ContractError, PermissionError):
                        self.display.pop(peer, None)
                    else:
                        allowed = self.display_import.get(peer, frozenset())
                        previous = {row.input_id: row for row in self.display.get(peer, ())}
                        valid = []
                        for record in records:
                            older = previous.get(record.input_id)
                            if (
                                older is not None
                                and older.spec_revision == record.spec_revision
                                and record.received_at < older.received_at
                            ):
                                continue
                            if record.input_id in allowed and await asyncio.to_thread(
                                store.approved, peer, record.input_id, record.spec_revision
                            ):
                                valid.append(record)
                        self.display[peer] = tuple(valid)

        await asyncio.gather(*(fetch(row) for row in peers))
        self.accepted = await asyncio.to_thread(self._collect)
        if self.mapped is not None:
            mapped_store = self.mapped.store

            async def fetch_mapped(row: dict[str, object]) -> None:
                if row["mapped_receive_enabled"]:
                    async with semaphore:
                        with suppress(PeerTransportError, ContractError, PermissionError):
                            await pull_mapped_peer(
                                session, mapped_store, UUID(str(row["peer_id"])), network
                            )

            try:
                mapped_peers = await asyncio.to_thread(
                    mapped_store.status, active=self.runtime.document, now=datetime.now(UTC)
                )
                await asyncio.gather(*(fetch_mapped(row) for row in mapped_peers))
                self._mapped_link_current = True
            except (ContractError, OSError, PermissionError, SQLiteError):
                self._mapped_link_current = False
        self.runtime._wake()

    def _collect(self) -> dict[str, AcceptedPeerReading]:
        assert self.store is not None
        now = datetime.now(UTC)
        result = {}
        for row in self.store.overview():
            if not row["receiving"] or not row["last_sync_ok"]:
                continue
            peer = UUID(str(row["peer_id"]))
            for offer in self.store.offered(peer, now=now):
                if accepted := self.store.accepted_reading(peer, offer.spec.input_id, now=now):
                    result["ede_peer." + accepted.local_id.split(".", 1)[1]] = accepted
        return result

    async def status(self) -> dict[str, object]:
        # Opening the disabled page must not initiate networking or create credentials.
        if self.store is None and await asyncio.to_thread(self.directory.is_dir):
            await self.prepare()
        addresses = []
        if self.store is not None:
            interfaces = await async_get_adapters(self.hass)
            for adapter in interfaces:
                for item in adapter["ipv4"]:
                    try:
                        local_network(item["address"], interfaces)
                        addresses.append(item["address"])
                    except (ContractError, ValueError):
                        continue
        peers = await asyncio.to_thread(self._status_peers) if self.store else []
        local = self._project() if self.store else ()
        mapped_info = await self.mapped.status() if self.mapped is not None else {}
        if not self._mapped_link_current and "mapped_peers" in mapped_info:
            for peer in cast(list[dict[str, object]], mapped_info["mapped_peers"]):
                peer["mapped_link_ok"] = False
                for row in cast(list[dict[str, object]], peer["mapped_incoming"]):
                    row["usable"] = False
        return {
            "identity": str(self.store.identity) if self.store else None,
            "addresses": addresses,
            "active": self.network is not None,
            "address": str(self.network.ip) if self.network else None,
            "port": self.port if self.network else None,
            "certificate": self.certificate if self.listener else None,
            "fingerprint": self.fingerprint if self.listener else None,
            "peers": peers,
            "local_inputs": [row.reading.spec.to_wire() for row in local],
            "error": self.error,
            "legacy_export_aliases": [a.wire() for a in self._aliases()],
            "legacy_export_sources": [
                {
                    "source_id": row["identifier"],
                    "name": row.get("display_name", row["identifier"]),
                    "entity_id": row.get("entity_id"),
                    "data_type": row.get("data_type"),
                }
                for row in cast(
                    list[dict[str, Any]],
                    self.runtime.document.to_dict().get("registered_inputs", []),
                )
                if row["identifier"].startswith("ha.input_")
                and row.get("registry_id")
                and row.get("data_type")
                and row["identifier"] not in {a.source_id for a in self._aliases()}
            ],
            "display_provider_scope": self.runtime.entry.options.get(
                "display_provider_scope", {"version": 1, "exports": [], "imports": {}}
            ),
            "display_only": {
                str(peer): [record.present(datetime.now(UTC)) for record in records]
                for peer, records in self.display.items()
            },
            **mapped_info,
        }

    def _status_peers(self) -> list[dict[str, object]]:
        assert self.store is not None
        now = datetime.now(UTC)
        result = []
        for row in self.store.overview():
            peer = UUID(str(row["peer_id"]))
            incoming = []
            if row["receiving"]:
                for offer in self.store.offered(peer, now=now):
                    local_id = IncomingInputs.local_identifier(peer, offer.spec.input_id)
                    incoming.append(
                        {
                            "spec": offer.spec.to_wire(),
                            "revision": offer.spec.revision,
                            "local_id": local_id,
                            "state": offer.status.value,
                            "observed_at": offer.observed_at.isoformat()
                            if offer.observed_at
                            else None,
                            "approved": self.store.approved(
                                peer, offer.spec.input_id, offer.spec.revision
                            ),
                            "usable": "ede_peer." + local_id.split(".", 1)[1] in self.accepted,
                        }
                    )
            result.append({**row, "incoming": incoming})
        return result

    async def _review_display_scope(self, raw: object) -> tuple[DisplayScope, str]:
        if self.store is None or self.network is None:
            raise ContractError("Activate the existing LAN interface first")
        scope = parse_scope(raw)
        assert self.store is not None
        peers = await asyncio.to_thread(self._status_peers)
        current = {UUID(str(row["peer_id"])): row for row in peers}
        local = {r.reading.spec.input_id: r.reading.spec for r in self._project()}
        registry = er.async_get(self.hass)
        for grant in scope.exports:
            peer = current.get(grant.peer_id)
            spec = local.get(grant.input_id)
            row = self._display_registrations(grant.peer_id).get(grant.input_id)
            native = registry.async_get(grant.registry_id)
            if (
                self.listener is None
                or peer is None
                or not peer["sharing"]
                or grant.input_id not in cast(list[str], peer["shared_input_ids"])
                or spec is None
                or spec.revision != grant.spec_revision
                or spec.data_type is not grant.data_type
                or row is None
                or row.get("registry_id") != grant.registry_id
                or native is None
                or native.disabled
                or native.entity_id != row.get("entity_id")
                or not provider_registered(self.hass, grant.provider_entry_id)
            ):
                raise ContractError(
                    "Display export needs current reviewed provider, registry and raw share"
                )
        for peer_id, ids in scope.imports:
            peer = current.get(peer_id)
            if peer is None or not peer["receiving"]:
                raise ContractError("Display import needs an existing receive-only peer grant")
            accepted = {
                x["spec"]["input_id"]
                for x in cast(list[dict[str, Any]], peer["incoming"])
                if x["approved"]
            }
            if not ids <= accepted:
                raise ContractError("Display receive scope must already be raw-approved")
        previous = self.runtime.entry.options.get("display_provider_scope")
        token = sha256(
            dumps(
                {"revision": self.runtime.document.revision, "previous": previous, "scope": raw},
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ).hexdigest()
        return scope, token

    async def _review_alias(
        self, data: dict[str, Any], *, disable: bool
    ) -> tuple[tuple[ExportAlias, ...], str, dict[str, object] | None]:
        assert self.store is not None
        if self.listener is None:
            raise ContractError("Use the existing exporting connection")
        previous = parse_aliases(self.runtime.entry.options.get(ALIAS_OPTION))
        proposed_spec: dict[str, object] | None = None
        if disable:
            matches = [a for a in previous if a.input_id == data.get("input_id") and not a.disabled]
            if len(matches) != 1:
                raise ContractError("Choose one active export alias")
            chosen = matches[0]
            candidate = tuple(
                ExportAlias(a.source_id, a.input_id, a.peer, a.source_revision, True)
                if a == chosen
                else a
                for a in previous
            )
        else:
            source_id = data.get("source_id")
            rows = cast(
                list[dict[str, Any]], self.runtime.document.to_dict().get("registered_inputs", [])
            )
            source = [r for r in rows if r.get("identifier") == source_id]
            if len(source) != 1:
                raise ContractError("Choose an existing immutable legacy registration")
            chosen = ExportAlias.parse(
                {
                    "source_id": source_id,
                    "input_id": data.get("input_id"),
                    "peer_id": data.get("peer_id"),
                    "source_revision": digest(source[0]),
                    "disabled": False,
                }
            )
            if any(
                a.source_id == chosen.source_id or a.input_id == chosen.input_id for a in previous
            ):
                raise ContractError("Existing alias identities cannot be replaced or reused")
            peers = await asyncio.to_thread(self.store.overview)
            if not any(str(chosen.peer) == p["peer_id"] and p["sharing"] for p in peers):
                raise ContractError("Choose an existing approved export peer")
            if any(chosen.input_id in cast(list[str], p["shared_input_ids"]) for p in peers):
                raise ContractError("An existing share already reserves that export identity")
            candidate = parse_aliases([a.wire() for a in (*previous, chosen)])
            projected = {r.reading.spec.input_id: r.reading.spec for r in self._project(candidate)}
            if chosen.input_id not in projected:
                raise ContractError("Source is not a unique valid native registration")
            proposed_spec = projected[chosen.input_id].to_wire()
        wire = [a.wire() for a in candidate]
        confirmation = digest(
            {
                "document_revision": self.runtime.document.revision,
                "previous": [a.wire() for a in previous],
                "candidate": wire,
                "spec": proposed_spec,
            }
        )
        return candidate, confirmation, proposed_spec

    async def command(self, action: str, data: dict[str, Any]) -> object:
        async with self.lock:
            if action == "status":
                return await self.status()
            if action == "prepare":
                await self.prepare()
                return await self.status()
            if action == "enable":
                await self.start(str(data["address"]), int(data["port"]))
                return await self.status()
            if action == "disable":
                await self.stop(disable=True)
                return await self.status()
            if self.store is None or self.network is None:
                raise ContractError("Activate a LAN interface first")
            if action in {
                "alias_preview",
                "alias_commit",
                "alias_disable_preview",
                "alias_disable_commit",
            }:
                candidate, token, spec = await self._review_alias(data, disable="disable" in action)
                if action.endswith("preview"):
                    return {
                        "confirmation": token,
                        "aliases": [a.wire() for a in candidate],
                        "new_grants": 0,
                        "spec": spec,
                    }
                if data.get("confirmation") != token:
                    raise ContractError("Preview this exact export alias again before saving")
                options = dict(self.runtime.entry.options)
                options[ALIAS_OPTION] = [a.wire() for a in candidate]
                self.hass.config_entries.async_update_entry(self.runtime.entry, options=options)
                self.local = self._project()
                return await self.status()
            if action in {"display_scope_preview", "display_scope_commit"}:
                raw = data["scope"]
                scope, token = await self._review_display_scope(raw)
                if action == "display_scope_preview":
                    return {
                        "confirmation": token,
                        "scope": raw,
                        "exports": len(scope.exports),
                        "imports": sum(len(ids) for _, ids in scope.imports),
                        "decision_eligible": False,
                    }
                if data.get("confirmation") != token:
                    raise ContractError("Preview this exact display scope again before saving")
                options = dict(self.runtime.entry.options)
                options["display_provider_scope"] = raw
                self.hass.config_entries.async_update_entry(self.runtime.entry, options=options)
                self.display_scope = scope
                self.display_import = dict(scope.imports)
                self.display = {}
                if self.listener is not None:
                    self.listener.display_readings = (
                        self._display_for_peer if scope.exports else None
                    )
                return await self.status()
            if action.startswith("mapped_"):
                if self.mapped is None:
                    raise ContractError("Mapped connection controls are not enabled")
                if (
                    action in {"mapped_preview_share", "mapped_commit_share"}
                    and self.listener is None
                ):
                    raise ContractError("Enable the exporting listener first")
                result = await self.mapped.command(action, data)
                self.refresh_mapped_local()
                self.runtime._wake()
                return result
            peer = UUID(str(data["peer_id"]))
            self.display.pop(peer, None)
            if action in {"pair_export", "pair_import"} and (
                not isinstance(data.get("name"), str)
                or not data["name"].strip()
                or len(data["name"]) > 100
            ):
                raise ContractError("Enter a peer name of up to 100 characters")
            if action in {"pair_export", "share"}:
                if self.listener is None:
                    raise ContractError("Enable the exporting listener first")
                if not isinstance(data.get("share_ids"), list) or not all(
                    isinstance(item, str) for item in data["share_ids"]
                ):
                    raise ContractError("Share selection must be a list of input identifiers")
                choices = frozenset(data["share_ids"])
                permitted = {row.reading.spec.input_id for row in self._project()}
                if not choices <= permitted or any(
                    not peer_allowed(item, peer, self._aliases()) for item in choices
                ):
                    raise ContractError("Select only eligible registered local inputs")
                if action == "pair_export":
                    address = check_peer_address(self.network, str(data["peer_address"]))
                    secret = await asyncio.to_thread(self.store.pair_export, peer, address, choices)
                    await asyncio.to_thread(self.store.set_peer_name, peer, str(data["name"]))
                    return {
                        "credential": secret,
                        "certificate": self.certificate,
                        "fingerprint": self.fingerprint,
                        "origin": f"https://{self.network.ip}:{self.port}",
                        "sender": str(self.store.identity),
                    }
                await asyncio.to_thread(self.store.update_shares, peer, choices)
            elif action == "pair_import":
                origin = str(data["origin"])
                address = check_peer_address(self.network, str(urlsplit(origin).hostname))
                pem, fingerprint = str(data["certificate"]), str(data["fingerprint"])
                if certificate_info(pem, address) != fingerprint:
                    raise ContractError("Independently verify the exact sender fingerprint")
                await asyncio.to_thread(
                    self.store.pair_import, peer, origin, str(data["credential"]), pem, fingerprint
                )
                await asyncio.to_thread(self.store.set_peer_name, peer, str(data["name"]))
                self.accepted = {}
            elif action == "revoke":
                await asyncio.to_thread(
                    partial(self.store.revoke, peer, exporting=True, receiving=True)
                )
                self.accepted = {}
            elif action == "reject":
                await asyncio.to_thread(self.store.reject, peer, str(data["input_id"]))
                self.accepted = {}
            elif action == "accept":
                now = datetime.now(UTC)
                name, revision = str(data["input_id"]), str(data["revision"])
                offers = await asyncio.to_thread(partial(self.store.offered, peer, now=now))
                offer = next(
                    (
                        row
                        for row in offers
                        if row.spec.input_id == name and row.spec.revision == revision
                    ),
                    None,
                )
                if offer is None:
                    raise ContractError("Incoming specification no longer matches")
                local_id = await asyncio.to_thread(
                    partial(
                        self.store.accept,
                        peer,
                        name,
                        revision,
                        maximum_age_seconds=offer.spec.maximum_age_seconds,
                        now=now,
                    )
                )
                return remote_registration(local_id, offer.spec)
            else:
                raise ContractError("Unsupported connection operation")
            self.runtime._wake()
            return await self.status()
