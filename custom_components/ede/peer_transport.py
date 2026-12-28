"""Loopback-only reference HTTPS transport for isolated EDE connection tests.

No production server or HA listener is started. The production adapter must use
HA's async HTTP helpers, verified LAN interface binding and lifecycle cleanup.
"""

from collections.abc import Callable
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from ssl import PROTOCOL_TLS_CLIENT, PROTOCOL_TLS_SERVER, SSLContext, TLSVersion
from threading import Thread
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

from .core.connections import MAX_BYTES, LocalReading
from .core.errors import ContractError
from .peer_store import PeerRateLimited, PeerStore

SNAPSHOT_PATH = "/ede/peers/v1/snapshot"


class PeerTransportError(ContractError):
    """Sanitized connection failure without credential or response content."""


class _PinnedConnection(HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int,
        certificate: str,
        fingerprint: str,
    ) -> None:
        context = SSLContext(PROTOCOL_TLS_CLIENT)
        context.minimum_version = TLSVersion.TLSv1_2
        context.load_verify_locations(cadata=certificate)
        super().__init__(host, port, context=context, timeout=3)
        self._fingerprint = fingerprint

    def connect(self) -> None:
        super().connect()
        if self.sock is None:
            raise PeerTransportError("TLS connection unavailable")
        # Verify before a scoped credential is written, even for reconnects.
        certificate = self.sock.getpeercert(binary_form=True)
        if not certificate or not compare_digest(
            sha256(certificate).hexdigest(),
            self._fingerprint,
        ):
            self.close()
            raise PeerTransportError("TLS peer fingerprint mismatch")


def pull_once(store: PeerStore, peer: UUID, *, now: datetime) -> None:
    """Read one exact peer snapshot, no redirects or other endpoints."""
    if not store.isolated:
        raise PeerTransportError("reference transport is isolated-only")
    origin, token, certificate, fingerprint, version = store.pull_configuration(peer)
    route = urlsplit(origin)
    if route.hostname != "127.0.0.1" or route.port is None:
        raise PeerTransportError("isolated route required")
    connection = None
    try:
        connection = _PinnedConnection(route.hostname, route.port, certificate, fingerprint)
        connection.request(
            "GET",
            SNAPSHOT_PATH,
            headers={
                "Authorization": f"Bearer {token}",
                "X-EDE-Receiver": str(store.identity),
                "Accept": "application/json",
                "Cache-Control": "no-store",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        with response:
            if response.status != 200:
                raise PeerTransportError(f"peer returned HTTP {response.status}")
            if response.getheader("Content-Type") != "application/json":
                raise PeerTransportError("unexpected response type")
            if response.getheader("Content-Encoding") not in (None, "identity"):
                raise PeerTransportError("unsupported content encoding")
            length = response.getheader("Content-Length")
            if length is None or not length.isdecimal() or int(length) > MAX_BYTES:
                raise PeerTransportError("invalid response size")
            payload = response.read(MAX_BYTES + 1)
            if len(payload) != int(length) or len(payload) > MAX_BYTES:
                raise PeerTransportError("incomplete or oversized snapshot")
        store.receive(peer, payload, now=now, expected_pin=fingerprint, expected_version=version)
    except (OSError, HTTPException, ContractError, ValueError, PermissionError) as exc:
        store.invalidate_link(peer, expected_version=version)
        if isinstance(exc, PeerTransportError):
            raise
        raise PeerTransportError("peer exchange failed") from None
    finally:
        if connection is not None:
            connection.close()


class LoopbackPeerServer:
    """Explicit, bounded, single-worker TLS listener on 127.0.0.1 only."""

    def __init__(
        self,
        store: PeerStore,
        certificate_path: Path,
        private_key_path: Path,
        readings: Callable[[], tuple[LocalReading, ...]],
        clock: Callable[[], datetime],
        *,
        minimum_interval: float = 0.0,
    ) -> None:
        if not store.isolated:
            raise PeerTransportError("reference server is isolated-only")
        if minimum_interval < 0 or minimum_interval > 60:
            raise ValueError("invalid minimum interval")
        last_seen: dict[UUID, float] = {}

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                self.request.settimeout(3)
                super().setup()

            def log_message(self, format: str, *args: object) -> None:
                # Do not emit raw headers, URIs or payloads.
                return

            def _reply(self, status: int, payload: bytes = b"") -> None:
                self.send_response(status)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.send_header("Content-Length", str(len(payload)))
                if status == 200:
                    self.send_header("Content-Type", "application/json")
                if status == 429:
                    self.send_header("Retry-After", str(max(1, int(minimum_interval))))
                self.end_headers()
                if payload:
                    self.wfile.write(payload)
                self.close_connection = True

            def do_GET(self) -> None:
                if self.path != SNAPSHOT_PATH:
                    self._reply(404)
                    return
                if (
                    self.headers.get_all("Content-Length") not in (None, ["0"])
                    or self.headers.get_all("Transfer-Encoding") is not None
                ):
                    self._reply(400)
                    return
                identity = self.headers.get_all("X-EDE-Receiver") or []
                auth = self.headers.get_all("Authorization") or []
                if len(identity) != 1 or len(auth) != 1 or not auth[0].startswith("Bearer "):
                    self._reply(401)
                    return
                try:
                    peer = UUID(identity[0])
                    if peer.version != 4 or str(peer) != identity[0]:
                        raise ValueError
                except ValueError:
                    self._reply(401)
                    return
                try:
                    token = auth[0].removeprefix("Bearer ")

                    def allow_request() -> bool:
                        tick = monotonic()
                        if tick - last_seen.get(peer, -60.0) < minimum_interval:
                            return False
                        last_seen[peer] = tick
                        return True

                    # Verify credentials and rate before reading any source or allocating sequence.
                    payload = store.export_snapshot(
                        peer,
                        self.client_address[0],
                        token,
                        readings,
                        now=clock(),
                        allow_request=allow_request,
                    )
                except PeerRateLimited:
                    self._reply(429)
                    return
                except PermissionError:
                    self._reply(401)
                    return
                except Exception:
                    self._reply(503)
                    return
                self._reply(200, payload)

            def do_POST(self) -> None:
                self._reply(405)

        context = SSLContext(PROTOCOL_TLS_SERVER)
        context.minimum_version = TLSVersion.TLSv1_2
        context.load_cert_chain(certificate_path, private_key_path)

        # Handshake timeout applied before wrapping, avoiding an indefinitely blocked accept.
        class Server(HTTPServer):
            def get_request(self):  # type: ignore[no-untyped-def]
                sock, address = super().get_request()
                sock.settimeout(3)
                try:
                    return context.wrap_socket(sock, server_side=True), address
                except OSError:
                    sock.close()
                    raise

        self._server = Server(("127.0.0.1", 0), Handler)
        self._thread: Thread | None = None

    @property
    def origin(self) -> str:
        return f"https://127.0.0.1:{self._server.server_port}"

    def __enter__(self) -> LoopbackPeerServer:
        self._thread = Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
