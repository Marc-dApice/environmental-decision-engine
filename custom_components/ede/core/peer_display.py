"""Generic optional display evidence over existing raw peer scope; never a rule input."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from json import dumps, loads
from math import isfinite
from re import fullmatch
from typing import cast
from uuid import UUID

from .connections import MAX_BYTES, InputSpec, PeerSnapshot, _unique_object
from .contracts import DataType, ScalarValue
from .errors import ContractError

HEADER = "X-EDE-Display-Version"
VERSION = "2"  # incompatible with the earlier application-specific display extension
MAX_DISPLAY = 32
MAX_DISPLAY_AGE = 120


def valid_value(spec: InputSpec, value: object, available: bool) -> bool:
    if value is None:
        return not available
    if spec.data_type is DataType.BOOLEAN:
        return type(value) is bool
    if spec.data_type is DataType.NUMBER:
        return type(value) in (int, float) and isfinite(cast(float, value))
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 256
        or value.lower() in {"unknown", "unavailable"}
    ):
        return False
    return spec.data_type is DataType.TEXT or (
        spec.data_type is DataType.CATEGORICAL and value in spec.allowed_values
    )


@dataclass(frozen=True, slots=True)
class DisplayReading:
    input_id: str
    spec_revision: str
    data_type: DataType
    value: ScalarValue | None
    received_at: datetime
    available: bool
    provenance: str
    maximum_age_seconds: int

    def wire(self) -> dict[str, object]:
        return {
            "input_id": self.input_id,
            "spec_revision": self.spec_revision,
            "data_type": self.data_type.value,
            "value": self.value,
            "received_at": self.received_at.astimezone(UTC).isoformat(),
            "available": self.available,
            "provenance": self.provenance,
        }

    def present(self, now: datetime) -> dict[str, object]:
        age = (now - self.received_at).total_seconds()
        fresh = (
            self.available
            and self.value is not None
            and 0 <= age <= min(MAX_DISPLAY_AGE, self.maximum_age_seconds)
        )
        return {
            **self.wire(),
            "value": self.value if fresh else None,
            "last_known": None if fresh else self.value,
            "receipt_age_seconds": age,
            "status": "reported"
            if fresh
            else "last_known"
            if self.value is not None
            else "unavailable",
            "decision_eligible": False,
            "can_animate": False,
        }


def reading_from_record(
    record: dict[str, object], spec: InputSpec, now: datetime
) -> DisplayReading:
    if set(record) != {
        "input_id",
        "spec_revision",
        "data_type",
        "value",
        "received_at",
        "available",
        "provenance",
    }:
        raise ValueError("invalid display record")
    if (
        record["input_id"] != spec.input_id
        or record["spec_revision"] != spec.revision
        or record["data_type"] != spec.data_type.value
        or type(record["available"]) is not bool
        or not valid_value(spec, record["value"], record["available"])
    ):
        raise ValueError("display specification mismatch")
    when = record["received_at"]
    if not isinstance(when, datetime) or when.utcoffset() != timedelta(0) or when > now:
        raise ValueError("invalid display receipt timestamp")
    provenance = record["provenance"]
    if not isinstance(provenance, str) or not fullmatch(r"[a-zA-Z0-9_. -]{1,80}", provenance):
        raise ValueError("invalid display provenance label")
    return DisplayReading(
        spec.input_id,
        spec.revision,
        spec.data_type,
        cast(ScalarValue | None, record["value"]),
        when,
        record["available"],
        provenance,
        spec.maximum_age_seconds,
    )


def encode_display(
    snapshot: bytes,
    readings: tuple[DisplayReading, ...],
    *,
    sender: UUID,
    receiver: UUID,
    now: datetime,
) -> bytes:
    snap = PeerSnapshot.decode(snapshot, authenticated_sender=sender, receiver=receiver, now=now)
    allowed = {r.spec.input_id: r.spec for r in snap.readings}
    eligible = []
    seen = set()
    for row in readings:
        spec = allowed.get(row.input_id)
        if spec is None:
            continue
        record = row.wire()
        record["received_at"] = row.received_at
        try:
            checked = reading_from_record(record, spec, now)
        except (ValueError, TypeError, OverflowError):
            continue
        if row.input_id in seen:
            raise ContractError("duplicate display input")
        seen.add(row.input_id)
        eligible.append(checked.wire())
    if len(eligible) > MAX_DISPLAY:
        raise ContractError("display scope exceeded")
    payload = dumps(
        {"display_version": int(VERSION), "snapshot": loads(snapshot), "display": eligible},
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
            or root["display_version"] != int(VERSION)
        ):
            raise ValueError
        raw = dumps(root["snapshot"], separators=(",", ":"), allow_nan=False).encode()
        snap = PeerSnapshot.decode(raw, authenticated_sender=sender, receiver=receiver, now=now)
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeError) as exc:
        raise ContractError("invalid display envelope") from exc
    try:
        if not isinstance(root["display"], list) or len(root["display"]) > MAX_DISPLAY:
            raise ValueError
        allowed = {r.spec.input_id: r.spec for r in snap.readings}
        out = []
        seen = set()
        for record in root["display"]:
            if not isinstance(record, dict) or record.get("input_id") in seen:
                raise ValueError
            spec = allowed[record["input_id"]]
            record["received_at"] = datetime.fromisoformat(record["received_at"])
            out.append(reading_from_record(record, spec, now))
            seen.add(spec.input_id)
        return raw, tuple(out)
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeError):
        # Only optional evidence is discarded; the authenticated raw snapshot remains valid.
        return raw, ()
