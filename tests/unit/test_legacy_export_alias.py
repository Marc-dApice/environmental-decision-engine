"""Offline exact synthetic legacy registration, native approval and peer isolation."""

import asyncio
from copy import deepcopy
from datetime import UTC, datetime
from ipaddress import IPv4Interface
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

import pytest

from custom_components.ede.connections import Connections
from custom_components.ede.core.connections import InputSpec
from custom_components.ede.core.errors import ContractError
from custom_components.ede.legacy_export_alias import (
    OPTION,
    ExportAlias,
    digest,
    effective_aliases,
    parse_aliases,
    peer_allowed,
)
from custom_components.ede.peer_projection import project_local

A = UUID("10000000-0000-4000-8000-000000000001")
B = UUID("10000000-0000-4000-8000-000000000002")
C = UUID("10000000-0000-4000-8000-000000000003")
LEGACY = "ha.input_" + "a" * 64
OUT = "ede_input.legacy_temperature"
BASE = {
    "identifier": LEGACY,
    "entity_id": "sensor.synthetic_temp",
    "registry_id": "reg-old",
    "integration_domain": "mqtt",
    "data_type": "number",
    "source_unit": "°C",
}
NATIVE = {
    "identifier": "ede_input.already_shared",
    "entity_id": "sensor.synthetic_other",
    "registry_id": "reg-other",
    "integration_domain": "mqtt",
    "data_type": "number",
    "source_unit": "°C",
}


def alias(**updates: object) -> ExportAlias:
    return ExportAlias.parse(
        {
            "source_id": LEGACY,
            "input_id": OUT,
            "peer_id": str(B),
            "source_revision": digest(BASE),
            "disabled": False,
            **updates,
        }
    )


def bindings() -> tuple[Mock, Mock, Mock, dict[str, object]]:
    doc: dict[str, object] = {
        "registered_inputs": [deepcopy(BASE), deepcopy(NATIVE)],
        "source_mappings": [],
    }
    document = Mock()
    document.to_dict.return_value = doc
    document.revision = "old-document"
    registry = Mock()
    registry.async_get.side_effect = lambda key: SimpleNamespace(
        entity_id="sensor.synthetic_temp" if key == "reg-old" else "sensor.synthetic_other",
        platform="mqtt",
        disabled=False,
    )
    hass = Mock()
    hass.states.get.return_value = SimpleNamespace(
        state="24.0", attributes={"unit_of_measurement": "°C"}, last_reported=datetime.now(UTC)
    )
    return document, registry, hass, doc


def test_exact_projection_and_unchanged_original() -> None:
    d, r, h, doc = bindings()
    original = deepcopy(doc)
    with patch("custom_components.ede.peer_projection.er.async_get", return_value=r):
        normal = project_local(h, d, A)
        chosen = project_local(h, d, A, (alias(),))
    assert len(normal) == 1 and len(chosen) == 2 and normal[0] == chosen[1]
    projected = chosen[0].reading
    assert projected.value == 24 and projected.spec.input_id == OUT
    assert InputSpec.from_wire(projected.spec.to_wire()) == projected.spec
    assert doc == original
    assert peer_allowed(OUT, B, (alias(),)) and not peer_allowed(OUT, C, (alias(),))
    assert peer_allowed("ede_input.already_shared", C, (alias(),))


@pytest.mark.parametrize("mod", [{"disabled": True}, {"source_revision": "b" * 64}])
def test_projection_withholds_disabled_or_changed_revision(mod: dict[str, object]) -> None:
    d, r, h, _ = bindings()
    with patch("custom_components.ede.peer_projection.er.async_get", return_value=r):
        assert len(project_local(h, d, A, (alias(**mod),))) == 1


def test_collision_duplicate_native_and_local_rebinding_blocked() -> None:
    d, r, h, doc = bindings()
    rows = doc["registered_inputs"]
    assert isinstance(rows, list)
    with patch("custom_components.ede.peer_projection.er.async_get", return_value=r):
        rows.append({**NATIVE, "identifier": OUT})
        # Alias identity is reserved even when another registration later claims it.
        assert [x.reading.spec.input_id for x in project_local(h, d, A, (alias(),))] == [
            "ede_input.already_shared"
        ]
        rows.pop()
        rows.append({**BASE, "identifier": "ha.input_" + "b" * 64})
        assert len(project_local(h, d, A, (alias(),))) == 1
        rows.pop()
        rows[0]["entity_id"] = "sensor.different"
        assert len(project_local(h, d, A, (alias(),))) == 1


@pytest.mark.parametrize(
    "mod",
    [
        {"source_id": "ede_input.already_shared"},
        {"input_id": "ede_input.peer_bad"},
        {"source_revision": "invalid"},
        {"peer_id": "invalid"},
        {"disabled": 1},
    ],
)
def test_bad_alias_declined(mod: dict[str, object]) -> None:
    with pytest.raises(ContractError):
        alias(**mod)


