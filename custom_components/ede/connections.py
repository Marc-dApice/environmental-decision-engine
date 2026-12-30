"""Admin-owned EDE LAN connection lifecycle. Disabled until explicitly activated."""

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from ipaddress import IPv4Interface
from pathlib import Path
from sqlite3 import Error as SQLiteError
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit
from uuid import UUID

from homeassistant.components.network import async_get_adapters
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .core.configuration import EDEConfiguration
from .core.connections import IncomingInputs, LocalReading
from .core.errors import ContractError
from .core.mapped_exchange import LocalMappedOffer
from .core.normalization import SourceReport
from .core.peer_display import DisplayReading
from .passive_mqtt_display import PassiveMQTTDisplay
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
        self.passive_display = PassiveMQTTDisplay(self.hass)
        self.display: dict[UUID, tuple[DisplayReading, ...]] = {}
        self.display_export: frozenset[UUID] = frozenset()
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
        self.local = project_local(self.hass, self.runtime.document, self.store.identity)
        listener = None
        settings = self.runtime.entry.options.get("passive_display", {})
        bindings: object = None
        self.display_export = frozenset()
        self.display_import = {}
        try:
            if not isinstance(settings, dict) or set(settings) - {
                "bindings",
                "export_peers",
                "import_inputs",
            }:
                raise ContractError("invalid passive display settings")
            export_peers = settings.get("export_peers", [])
            import_inputs = settings.get("import_inputs", {})
            if (
                not isinstance(export_peers, list)
                or len(export_peers) > 32
                or not all(isinstance(v, str) for v in export_peers)
            ):
                raise ContractError("invalid explicit export peers")
            if not isinstance(import_inputs, dict) or len(import_inputs) > 32:
                raise ContractError("invalid explicit import peers")
            for k, vals in import_inputs.items():
                if (
                    not isinstance(k, str)
                    or not isinstance(vals, list)
                    or len(vals) > 32
                    or not all(
                        isinstance(v, str)
                        and v.startswith("ede_input.")
                        and not v.startswith("ede_input.peer_")
                        for v in vals
                    )
                ):
                    raise ContractError("invalid explicit import scope")
            self.display_export = frozenset(UUID(x) for x in export_peers)
            self.display_import = {UUID(k): frozenset(v) for k, v in import_inputs.items()}
            if any(x.version != 4 for x in (*self.display_export, *self.display_import)):
                raise ContractError("invalid peer identity")
            bindings = settings.get("bindings") if port else None
            if bindings:
                from .passive_mqtt_display import Binding

                peers = await asyncio.to_thread(self.store.overview)
                grants = {
                    UUID(str(peer["peer_id"])): set(cast(list[str], peer["shared_input_ids"]))
                    for peer in peers
                    if peer["sharing"]
                }
                if (
                    not isinstance(bindings, list)
                    or not self.display_export
                    or not self.display_export <= grants.keys()
                ):
                    raise ContractError("passive display needs explicit already-shared export peer")
                approved_ids = {Binding.from_config(row).input_id for row in bindings}
                if any(not approved_ids <= grants[peer] for peer in self.display_export):
                    raise ContractError("display topic is outside exact prior share scope")
                registry_ids = {
                    r["identifier"]: r["registry_id"]
                    for r in cast(
                        list[dict[str, str]],
                        self.runtime.document.to_dict().get("registered_inputs", []),
                    )
                    if r.get("registry_id")
                }
                await self.passive_display.start(bindings, self.local, registry_ids)
        except (
            ImportError,
            KeyError,
            OSError,
            ContractError,
            HomeAssistantError,
            ValueError,
            TypeError,
        ):
            # Optional configuration failure cannot disable the existing raw/mapped connection.
            self.passive_display.stop()
            bindings = None
            self.display_export = frozenset()
            self.display_import = {}
        if port:
            context, pem, pin = await asyncio.to_thread(server_certificate, self.directory, address)
            listener = LANListener(
                self.store,
                network,
                lambda: self.local,
                display_readings=(
                    lambda peer: self.passive_display.snapshot()
                    if peer in self.display_export
                    else ()
                )
                if bindings
                else None,
                mapped_store=self.mapped.store if self.mapped is not None else None,
                mapped_offers=(lambda: self.mapped_local) if self.mapped is not None else None,
            )
            try:
                await listener.start(port, context)
            except BaseException:
                self.passive_display.stop()
                raise
            self.certificate, self.fingerprint = pem, pin
        self.network, self.listener, self.port = network, listener, port
        self.hass.data.setdefault(_ACTIVE, {})[self.runtime.entry.entry_id] = (address, port)
        self.task = self.runtime.entry.async_create_background_task(
            self.hass, self._poll(), "EDE peer snapshots"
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
        self.passive_display.stop()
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
        self.local = project_local(self.hass, self.runtime.document, self.store.identity)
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
                        valid = []
                        for record in records:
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
        local = (
            project_local(self.hass, self.runtime.document, self.store.identity)
            if self.store
            else ()
        )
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
                permitted = {
                    row.reading.spec.input_id
                    for row in project_local(self.hass, self.runtime.document, self.store.identity)
                }
                if not choices <= permitted:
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
