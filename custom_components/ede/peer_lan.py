"""Native asynchronous TLS transport for explicitly paired EDE LAN peers."""

import asyncio
import ssl
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from ipaddress import IPv4Address, IPv4Interface
from time import monotonic
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from aiohttp import ClientError, ClientSession, ClientTimeout, Fingerprint, web

from .core.connections import MAX_BYTES, LocalReading, lan_endpoint
from .core.errors import ContractError
from .core.mapped_exchange import LocalMappedOffer
from .core.peer_display import HEADER, VERSION, DisplayReading, decode_display, encode_display
from .peer_identity import certificate_info
from .peer_mapped_store import MappedPeerStore
from .peer_store import PeerRateLimited, PeerStore
from .peer_transport import MAPPED_PATH, SNAPSHOT_PATH, PeerTransportError


def local_network(address: str, adapters: Sequence[Mapping[str, Any]]) -> IPv4Interface:
    """Only an explicitly selected enabled private IPv4 interface is supported in v1."""
    lan_endpoint(f"https://{address}:443")
    ip = IPv4Address(address)
    for adapter in adapters:
        if adapter.get("enabled"):
            for item in adapter.get("ipv4", []):
                if item["address"] == address:
                    interface = IPv4Interface(f"{ip}/{item['network_prefix']}")
                    if interface.network.prefixlen >= 8 and ip not in (
                        interface.network.network_address,
                        interface.network.broadcast_address,
                    ):
                        return interface
    raise ContractError("Choose an enabled private LAN interface")


def check_peer_address(network: IPv4Interface, address: str) -> str:
    lan_endpoint(f"https://{address}:443")
    ip = IPv4Address(address)
    if ip not in network.network or ip in (
        network.ip,
        network.network.network_address,
        network.network.broadcast_address,
    ):
        raise ContractError("Peer must be another host on the selected LAN subnet")
    return str(ip)


async def _pull_snapshot(
    session: ClientSession,
    *,
    origin: str,
    token: str,
    certificate: str,
    fingerprint: str,
    identity: UUID,
    network: IPv4Interface,
    path: str,
    display: bool = False,
) -> tuple[bytes, str | None]:
    """Shared pinned GET behavior; never accept redirects or oversized/compressed bodies."""
    route = urlsplit(origin)
    check_peer_address(network, str(route.hostname))
    if certificate_info(certificate, str(route.hostname)) != fingerprint:
        raise PeerTransportError("certificate pin changed")
    async with session.get(
        origin + path,
        headers={
            "Authorization": f"Bearer {token}",
            "X-EDE-Receiver": str(identity),
            "Accept": "application/json",
            "Cache-Control": "no-store",
            **({HEADER: VERSION} if display else {}),
        },
        ssl=Fingerprint(bytes.fromhex(fingerprint)),
        allow_redirects=False,
        timeout=ClientTimeout(total=5),
        auto_decompress=False,
    ) as response:
        if (
            response.status != 200
            or response.content_type != "application/json"
            or response.headers.get("Content-Encoding") not in (None, "identity")
            or response.content_length is None
            or response.content_length > MAX_BYTES
        ):
            raise PeerTransportError("invalid peer response")
        body = bytearray()
        async for chunk in response.content.iter_chunked(16384):
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise PeerTransportError("oversized peer response")
        if len(body) != response.content_length:
            raise PeerTransportError("incomplete peer response")
        return bytes(body), response.headers.get(HEADER)


async def pull_peer(
    session: ClientSession,
    store: PeerStore,
    peer: UUID,
    network: IPv4Interface,
    *,
    display: bool = False,
) -> tuple[DisplayReading, ...]:
    """Validate route and pin before sending scoped bearer; bound entire request."""
    origin, token, certificate, fingerprint, version = await asyncio.to_thread(
        store.pull_configuration, peer
    )
    try:
        body, display_version = await _pull_snapshot(
            session,
            origin=origin,
            token=token,
            certificate=certificate,
            fingerprint=fingerprint,
            identity=store.identity,
            network=network,
            path=SNAPSHOT_PATH,
            display=display,
        )
        readings: tuple[DisplayReading, ...] = ()
        if display_version is not None:
            if not display or display_version != VERSION:
                raise PeerTransportError("unexpected display version")
            body, readings = decode_display(
                body, sender=peer, receiver=store.identity, now=datetime.now(UTC)
            )
        await asyncio.to_thread(
            partial(
                store.receive,
                peer,
                body,
                now=datetime.now(UTC),
                expected_pin=fingerprint,
                expected_version=version,
            )
        )
        return readings
    except (ClientError, TimeoutError, OSError, PermissionError, ContractError, ValueError):
        await asyncio.to_thread(partial(store.invalidate_link, peer, expected_version=version))
        raise PeerTransportError("peer exchange failed") from None


async def pull_mapped_peer(
    session: ClientSession,
    store: MappedPeerStore,
    peer: UUID,
    network: IPv4Interface,
) -> None:
    """Native asynchronous v2 transfer; no fallback and no v1 receipt mutation."""
    origin, token, certificate, fingerprint, version = await asyncio.to_thread(
        store.pull_configuration, peer
    )
    try:
        body, display_version = await _pull_snapshot(
            session,
            origin=origin,
            token=token,
            certificate=certificate,
            fingerprint=fingerprint,
            identity=store.base.identity,
            network=network,
            path=MAPPED_PATH,
        )
        if display_version is not None:
            raise PeerTransportError("unexpected display on mapped exchange")
        await asyncio.to_thread(
            partial(
                store.receive,
                peer,
                body,
                now=datetime.now(UTC),
                expected_pin=fingerprint,
                expected_version=version,
            )
        )
    except (ClientError, TimeoutError, OSError, PermissionError, ContractError, ValueError):
        # An independently revoked/rotated pairing must not mutate the new generation.
        with suppress(PermissionError, ContractError):
            await asyncio.to_thread(
                partial(store.disconnect, peer, now=datetime.now(UTC), expected_version=version)
            )
        raise PeerTransportError("mapped peer exchange failed") from None