def test_duplicate_alias_and_tombstone() -> None:
    with pytest.raises(ContractError):
        parse_aliases([alias().wire(), alias().wire()])
    assert not effective_aliases([BASE, NATIVE], (alias(disabled=True),))


def test_native_preview_commit_isolation_and_disable() -> None:
    asyncio.run(native())


async def native() -> None:
    d, r, h, doc = bindings()
    original = deepcopy(doc)
    h.config.path.return_value = "."
    entry = Mock()
    entry.entry_id = "fixture"
    entry.options = {}
    runtime = Mock()
    runtime.hass = h
    runtime.entry = entry
    runtime.document = d
    connection = Connections(runtime)
    connection.store = Mock()
    connection.store.identity = A
    connection.store.overview.return_value = [
        {"peer_id": str(B), "sharing": True, "shared_input_ids": ["ede_input.already_shared"]},
        {"peer_id": str(C), "sharing": True, "shared_input_ids": []},
    ]
    connection.network = IPv4Interface("127.0.0.1/32")
    connection.listener = Mock()

    def options_update(_entry: object, *, options: dict[str, object]) -> None:
        entry.options = options

    h.config_entries.async_update_entry.side_effect = options_update
    with (
        patch("custom_components.ede.peer_projection.er.async_get", return_value=r),
        patch.object(connection, "status", new=AsyncMock(return_value={})),
    ):
        data = {"source_id": LEGACY, "input_id": OUT, "peer_id": str(B)}
        preview = await connection.command("alias_preview", data)
        assert isinstance(preview, dict)
        assert (
            preview["new_grants"] == 0
            and preview["spec"]["input_id"] == OUT
            and entry.options == {}
        )
        with pytest.raises(ContractError):
            await connection.command("alias_commit", {**data, "confirmation": "invalid"})
        assert entry.options == {}
        await connection.command("alias_commit", {**data, "confirmation": preview["confirmation"]})
        assert len(entry.options[OPTION]) == 1 and doc == original
        assert [x.reading.spec.input_id for x in connection._raw_for_peer(B)] == [
            OUT,
            "ede_input.already_shared",
        ]
        assert [x.reading.spec.input_id for x in connection._raw_for_peer(C)] == [
            "ede_input.already_shared"
        ]
        assert connection._display_registrations(B)[
            OUT
        ] == BASE and OUT not in connection._display_registrations(C)
        connection.store.update_shares.assert_not_called()
        with pytest.raises(ContractError):
            await connection.command("share", {"peer_id": str(C), "share_ids": [OUT]})
        await connection.command(
            "share", {"peer_id": str(B), "share_ids": ["ede_input.already_shared", OUT]}
        )
        connection.store.update_shares.assert_called_once_with(
            B, frozenset({OUT, "ede_input.already_shared"})
        )
        # Existing generic display provider must still have exact raw spec, registry and peer.
        from custom_components.ede.display_scope import parse_scope

        spec = connection._raw_for_peer(B)[0].reading.spec
        scope = {
            "version": 1,
            "exports": [
                {
                    "peer_id": str(B),
                    "provider_entry_id": "synthetic-provider",
                    "input_id": OUT,
                    "registry_id": "reg-old",
                    "spec_revision": spec.revision,
                    "data_type": "number",
                }
            ],
            "imports": {},
        }
        now = datetime.now(UTC)
        record = {
            "input_id": OUT,
            "registry_id": "reg-old",
            "spec_revision": spec.revision,
            "data_type": "number",
            "value": 31,
            "received_at": now,
            "available": True,
            "provenance": "cloud_reported_status",
        }
        connection.display_scope = parse_scope(scope)
        with (
            patch("custom_components.ede.display_scope.er.async_get", return_value=r),
            patch("custom_components.ede.display_scope.provider_snapshot", return_value=(record,)),
        ):
            display = connection._display_for_peer(B)
            assert len(display) == 1 and display[0].value == 31
            assert (
                display[0].present(now)["decision_eligible"] is False
                and display[0].present(now)["can_animate"] is False
            )
            assert connection._display_for_peer(C) == ()
            assert connection._raw_for_peer(B)[0].reading.value == 24
        with (
            patch("custom_components.ede.display_scope.er.async_get", return_value=r),
            patch(
                "custom_components.ede.display_scope.provider_snapshot",
                return_value=({**record, "spec_revision": "b" * 64},),
            ),
        ):
            assert connection._display_for_peer(B) == ()
        disable = await connection.command("alias_disable_preview", {"input_id": OUT})
        assert isinstance(disable, dict)
        await connection.command(
            "alias_disable_commit", {"input_id": OUT, "confirmation": disable["confirmation"]}
        )
        assert entry.options[OPTION][0]["disabled"] is True
        assert OUT not in [x.reading.spec.input_id for x in connection._raw_for_peer(B)]
        assert OUT not in connection._display_registrations(B)
        with pytest.raises(ContractError):
            await connection.command("alias_preview", data)
        assert doc == original
