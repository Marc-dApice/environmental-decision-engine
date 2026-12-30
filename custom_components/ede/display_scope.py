"""Explicit owner-reviewed per-provider/per-peer scope for optional display records."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .core.connections import LocalReading
from .core.contracts import DataType
from .core.errors import ContractError
from .core.peer_display import DisplayReading, reading_from_record
from .display_provider_api import provider_snapshot


@dataclass(frozen=True, slots=True)
class DisplayGrant:
    peer_id: UUID
    provider_entry_id: str
    input_id: str
    registry_id: str
    spec_revision: str
    data_type: DataType


@dataclass(frozen=True, slots=True)
class DisplayScope:
    exports: tuple[DisplayGrant, ...] = ()
    imports: tuple[tuple[UUID, frozenset[str]], ...] = ()


def _peer(value: object) -> UUID:
    if not isinstance(value, str):
        raise ContractError("Invalid peer identity")
    result = UUID(value)
    if result.version != 4:
        raise ContractError("Invalid peer identity")
    return result


def parse_scope(value: object) -> DisplayScope:
    if value is None or value == {}:
        return DisplayScope()
    if (
        not isinstance(value, dict)
        or set(value) != {"version", "exports", "imports"}
        or type(value["version"]) is not int
        or value["version"] != 1
    ):
        raise ContractError("Explicit generic display scope required")
    exports, imports = value["exports"], value["imports"]
    if (
        not isinstance(exports, list)
        or len(exports) > 128
        or not isinstance(imports, dict)
        or len(imports) > 32
    ):
        raise ContractError("Display scope exceeds limit")
    rows = []
    seen = set()
    counts: dict[UUID, int] = {}
    for row in exports:
        if (
            not isinstance(row, dict)
            or set(row)
            != {
                "peer_id",
                "provider_entry_id",
                "input_id",
                "registry_id",
                "spec_revision",
                "data_type",
            }
            or not all(isinstance(x, str) and 1 <= len(x) <= 256 for x in row.values())
        ):
            raise ContractError("Invalid explicit display grant")
        peer = _peer(row["peer_id"])
        key = (peer, row["input_id"])
        if (
            key in seen
            or not row["input_id"].startswith("ede_input.")
            or row["input_id"].startswith("ede_input.peer_")
        ):
            raise ContractError("Duplicate or nonlocal display input")
        counts[peer] = counts.get(peer, 0) + 1
        if counts[peer] > 32:
            raise ContractError("Per-peer display scope exceeds limit")
        seen.add(key)
        rows.append(
            DisplayGrant(
                peer,
                row["provider_entry_id"],
                row["input_id"],
                row["registry_id"],
                row["spec_revision"],
                DataType(row["data_type"]),
            )
        )
    inbound = []
    for peer, ids in imports.items():
        if (
            not isinstance(ids, list)
            or len(ids) > 32
            or not all(
                isinstance(x, str)
                and x.startswith("ede_input.")
                and not x.startswith("ede_input.peer_")
                for x in ids
            )
            or len(set(ids)) != len(ids)
        ):
            raise ContractError("Invalid receive scope")
        inbound.append((_peer(peer), frozenset(ids)))
    return DisplayScope(tuple(rows), tuple(inbound))


@callback
def collect_display_readings(
    hass: HomeAssistant,
    peer: UUID,
    scope: DisplayScope,
    local: tuple[LocalReading, ...],
    registered: Mapping[str, Mapping[str, object]],
    now: datetime,
) -> tuple[DisplayReading, ...]:
    """Require exact current source registration/spec/grant; provider data never changes raw."""
    current = {x.reading.spec.input_id: x.reading.spec for x in local}
    registry = er.async_get(hass)
    providers: dict[str, tuple[Mapping[str, object], ...]] = {}
    out = []
    for grant in scope.exports:
        if grant.peer_id != peer:
            continue
        spec = current.get(grant.input_id)
        registration = registered.get(grant.input_id)
        if (
            spec is None
            or spec.revision != grant.spec_revision
            or spec.data_type is not grant.data_type
            or registration is None
            or registration.get("registry_id") != grant.registry_id
        ):
            continue
        entity = registry.async_get(grant.registry_id)
        if entity is None or entity.disabled or entity.entity_id != registration.get("entity_id"):
            continue
        if grant.provider_entry_id not in providers:
            providers[grant.provider_entry_id] = provider_snapshot(hass, grant.provider_entry_id)
        matching = [
            r for r in providers[grant.provider_entry_id] if r.get("input_id") == grant.input_id
        ]
        if len(matching) != 1:
            continue
        record = dict(matching[0])
        identity = record.pop("registry_id", None)
        if identity != grant.registry_id:
            continue
        try:
            out.append(reading_from_record(record, spec, now))
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return tuple(out)
