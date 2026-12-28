"""Portable, read-only EDE peer snapshot contract. No HA or network dependencies."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import ip_address, ip_network
from json import JSONDecodeError, dumps, loads
from math import isfinite
from re import fullmatch
from typing import cast
from urllib.parse import urlsplit
from uuid import UUID

from .contracts import RESERVED_STATES, DataType, ExpectedUpdateBehavior, ScalarValue
from .errors import ContractError
from .identifiers import validate_dotted_identifier
from .observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
    require_aware,
)

MAX_BYTES = 256 * 1024
MAX_READINGS = 200
MAX_SECONDS = 86400 * 30
_LAN_NETWORKS = tuple(
    ip_network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def lan_endpoint(value: str) -> str:
    """Validate a numeric private-LAN HTTPS origin, not a discovery or redirect target."""
    if not isinstance(value, str) or len(value) > 128 or any(char.isspace() for char in value):
        raise ContractError("invalid LAN endpoint")
    try:
        route = urlsplit(value)
        hostname = route.hostname
        if hostname is None or "%" in hostname:
            raise ValueError("not a numeric address")
        address = ip_address(hostname)
        port = route.port
    except ValueError as exc:
        raise ContractError("invalid LAN endpoint") from exc
    if (
        route.scheme != "https"
        or route.username is not None
        or route.password is not None
        or route.path not in ("", "/")
        or route.query
        or route.fragment
        or port is None
        or not 1 <= port <= 65535
        or not any(address in network for network in _LAN_NETWORKS)
    ):
        raise ContractError("private HTTPS origin with explicit port required")
    host = f"[{address}]" if address.version == 6 else str(address)
    canonical = f"https://{host}:{port}"
    if value not in (canonical, canonical + "/"):
        raise ContractError("noncanonical LAN endpoint")
    return canonical


def _object(value: object, fields: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ContractError("unexpected or missing snapshot fields")
    return cast(dict[str, object], value)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("duplicate JSON field")
        result[key] = value
    return result


def _string(value: object, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ContractError("invalid text field")
    return value


def _integer(value: object, maximum: int = MAX_SECONDS) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ContractError("invalid positive integer")
    return value


def _canonical(value: object) -> bytes:
    return dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _peer(value: object) -> UUID:
    try:
        identifier = UUID(_string(value, 36))
    except ValueError as exc:
        raise ContractError("invalid peer identity") from exc
    if identifier.version != 4 or str(identifier) != value:
        raise ContractError("peer identity must be a canonical random UUID")
    return identifier


@dataclass(frozen=True, slots=True)
class InputSpec:
    """Owner-reviewed export specification, independent of the network polling interval."""

    input_id: str
    display_name: str
    data_type: DataType
    unit: str | None
    allowed_values: tuple[str, ...]
    update_behavior: ExpectedUpdateBehavior
    expected_interval_seconds: int | None
    maximum_age_seconds: int
    binding_revision: str | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "input_id": self.input_id,
            "display_name": self.display_name,
            "data_type": self.data_type.value,
            "unit": self.unit,
            "allowed_values": list(self.allowed_values),
            "update_behavior": self.update_behavior.value,
            "expected_interval_seconds": self.expected_interval_seconds,
            "maximum_age_seconds": self.maximum_age_seconds,
            "binding_revision": self.binding_revision,
        }

    @property
    def revision(self) -> str:
        return sha256(_canonical(self.to_wire())).hexdigest()

    @classmethod
    def from_wire(cls, value: object) -> InputSpec:
        row = _object(
            value,
            {
                "input_id",
                "display_name",
                "data_type",
                "unit",
                "allowed_values",
                "update_behavior",
                "expected_interval_seconds",
                "maximum_age_seconds",
                "binding_revision",
            },
        )
        input_id = validate_dotted_identifier(_string(row["input_id"]))
        if not input_id.startswith("ede_input.") or input_id.startswith("ede_input.peer_"):
            raise ContractError("only registered input identifiers are supported")
        try:
            kind = DataType(_string(row["data_type"]))
            behavior = ExpectedUpdateBehavior(_string(row["update_behavior"]))
        except ValueError as exc:
            raise ContractError("unsupported input specification") from exc
        unit = None if row["unit"] is None else _string(row["unit"], 40)
        if unit is not None and kind is not DataType.NUMBER:
            raise ContractError("only numeric inputs may declare units")
        options = row["allowed_values"]
        if not isinstance(options, list) or len(options) > 100:
            raise ContractError("invalid category options")
        allowed = tuple(_string(item, 100) for item in options)
        if (
            len(set(allowed)) != len(allowed)
            or any(item.casefold() in RESERVED_STATES for item in allowed)
            or (kind is DataType.CATEGORICAL) != bool(allowed)
        ):
            raise ContractError("invalid category options")
        interval = row["expected_interval_seconds"]
        expected = None if interval is None else _integer(interval)
        if (
            behavior in (ExpectedUpdateBehavior.POLLING, ExpectedUpdateBehavior.PUSH_WITH_HEARTBEAT)
            and expected is None
        ):
            raise ContractError("periodic inputs require an expected interval")
        fingerprint = row["binding_revision"]
        if fingerprint is not None and (
            not isinstance(fingerprint, str) or not fullmatch(r"[0-9a-f]{64}", fingerprint)
        ):
            raise ContractError("invalid source binding revision")
        return cls(
            input_id,
            _string(row["display_name"]),
            kind,
            unit,
            allowed,
            behavior,
            expected,
            _integer(row["maximum_age_seconds"]),
            fingerprint,
        )

    def accepts(self, value: object) -> bool:
        if self.data_type is DataType.BOOLEAN:
            return type(value) is bool
        if self.data_type is DataType.NUMBER:
            return (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and abs(value) <= 1e100
                and isfinite(value)
            )
        if not isinstance(value, str) or len(value) > 1024 or value.casefold() in RESERVED_STATES:
            return False
        return self.data_type is DataType.TEXT or value in self.allowed_values


@dataclass(frozen=True, slots=True)
class SharedReading:
    spec: InputSpec
    observed_at: datetime | None
    status: ObservationStatus
    value: ScalarValue | None
    quality: QualityClassification
    provenance: ObservationProvenance
    timestamp_kind: str
    confidence: float

    def to_wire(self) -> dict[str, object]:
        if self.observed_at is not None:
            require_aware(self.observed_at, "observed_at")
        return {
            "spec": self.spec.to_wire(),
            "spec_revision": self.spec.revision,
            "observed_at": self.observed_at.astimezone(UTC).isoformat()
            if self.observed_at is not None
            else None,
            "status": self.status.value,
            "value": self.value,
            "quality": self.quality.value,
            "provenance": self.provenance.value,
            "timestamp_kind": self.timestamp_kind,
            "confidence": self.confidence,
        }

    @classmethod
    def from_wire(cls, raw: object, *, now: datetime) -> SharedReading:
        row = _object(
            raw,
            {
                "spec",
                "spec_revision",
                "observed_at",
                "status",
                "value",
                "quality",
                "provenance",
                "timestamp_kind",
                "confidence",
            },
        )
        spec = InputSpec.from_wire(row["spec"])
        if row["spec_revision"] != spec.revision:
            raise ContractError("specification revision mismatch")
        observed = None
        if row["observed_at"] is not None:
            try:
                text = _string(row["observed_at"], 64)
                if not fullmatch(
                    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|\+00:00)", text
                ):
                    raise ContractError("observation time must be RFC3339 UTC")
                observed = datetime.fromisoformat(text)
            except ValueError as exc:
                raise ContractError("invalid observation time") from exc
            require_aware(observed, "observed_at")
            observed = observed.astimezone(UTC)
            if observed > now + timedelta(seconds=30):
                raise ContractError("observation time is in the future")
        try:
            status = ObservationStatus(_string(row["status"]))
            quality = QualityClassification(_string(row["quality"]))
            provenance = ObservationProvenance(_string(row["provenance"]))
        except ValueError as exc:
            raise ContractError("invalid observation status") from exc
        timestamp_kind = _string(row["timestamp_kind"])
        if timestamp_kind not in {"provider_observation", "ha_state_report", "unknown"}:
            raise ContractError("unsupported source timestamp kind")
        if timestamp_kind == "unknown" and observed is not None:
            raise ContractError("unknown timestamp kind cannot claim a source time")
        confidence = row["confidence"]
        if (
            not isinstance(confidence, (int, float))
            or isinstance(confidence, bool)
            or not 0 <= confidence <= 1
            or not isfinite(confidence)
        ):
            raise ContractError("invalid source confidence")
        value = row["value"]
        if status is ObservationStatus.AVAILABLE:
            if observed is None or not spec.accepts(value):
                raise ContractError("available reading requires a typed value and source time")
        elif value is not None:
            raise ContractError("unavailable or unknown reading cannot carry a value")
        return cls(
            spec,
            observed,
            status,
            cast(ScalarValue | None, value),
            quality,
            provenance,
            timestamp_kind,
            float(confidence),
        )


@dataclass(frozen=True, slots=True)
class PeerSnapshot:
    sender: UUID
    receiver: UUID
    sequence: int
    readings: tuple[SharedReading, ...]

    def encode(self) -> bytes:
        return _canonical(
            {
                "version": 1,
                "sender": str(self.sender),
                "receiver": str(self.receiver),
                "sequence": self.sequence,
                "readings": [row.to_wire() for row in self.readings],
            }
        )

    @classmethod
    def decode(
        cls,
        payload: bytes,
        *,
        authenticated_sender: UUID,
        receiver: UUID,
        now: datetime,
    ) -> PeerSnapshot:
        """Authentication is supplied exclusively by the verified transport adapter."""
        require_aware(now, "now")
        if len(payload) > MAX_BYTES:
            raise ContractError("snapshot exceeds resource limit")
        try:
            raw = loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeError, JSONDecodeError, RecursionError, ValueError) as exc:
            raise ContractError("malformed snapshot") from exc
        row = _object(raw, {"version", "sender", "receiver", "sequence", "readings"})
        if type(row["version"]) is not int or row["version"] != 1:
            raise ContractError("unsupported protocol version")
        sender = _peer(row["sender"])
        destination = _peer(row["receiver"])
        if sender != authenticated_sender or destination != receiver or sender == destination:
            raise ContractError("snapshot identity mismatch")
        items = row["readings"]
        if not isinstance(items, list) or len(items) > MAX_READINGS:
            raise ContractError("snapshot exceeds input count limit")
        readings = tuple(SharedReading.from_wire(item, now=now) for item in items)
        if len({reading.spec.input_id for reading in readings}) != len(readings):
            raise ContractError("duplicate input identity")
        return cls(sender, destination, _integer(row["sequence"], 2**63 - 1), readings)


@dataclass(frozen=True, slots=True)
class LocalReading:
    """A trusted local registry adapter supplies this; imported data retains remote origin."""

    origin: UUID
    reading: SharedReading


def build_snapshot(
    sender: UUID,
    receiver: UUID,
    sequence: int,
    share_ids: frozenset[str],
    candidates: tuple[LocalReading, ...],
    *,
    now: datetime,
) -> bytes:
    """Build only a peer's explicitly selected, locally originated registered inputs."""
    selected = tuple(
        item.reading
        for item in candidates
        if item.origin == sender and item.reading.spec.input_id in share_ids
    )
    payload = PeerSnapshot(sender, receiver, sequence, selected).encode()
    PeerSnapshot.decode(payload, authenticated_sender=sender, receiver=receiver, now=now)
    return payload


