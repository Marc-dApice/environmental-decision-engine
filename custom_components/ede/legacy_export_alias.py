"""Explicit export identities for immutable legacy registrations, never local aliases."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from re import fullmatch
from typing import Any
from uuid import UUID

from .core.errors import ContractError

OPTION = "legacy_export_aliases"
MAX_ALIASES = 32


def digest(value: object) -> str:
    return sha256(
        dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class ExportAlias:
    source_id: str
    input_id: str
    peer: UUID
    source_revision: str
    disabled: bool = False

    @classmethod
    def parse(cls, row: object) -> ExportAlias:
        if not isinstance(row, dict) or set(row) != {
            "source_id",
            "input_id",
            "peer_id",
            "source_revision",
            "disabled",
        }:
            raise ContractError("Review one explicit legacy source export alias")
        if (
            not isinstance(row["source_id"], str)
            or not fullmatch(r"ha\.input_[a-f0-9]{64}", row["source_id"])
            or not isinstance(row["input_id"], str)
            or not fullmatch(r"ede_input\.[a-z0-9_]{1,180}", row["input_id"])
            or row["input_id"].startswith("ede_input.peer_")
            or not isinstance(row["source_revision"], str)
            or not fullmatch(r"[a-f0-9]{64}", row["source_revision"])
            or type(row["disabled"]) is not bool
        ):
            raise ContractError("Invalid legacy export identity or revision")
        try:
            peer = UUID(str(row["peer_id"]))
        except (TypeError, ValueError) as exc:
            raise ContractError("Invalid existing peer identity") from exc
        if peer.version != 4 or str(peer) != row["peer_id"]:
            raise ContractError("Invalid existing peer identity")
        return cls(row["source_id"], row["input_id"], peer, row["source_revision"], row["disabled"])

    def wire(self) -> dict[str, object]:
        return {
            "source_id": self.source_id,
            "input_id": self.input_id,
            "peer_id": str(self.peer),
            "source_revision": self.source_revision,
            "disabled": self.disabled,
        }


def parse_aliases(raw: object) -> tuple[ExportAlias, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_ALIASES:
        raise ContractError("Bounded reviewed alias list required")
    rows = tuple(ExportAlias.parse(r) for r in raw)
    if len({r.source_id for r in rows}) != len(rows) or len({r.input_id for r in rows}) != len(
        rows
    ):
        raise ContractError("Duplicate alias or local source identity")
    return rows


def effective_aliases(
    rows: Sequence[Mapping[str, Any]], aliases: Sequence[ExportAlias]
) -> dict[str, ExportAlias]:
    by_id = {row["identifier"]: row for row in rows}
    result = {}
    for alias in aliases:
        row = by_id.get(alias.source_id)
        if alias.disabled or row is None or alias.input_id in by_id:
            continue
        if (
            not row.get("registry_id")
            or row.get("integration_domain") in {"ede", "ede_peer", "calculated"}
            or row.get("entity_id", "").startswith("ede_peer.")
            or not row.get("data_type")
            or digest(dict(row)) != alias.source_revision
        ):
            continue
        if (
            sum(
                1
                for other in rows
                if other.get("registry_id") == row["registry_id"]
                and other.get("entity_attribute") == row.get("entity_attribute")
            )
            != 1
        ):
            continue
        result[alias.source_id] = alias
    return result


def peer_allowed(input_id: str, peer: UUID, aliases: Sequence[ExportAlias]) -> bool:
    """Even an accidental stale raw grant cannot export another peer's alias."""
    for alias in aliases:
        if alias.input_id == input_id:
            return not alias.disabled and alias.peer == peer
    return True
