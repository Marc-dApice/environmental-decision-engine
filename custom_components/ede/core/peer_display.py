"""Display-only optional peer envelope; v1 decision snapshot remains unchanged."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from json import dumps, loads
from math import isfinite
from uuid import UUID

from .connections import MAX_BYTES, PeerSnapshot, _unique_object
from .errors import ContractError

HEADER = "X-EDE-Display-Version"
VERSION = "1"
MAX_DISPLAY = 32
MAX_DISPLAY_AGE = 120
LABEL = "Cloud-reported status (physical state unverified)"
KINDS = {
    "zone": {"ON", "OFF"},
    "mode": {"off", "auto", "cool", "heat", "fan_only"},
    "action": {"off", "idle", "cooling", "heating", "fan", "drying"},
}


def valid_value(kind: str, value: object) -> bool:
    if kind == "position":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 <= value <= 100
            and isfinite(value)
        )
    return isinstance(value, str) and kind in KINDS and value in KINDS[kind]


@dataclass(frozen=True, slots=True)
class DisplayReading:
    input_id: str
    spec_revision: str
    kind: str
    value: str | float
    mqtt_received_at: datetime
    connected: bool

    def wire(self) -> dict[str, object]:
        return {
            "input_id": self.input_id,
            "spec_revision": self.spec_revision,
            "kind": self.kind,
            "value": self.value,
            "mqtt_received_at": self.mqtt_received_at.astimezone(UTC).isoformat(),
            "connected": self.connected,
        }

    def present(self, now: datetime) -> dict[str, object]:
        age = (now - self.mqtt_received_at).total_seconds()
        fresh = self.connected and 0 <= age <= MAX_DISPLAY_AGE
        return {
            **self.wire(),
            "value": self.value if fresh else None,
            "last_known": None if fresh else self.value,
            "receipt_age_seconds": age,
            "label": LABEL,
            "status": "reported" if fresh else "last_known",
            "decision_eligible": False,
            "can_animate": False,
        }


def encode_display(
    snapshot: bytes,
    readings: tuple[DisplayReading, ...],
    *,
    sender: UUID,
    receiver: UUID,
    now: datetime,
) -> bytes:
    snap = PeerSnapshot.decode(snapshot, authenticated_sender=sender, receiver=receiver, now=now)
    allowed = {r.spec.input_id: r.spec.revision for r in snap.readings}
    eligible = [r.wire() for r in readings if allowed.get(r.input_id) == r.spec_revision]
    if len(eligible) > MAX_DISPLAY:
        raise ContractError("display scope exceeded")
    payload = dumps(
        {"display_version": 1, "snapshot": loads(snapshot), "display": eligible},
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    if len(payload) > MAX_BYTES:
        raise ContractError("display envelope too large")
    return payload


def decode_display(
    payload: bytes, *, sender: UUID, receiver: UUID, now: datetime
) -> tuple[bytes, tuple[DisplayReading, ...]]:
    if len(payload) > MAX_BYTES:
        raise ContractError("display envelope too large")
    try:
        root = loads(payload, object_pairs_hook=_unique_object)
        if (
            not isinstance(root, dict)
            or set(root) != {"display_version", "snapshot", "display"}
            or type(root["display_version"]) is not int
            or root["display_version"] != 1
        ):
            raise ValueError
        raw = dumps(root["snapshot"], separators=(",", ":"), allow_nan=False).encode()
        snap = PeerSnapshot.decode(raw, authenticated_sender=sender, receiver=receiver, now=now)
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeError) as exc:
        raise ContractError("invalid display envelope") from exc

    # Raw snapshot identity, sequence and contents have been validated; reject only
    # optional display evidence when it is invalid. It can never impact decisions.
    try:
        if not isinstance(root["display"], list) or len(root["display"]) > MAX_DISPLAY:
            raise ValueError
        allowed = {r.spec.input_id: r.spec.revision for r in snap.readings}
        out: list[DisplayReading] = []
        seen = set()
        for record in root["display"]:
            if not isinstance(record, dict) or set(record) != {
                "input_id",
                "spec_revision",
                "kind",
                "value",
                "mqtt_received_at",
                "connected",
            }:
                raise ValueError
            key, rev, kind = (record[k] for k in ("input_id", "spec_revision", "kind"))
            if (
                not all(isinstance(x, str) for x in (key, rev, kind))
                or key in seen
                or allowed.get(key) != rev
                or not valid_value(kind, record["value"])
            ):
                raise ValueError
            when = datetime.fromisoformat(record["mqtt_received_at"])
            if (
                when.utcoffset() != timedelta(0)
                or when > now
                or type(record["connected"]) is not bool
            ):
                raise ValueError
            out.append(DisplayReading(key, rev, kind, record["value"], when, record["connected"]))
            seen.add(key)
        return raw, tuple(out)
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeError):
        return raw, ()
