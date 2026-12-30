"""Loopback-only real HA Core/TLS/admin WS; synthetic MQTT callback boundary."""

import argparse
import asyncio
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Interface
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import aiohttp
from accept_ha import bootstrap, loopback_only
from accept_upgrade import extract_distribution, free_port, onboarding
from homeassistant import components
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.helpers import entity_registry as er


async def main(archive: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ede-passive-display-") as tmp:
        config = Path(tmp)
        onboarding(config)
        extract_distribution(archive, config)
        sys.path.insert(0, str(config))
        port = free_port()
        hass = await bootstrap(config, port)
        try:
            from custom_components.ede import connections, peer_lan
            from custom_components.ede.peer_store import PeerStore
            from custom_components.ede.runtime import runtime_for

            def open_isolated(directory):
                if not directory.exists():
                    directory.mkdir(parents=True)
                    identity = uuid4()
                    (directory / "identity").write_text(str(identity))
                    return PeerStore.create(
                        directory / "peers.sqlite3", identity=identity, isolated=True
                    )
                return PeerStore(
                    directory / "peers.sqlite3",
                    identity=UUID((directory / "identity").read_text()),
                    isolated=True,
                )

            async def adapters(hass):
                return [{"enabled": True, "ipv4": [{"address": "127.0.0.1", "network_prefix": 8}]}]

            def interface(address, adapters):
                assert address == "127.0.0.1"
                return IPv4Interface("127.0.0.1/8")

            def address(net, addr):
                assert net.ip.is_loopback and addr == "127.0.0.1"
                return addr

            async def add(name):
                flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
                created = await hass.config_entries.flow.async_configure(
                    flow["flow_id"], {"name": name}
                )
                return created["result"]

            sender, receiver = await add("Synthetic sender"), await add("Synthetic receiver")
            registry = er.async_get(hass)
            entity = registry.async_get_or_create(
                "switch", "mqtt", "synthetic-zone", suggested_object_id="synthetic_zone"
            )
            source = "ede_input.synthetic_zone"
            doc = {
                "schema_version": 1,
                "revision": "synthetic",
                "registered_inputs": [
                    {
                        "identifier": source,
                        "entity_id": entity.entity_id,
                        "registry_id": entity.id,
                        "integration_domain": "mqtt",
                        "data_type": "text",
                        "display_name": "Synthetic zone",
                    }
                ],
            }
            hass.config_entries.async_update_entry(sender, options={"document": doc})
            assert await hass.config_entries.async_reload(sender.entry_id)
            hass.states.async_set(entity.entity_id, "unavailable")
            callbacks = {}

            async def sub(hass, topic, cb):
                callbacks[topic] = cb
                return lambda: callbacks.pop(topic, None)

            def connect(hass, cb):
                callbacks["connection"] = cb
                return lambda: callbacks.pop("connection", None)

            fake = SimpleNamespace(
                async_subscribe=sub,
                async_subscribe_connection_status=connect,
                is_connected=lambda hass: True,
            )
            with (
                patch.object(connections, "open_store", open_isolated),
                patch.object(connections, "async_get_adapters", adapters),
                patch.object(connections, "local_network", interface),
                patch.object(connections, "check_peer_address", address),
                patch.object(peer_lan, "check_peer_address", address),
                patch.object(components, "mqtt", fake, create=True),
            ):
                owner = await hass.auth.async_create_user(
                    "Synthetic owner", group_ids=[GROUP_ID_ADMIN]
                )
                endpoint = f"http://127.0.0.1:{port}"
                token = hass.auth.async_create_access_token(
                    await hass.auth.async_create_refresh_token(owner, client_id=endpoint + "/")
                )
                async with aiohttp.ClientSession() as session:
                    with patch.object(connections, "async_get_clientsession", lambda _: session):
                        async with session.ws_connect(endpoint + "/api/websocket") as ws:
                            await ws.receive_json()
                            await ws.send_json({"type": "auth", "access_token": token})
                            assert (await ws.receive_json())["type"] == "auth_ok"
                            counter = 0

                            async def conn(entry, action="status", **data):
                                nonlocal counter
                                counter += 1
                                await ws.send_json(
                                    {
                                        "id": counter,
                                        "type": "ede/panel",
                                        "entry_id": entry.entry_id,
                                        "operation": "connections",
                                        "connection_action": action,
                                        "connection_data": data,
                                    }
                                )
                                async with asyncio.timeout(20):
                                    response = await ws.receive_json()
                                assert response["success"], response.get("error")
                                return response["result"]

                            a, b = await conn(sender, "prepare"), await conn(receiver, "prepare")
                            await conn(sender, "enable", address="127.0.0.1", port=free_port())
                            await conn(receiver, "enable", address="127.0.0.1", port=0)
                            bundle = await conn(
                                sender,
                                "pair_export",
                                peer_id=b["identity"],
                                name="Receiver",
                                peer_address="127.0.0.1",
                                share_ids=[source],
                            )
                            await conn(
                                receiver,
                                "pair_import",
                                peer_id=a["identity"],
                                name="Sender",
                                origin=bundle["origin"],
                                certificate=bundle["certificate"],
                                fingerprint=bundle["fingerprint"],
                                credential=bundle["credential"],
                            )

                            async def poll():
                                c = runtime_for(receiver).connections
                                runtime_for(sender).connections.listener.last_seen.clear()
                                async with c.lock:
                                    await c._refresh()
                                return await conn(receiver)

                            result = await poll()
                            offer = result["peers"][0]["incoming"][0]
                            await conn(
                                receiver,
                                "accept",
                                peer_id=a["identity"],
                                input_id=source,
                                revision=offer["revision"],
                            )
                            # Preserve documents and exact pairing; configure passive observation.
                            hass.config_entries.async_update_entry(
                                sender,
                                options={
                                    **sender.options,
                                    "passive_display": {
                                        "export_peers": [b["identity"]],
                                        "bindings": [
                                            {
                                                "input_id": source,
                                                "registry_id": entity.id,
                                                "spec_revision": offer["revision"],
                                                "topic": "synthetic/zone3",
                                                "kind": "zone",
                                            }
                                        ],
                                    },
                                },
                            )
                            hass.config_entries.async_update_entry(
                                receiver,
                                options={
                                    **receiver.options,
                                    "passive_display": {"import_inputs": {a["identity"]: [source]}},
                                },
                            )
                            assert await hass.config_entries.async_reload(sender.entry_id)
                            assert await hass.config_entries.async_reload(receiver.entry_id)

                            def emit(payload="ON", retain=False, at=None):
                                callbacks["synthetic/zone3"](
                                    SimpleNamespace(
                                        topic="synthetic/zone3",
                                        payload=payload,
                                        retain=retain,
                                        timestamp=monotonic() if at is None else at,
                                    )
                                )

                            emit(retain=True)
                            assert not (await poll())["display_only"].get(a["identity"])
                            emit()
                            status = await poll()
                            row = status["display_only"][a["identity"]][0]
                            assert (
                                row["value"] == "ON"
                                and row["decision_eligible"] is False
                                and row["can_animate"] is False
                            )
                            assert not status["peers"][0]["incoming"][0]["usable"]
                            initial = row["mqtt_received_at"]
                            await asyncio.sleep(0.02)
                            emit()
                            assert (await poll())["display_only"][a["identity"]][0][
                                "mqtt_received_at"
                            ] > initial
                            callbacks["connection"](False)
                            assert (await poll())["display_only"][a["identity"]][0][
                                "status"
                            ] == "last_known"
                            callbacks["connection"](True)
                            emit(retain=True)
                            assert (await poll())["display_only"][a["identity"]][0][
                                "status"
                            ] == "last_known"
                            emit("OFF")
                            assert (await poll())["display_only"][a["identity"]][0][
                                "value"
                            ] == "OFF"
                            # Aged receipt remains display-only; never animate from it.
                            c = runtime_for(sender).connections.passive_display
                            from dataclasses import replace

                            c.receipts[source] = replace(
                                c.receipts[source],
                                mqtt_received_at=datetime.now(UTC) - timedelta(seconds=121),
                            )
                            row = (await poll())["display_only"][a["identity"]][0]
                            assert (
                                row["status"] == "last_known"
                                and row["last_known"] == "OFF"
                                and row["value"] is None
                            )
                            await conn(receiver, "revoke", peer_id=a["identity"])
                            assert not (await conn(receiver))["display_only"]
                            await conn(sender, "disable")
                            assert not callbacks
                            print(
                                "PASS actual isolated HA Core, native admin WS, TLS; "
                                "existing approval, "
                                "simulated MQTT callback retained/receipt/reconnect/stale/revoke; "
                                "no decision eligibility",
                                flush=True,
                            )
        finally:
            await hass.async_stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    sys.addaudithook(loopback_only)
    asyncio.run(main(args.archive.resolve()))