class LANListener:
    """Single read-only route, dedicated TLS port, bounded authenticated snapshots."""

    def __init__(
        self,
        store: PeerStore,
        network: IPv4Interface,
        readings: Callable[[], tuple[LocalReading, ...]],
        *,
        display_readings: Callable[[UUID], tuple[DisplayReading, ...]] | None = None,
        peer_readings: Callable[[UUID], tuple[LocalReading, ...]] | None = None,
        mapped_store: MappedPeerStore | None = None,
        mapped_offers: Callable[[], tuple[LocalMappedOffer, ...]] | None = None,
    ) -> None:
        if (mapped_store is None) != (mapped_offers is None) or (
            mapped_store is not None
            and (mapped_store.base is not store or not network.ip.is_loopback)
        ):
            raise ContractError("mapped route requires the exact same isolated pairing store")
        self.mapped_store = mapped_store
        self.mapped_offers = mapped_offers
        self.store = store
        self.network = network
        self.readings = readings
        self.peer_readings = peer_readings
        self.display_readings = display_readings
        self.runner: web.AppRunner | None = None
        self.lock = asyncio.Lock()
        self.last_seen: dict[tuple[str, UUID], float] = {}

    async def start(self, port: int, context: ssl.SSLContext) -> None:
        if self.runner is not None or not 1024 <= port <= 65535:
            raise ContractError("invalid or already active listener")
        app = web.Application(client_max_size=1024)
        app.router.add_get(SNAPSHOT_PATH, self._get, allow_head=False)
        if self.mapped_store is not None:
            app.router.add_get(MAPPED_PATH, self._get, allow_head=False)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=2, keepalive_timeout=5)
        await runner.setup()
        try:
            await web.TCPSite(runner, str(self.network.ip), port, ssl_context=context).start()
        except BaseException:
            await runner.cleanup()
            raise
        self.runner = runner

    async def close(self) -> None:
        if self.runner is not None:
            runner, self.runner = self.runner, None
            await runner.cleanup()

    async def _get(self, request: web.Request) -> web.Response:
        def reply(status: int, payload: bytes = b"", *, display: bool = False) -> web.Response:
            return web.Response(
                status=status,
                body=payload,
                headers={
                    "Cache-Control": "no-store",
                    **({HEADER: VERSION} if display else {}),
                    **({"Retry-After": "5"} if status == 429 else {}),
                },
                content_type="application/json" if status == 200 else None,
            )

        if request.query_string or request.can_read_body:
            return reply(400)
        try:
            address = check_peer_address(self.network, str(request.remote))
            identities = request.headers.getall("X-EDE-Receiver", [])
            auth = request.headers.getall("Authorization", [])
            if len(identities) != 1 or len(auth) != 1 or not auth[0].startswith("Bearer "):
                return reply(401)
            peer = UUID(identities[0])
            if peer.version != 4 or str(peer) != identities[0]:
                return reply(401)
        except (ValueError, ContractError):
            return reply(401)
        if self.lock.locked():
            return reply(429)
        async with self.lock:
            # Snapshot candidates are a previously assembled immutable local projection.
            # Do not call the HA state machine from the executor thread.
            candidates = self.readings
            if self.peer_readings is not None:
                selected = self.peer_readings(peer)

                def selected_candidates() -> tuple[LocalReading, ...]:
                    return selected

                candidates = selected_candidates
            display_requested = request.path == SNAPSHOT_PATH and request.headers.getall(
                HEADER, []
            ) == [VERSION]
            request_key = (request.path, peer)

            def allow_request() -> bool:
                tick = monotonic()
                if tick - self.last_seen.get(request_key, -60) < 5:
                    return False
                self.last_seen[request_key] = tick
                return True

            try:
                if request.path == MAPPED_PATH:
                    if self.mapped_store is None or self.mapped_offers is None:
                        return reply(404)
                    payload = await asyncio.to_thread(
                        partial(
                            self.mapped_store.export_snapshot,
                            peer,
                            address,
                            auth[0][7:],
                            self.mapped_offers,
                            now=datetime.now(UTC),
                            allow_request=allow_request,
                            require_reviewed=True,
                        )
                    )
                else:
                    payload = await asyncio.to_thread(
                        partial(
                            self.store.export_snapshot,
                            peer,
                            address,
                            auth[0][7:],
                            candidates,
                            now=datetime.now(UTC),
                            allow_request=allow_request,
                        )
                    )
            except PeerRateLimited:
                return reply(429)
            except PermissionError:
                return reply(401)
            except (ContractError, OSError, ValueError):
                return reply(503)
            if display_requested and self.display_readings is not None:
                try:
                    payload = encode_display(
                        payload,
                        self.display_readings(peer),
                        sender=self.store.identity,
                        receiver=peer,
                        now=datetime.now(UTC),
                    )
                except Exception:
                    # Optional display failure must not invalidate an otherwise valid raw snapshot.
                    return reply(200, payload)
                return reply(200, payload, display=True)
        return reply(200, payload)