class IncomingInputs:
    """In-memory reference receiver; HA adapter must persist replay and approval state."""

    def __init__(self, identity: UUID) -> None:
        self.identity = identity
        self._sequence: dict[UUID, int] = {}
        self._enabled: set[UUID] = set()
        self._readings: dict[tuple[UUID, str], SharedReading] = {}
        self._accepted: dict[tuple[UUID, str], tuple[str, int]] = {}

    def enable_peer(self, peer: UUID) -> None:
        """Only an independently confirmed pairing may call this method."""
        if peer == self.identity or peer.version != 4:
            raise ContractError("invalid peer")
        if peer not in self._enabled and len(self._enabled) >= 32:
            raise ContractError("too many paired peers")
        self._enabled.add(peer)

    def receive(self, payload: bytes, *, authenticated_sender: UUID, now: datetime) -> None:
        if authenticated_sender not in self._enabled:
            raise ContractError("peer is not enabled")
        snapshot = PeerSnapshot.decode(
            payload,
            authenticated_sender=authenticated_sender,
            receiver=self.identity,
            now=now,
        )
        if snapshot.sequence <= self._sequence.get(snapshot.sender, 0):
            raise ContractError("replayed or out-of-order snapshot")
        rows = {(snapshot.sender, item.spec.input_id): item for item in snapshot.readings}
        for key, new in rows.items():
            prior = self._readings.get(key)
            if (
                prior is not None
                and prior.spec.revision == new.spec.revision
                and prior.observed_at is not None
                and new.observed_at is not None
                and new.observed_at < prior.observed_at
            ):
                raise ContractError("source observation moved backwards")
            if (
                prior is not None
                and prior.spec.revision == new.spec.revision
                and prior.observed_at == new.observed_at
                and new.observed_at is not None
                and prior.status is ObservationStatus.AVAILABLE
                and new.status is ObservationStatus.AVAILABLE
                and prior.value != new.value
            ):
                raise ContractError("conflicting value at the same observation time")
        # Invalidate approval after revocation or any observed semantic change, even if reverted.
        for key, old in tuple(self._readings.items()):
            if key[0] == snapshot.sender:
                if key not in rows or old.spec.revision != rows[key].spec.revision:
                    self._accepted.pop(key, None)
                del self._readings[key]
        self._readings.update(rows)
        self._sequence[snapshot.sender] = snapshot.sequence

    def offered(self, peer: UUID | None = None) -> tuple[tuple[UUID, SharedReading], ...]:
        return tuple(
            (key[0], row) for key, row in self._readings.items() if peer is None or key[0] == peer
        )

    def accept(self, peer: UUID, input_id: str, revision: str, *, maximum_age_seconds: int) -> str:
        key = (peer, input_id)
        row = self._readings.get(key)
        if row is None or revision != row.spec.revision:
            raise ContractError("incoming specification changed or is missing")
        self._accepted[key] = (revision, _integer(maximum_age_seconds))
        return self.local_identifier(peer, input_id)

    @staticmethod
    def local_identifier(peer: UUID, input_id: str) -> str:
        digest = sha256(_canonical([str(peer), input_id])).hexdigest()
        return f"ede_input.peer_{digest}"

    def reject(self, peer: UUID, input_id: str) -> None:
        self._accepted.pop((peer, input_id), None)

    def revoke_peer(self, peer: UUID) -> None:
        self._enabled.discard(peer)
        for key in tuple(self._readings):
            if key[0] == peer:
                del self._readings[key]
                self._accepted.pop(key, None)
        # Keep the sequence high-water mark; removal does not enable replay.

    def usable(self, peer: UUID, input_id: str, *, now: datetime) -> SharedReading | None:
        require_aware(now, "now")
        key = (peer, input_id)
        row = self._readings.get(key)
        approval = self._accepted.get(key)
        if (
            row is None
            or approval is None
            or row.spec.revision != approval[0]
            or row.status is not ObservationStatus.AVAILABLE
            or row.quality not in {QualityClassification.VALID, QualityClassification.VERIFIED}
            or row.observed_at is None
        ):
            return None
        age = now - row.observed_at
        limit = timedelta(seconds=min(approval[1], row.spec.maximum_age_seconds))
        return row if timedelta(0) <= age <= limit else None
