"""Packaged HA acceptance of reviewed Phase 2 mapped sharing; isolated loopback only."""

import argparse
import asyncio
import json
import sys
import tempfile
from datetime import datetime
from ipaddress import IPv4Interface
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import aiohttp
from accept_ha import bootstrap, loopback_only, promote_http, wait_for
from accept_upgrade import extract_distribution, free_port, onboarding
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from playwright.async_api import async_playwright


async def browser_review(
    endpoint: str, token: str, user_id: str, entry_id: str, executable: Path | None = None
) -> None:
    """Test rendered packaged HA panel on both widths using disposable owner only."""
    await promote_http(endpoint, token)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=executable)
        try:
            for width in (1200, 390):
                context = await browser.new_context(viewport={"width": width, "height": 844})
                try:
                    await context.route(
                        "**/*",
                        lambda route: route.continue_()
                        if route.request.url.startswith(endpoint + "/")
                        else route.abort(),
                    )
                    await context.add_init_script(f"""
                        localStorage.setItem("hassTokens", JSON.stringify({{
                          hassUrl:{json.dumps(endpoint)}, access_token:{json.dumps(token)},
                          refresh_token:"unused",clientId:{json.dumps(endpoint + "/")},
                          expires:Date.now()+3600000,token_type:"Bearer",expires_in:3600
                        }}));
                        localStorage.setItem("selectedUser",{json.dumps(user_id)});
                    """)
                    page = await context.new_page()
                    await page.goto(f"{endpoint}/ede-{entry_id.lower()}")
                    await page.get_by_role(
                        "heading", name="Environmental Decision Engine"
                    ).wait_for(timeout=15000)
                    await page.get_by_role("button", name="EDE Connections", exact=True).click()
                    await page.get_by_text("Incoming mapped entities", exact=True).wait_for(
                        timeout=15000
                    )
                    destination = (
                        page.locator("label")
                        .filter(has=page.get_by_text("Destination", exact=True))
                        .locator("select")
                    )
                    await destination.select_option("input", timeout=8000)
                    await page.get_by_role(
                        "button", name="Preview mapped import", exact=True
                    ).click()
                    await page.get_by_text("Register as input only", exact=True).wait_for()
                    assert (
                        await page.get_by_role(
                            "button", name="Confirm exact preview", exact=True
                        ).count()
                        == 1
                    )
                    await destination.select_option("mapped")
                    assert (
                        await page.get_by_role(
                            "button", name="Confirm exact preview", exact=True
                        ).count()
                        == 0
                    )
                    await page.get_by_role(
                        "button", name="Preview mapped import", exact=True
                    ).click()
                    await page.get_by_text(
                        "Preview only. Nothing has been changed.", exact=True
                    ).wait_for()
                    assert await page.get_by_text("Create mapped entity", exact=False).count() == 1
                    assert await page.locator("ede-monitoring-panel").evaluate(
                        "node => node.scrollWidth <= node.clientWidth + 1"
                    )
                    print(f"Verified real HA mapped destination previews at {width}px", flush=True)
                finally:
                    await context.close()
        finally:
            await browser.close()


async def main(archive: Path, *, browser: bool = False, executable: Path | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="ede-native-mapped-") as temp:
        config = Path(temp)
        onboarding(config)
        extract_distribution(archive, config)
        sys.path.insert(0, str(config))
        port = free_port()
        hass = await bootstrap(config, port)
        try:
            # Two actual config entries in the isolated HA process; only the physical
            # LAN boundary is stubbed. All WebSocket, TLS, SQLite and runtime paths are real.
            async def add(name: str) -> Any:
                flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
                created = await hass.config_entries.flow.async_configure(
                    flow["flow_id"], {"name": name}
                )
                assert created["type"] == "create_entry"
                return created["result"]

            sender, receiver = await add("Synthetic sender"), await add("Synthetic receiver")
            from custom_components.ede import connections, panel, peer_lan
            from custom_components.ede.peer_mapped_native import NativeMappedCoordinator
            from custom_components.ede.peer_mapped_store import MappedPeerStore
            from custom_components.ede.peer_store import PeerStore
            from custom_components.ede.runtime import runtime_for

            def open_isolated(directory: Path) -> PeerStore:
                if not directory.exists():
                    directory.mkdir(parents=True)
                    identity = uuid4()
                    (directory / "identity").write_text(str(identity))
                    return PeerStore.create(
                        directory / "peers.sqlite3", identity=identity, isolated=True
                    )
                from uuid import UUID

                return PeerStore(
                    directory / "peers.sqlite3",
                    identity=UUID((directory / "identity").read_text()),
                    isolated=True,
                )

            async def adapters(_hass: Any) -> list[dict[str, Any]]:
                return [{"enabled": True, "ipv4": [{"address": "127.0.0.1", "network_prefix": 8}]}]

            def interface(address: str, _adapters: Any) -> IPv4Interface:
                assert address == "127.0.0.1"
                return IPv4Interface("127.0.0.1/8")

            def peer_address(net: IPv4Interface, address: str) -> str:
                assert net.ip.is_loopback and address == "127.0.0.1"
                return address

            # This patch is the explicit isolated provisioning boundary. Normal HA
            # never calls install_isolated_mapped and cannot migrate a live peer store.
            prepare_base = connections.Connections.prepare
            provisioned: set[Path] = set()

            async def prepare_mapped(self: Any) -> None:
                await prepare_base(self)
                if self.mapped is not None:
                    return
                assert self.store is not None and self.store.isolated
                if self.store.path in provisioned:
                    mapped = MappedPeerStore(self.store)
                else:
                    mapped = MappedPeerStore.provision(self.store)
                    provisioned.add(self.store.path)
                entry = self.runtime.entry

                async def activate(candidate: Any) -> None:
                    await panel._activate(hass, entry, candidate, restoring=False)

                self.install_isolated_mapped(
                    NativeMappedCoordinator(
                        mapped,
                        current=lambda: runtime_for(entry).document,
                        activate=activate,
                        candidates=lambda now: runtime_for(entry).reviewable_mapped_candidates(
                            identity=mapped.base.identity, now=now
                        ),
                    )
                )

            with (
                patch.object(connections.Connections, "prepare", prepare_mapped),
                patch.object(connections, "open_store", open_isolated),
                patch.object(connections, "async_get_adapters", adapters),
                patch.object(connections, "local_network", interface),
                patch.object(connections, "check_peer_address", peer_address),
                patch.object(peer_lan, "check_peer_address", peer_address),
            ):
                source_id = "ede_input.synthetic_temperature"
                logical_id = "custom.synthetic_temperature"
                device = dr.async_get(hass).async_get_or_create(
                    config_entry_id=sender.entry_id,
                    identifiers={("synthetic_test", "synthetic-device")},
                )
                registered = er.async_get(hass).async_get_or_create(
                    "sensor",
                    "synthetic_test",
                    "synthetic-source",
                    config_entry=sender,
                    device_id=device.id,
                    suggested_object_id="synthetic_temperature",
                )
                source = registered.entity_id
                doc = {
                    "schema_version": 1,
                    "revision": "synthetic-source",
                    "registered_inputs": [
                        {
                            "identifier": source_id,
                            "entity_id": source,
                            "registry_id": registered.id,
                            "integration_domain": "synthetic_test",
                            "source_unit": "C",
                            "data_type": "number",
                            "display_name": "Synthetic temperature",
                        }
                    ],
                    "logical_inputs": [
                        {
                            "identifier": logical_id,
                            "domain": "custom",
                            "display_name": "Synthetic mapped temperature",
                            "data_type": "number",
                            "unit": "C",
                            "measurement_semantics": "synthetic temperature",
                            "measurement_scope": "synthetic room",
                            "freshness_seconds": 120,
                            "expected_update_behavior": "polling",
                        }
                    ],
                    "source_mappings": [
                        {
                            "identifier": "source.synthetic_temperature",
                            "logical_input_id": logical_id,
                            "physical_source_id": "synthetic.temperature",
                            "registered_input_id": source_id,
                            "data_type": "number",
                            "source_unit": "C",
                            "freshness_seconds": 120,
                            "expected_update_interval_seconds": 5,
                            "recovery_observations": 1,
                            "measurement_boundary": "synthetic room",
                            "semantically_verified": True,
                        }
                    ],
                }
                hass.config_entries.async_update_entry(sender, options={"document": doc})
                assert await hass.config_entries.async_reload(sender.entry_id)
                hass.states.async_set(source, "0", {"unit_of_measurement": "C"})
                owner = await hass.auth.async_create_user(
                    "Synthetic owner", group_ids=[GROUP_ID_ADMIN]
                )
                viewer = await hass.auth.async_create_user(
                    "Synthetic viewer", group_ids=[GROUP_ID_USER]
                )
                endpoint = f"http://127.0.0.1:{port}"

                async def token(user: Any) -> str:
                    return hass.auth.async_create_access_token(
                        await hass.auth.async_create_refresh_token(user, client_id=endpoint + "/")
                    )

                async with aiohttp.ClientSession() as session:
                    # The isolated Core fixture cannot start HA zeroconf (wildcard UDP bind).
                    # Inject the same bounded aiohttp session that the HA helper supplies.
                    connections.async_get_clientsession = lambda _hass: session
                    async with session.ws_connect(endpoint + "/api/websocket") as ws:
                        assert (await ws.receive_json())["type"] == "auth_required"
                        await ws.send_json({"type": "auth", "access_token": await token(viewer)})
                        assert (await ws.receive_json())["type"] == "auth_ok"
                        await ws.send_json(
                            {
                                "id": 1,
                                "type": "ede/panel",
                                "entry_id": receiver.entry_id,
                                "operation": "connections",
                            }
                        )
                        assert not (await ws.receive_json())["success"]
                    async with session.ws_connect(endpoint + "/api/websocket") as ws:
                        assert (await ws.receive_json())["type"] == "auth_required"
                        await ws.send_json({"type": "auth", "access_token": await token(owner)})
                        assert (await ws.receive_json())["type"] == "auth_ok"
                        request_id = 0

                        async def call(entry: Any, operation: str, **fields: Any) -> Any:
                            nonlocal request_id
                            request_id += 1
                            await ws.send_json(
                                {
                                    "id": request_id,
                                    "type": "ede/panel",
                                    "entry_id": entry.entry_id,
                                    "operation": operation,
                                    **fields,
                                }
                            )
                            async with asyncio.timeout(25):
                                response = await ws.receive_json()
                            assert response["success"], response.get("error", {})
                            return response["result"]

                        async def conn(entry: Any, action: str = "status", **data: Any) -> Any:
                            return await call(
                                entry, "connections", connection_action=action, connection_data=data
                            )

                        assert (await conn(sender))["identity"] is None
                        a, b = await conn(sender, "prepare"), await conn(receiver, "prepare")
                        await conn(sender, "enable", address="127.0.0.1", port=free_port())
                        await conn(receiver, "enable", address="127.0.0.1", port=0)
                        bundle = await conn(
                            sender,
                            "pair_export",
                            peer_id=b["identity"],
                            name="Receiver",
                            peer_address="127.0.0.1",
                            share_ids=[source_id],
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
                        await conn(receiver, "mapped_enable_receive", peer_id=a["identity"])
                        # Exact registry-bound native event after listener activation.
                        hass.states.async_set(source, "7", {"unit_of_measurement": "C"})
                        async with asyncio.timeout(15):
                            while not (await conn(sender))["local_mapped"]:
                                await asyncio.sleep(0.1)
                        share = await conn(
                            sender,
                            "mapped_preview_share",
                            peer_id=b["identity"],
                            share_ids=[logical_id],
                        )
                        assert share["specs"][0]["logical_id"] == logical_id
                        assert not (await conn(sender))["mapped_peers"][0]["mapped_export_enabled"]
                        await conn(
                            sender,
                            "mapped_commit_share",
                            peer_id=b["identity"],
                            share_ids=[logical_id],
                            confirmation=share["confirmation"],
                        )
                        async with asyncio.timeout(40):
                            while True:
                                state = await conn(receiver)
                                incoming = state["mapped_peers"][0]["mapped_incoming"]
                                raw = state["peers"][0]["incoming"]
                                if incoming and raw:
                                    break
                                await asyncio.sleep(0.2)
                        assert incoming[0]["approval"] == "unreviewed"
                        assert bundle["credential"] not in str(state)
                        row = incoming[0]
                        fields = {
                            "peer_id": a["identity"],
                            "logical_id": logical_id,
                            "revision": row["revision"],
                            "destination": "mapped",
                            "maximum_age": 120,
                        }
                        preview = await conn(receiver, "mapped_preview_import", **fields)
                        if browser:
                            await browser_review(
                                endpoint,
                                await token(owner),
                                owner.id,
                                receiver.entry_id,
                                executable,
                            )
                        assert not (await conn(receiver))["mapped_peers"][0]["mapped_incoming"][0][
                            "usable"
                        ]
                        result = await conn(
                            receiver,
                            "mapped_commit_import",
                            **fields,
                            confirmation=preview["confirmation"],
                        )
                        assert result["revision"] == receiver.runtime_data.document.revision
                        logical = result["mapped_id"]
                        desc = next(
                            d
                            for d in receiver.runtime_data.descriptors
                            if d.logical_input == logical and d.owner.value == "source_manager"
                        )
                        output = er.async_get(hass).async_get_entity_id(
                            "sensor", "ede", desc.unique_id
                        )
                        assert output is not None
                        virtual = "ede_peer." + result["registered_input_id"].split(".", 1)[1]
                        hass.states.async_set(virtual, "999", {"unit_of_measurement": "C"})
                        # Browser previews may consume much of a source's report lifetime.
                        # Exercise a distinct, genuine synthetic source report after the
                        # admin review; do not refresh cached evidence or weaken expiry.
                        expected = 8 if browser else 7
                        if browser:
                            hass.states.async_set(source, "8", {"unit_of_measurement": "C"})
                        await wait_for(
                            lambda: hass.states.is_state(output, str(expected))
                            or hass.states.is_state(output, f"{expected}.0"),
                            "actual mapped output",
                            45,
                        )
                        assert receiver.runtime_data._monitor is not None
                        # Compare original source timestamp, never the HTTPS receipt timestamp.
                        observation = await receiver.runtime_data._job(
                            lambda: receiver.runtime_data._monitor.result(logical)
                        )
                        assert observation.value == expected
                        expected_stamp = (
                            hass.states.get(source).last_reported
                            if browser
                            else datetime.fromisoformat(row["observed_at"])
                        )
                        assert observation.observed_at == expected_stamp
                        current = (await conn(receiver))["mapped_peers"][0]["mapped_incoming"][0]
                        assert current["approval"] == "approved"
                        await conn(receiver, "mapped_revoke_receive", peer_id=a["identity"])
                        await wait_for(
                            lambda: hass.states.is_state(output, "unavailable"),
                            "mapped-only revoke withholds",
                            15,
                        )
                        status = await conn(receiver)
                        assert status["peers"][0]["receiving"] and status["peers"][0]["incoming"]
                        assert not status["mapped_peers"][0]["mapped_receive_enabled"]
                        await conn(sender, "disable")
                        assert not (await conn(sender))["active"]
                        print(
                            "VERIFIED isolated HA reload, mapped TLS transfer, admin review, "
                            "original observation, spoof protection, mapped-only revoke; v1 intact",
                            flush=True,
                        )
        finally:
            await hass.async_stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--browser-executable", type=Path)
    args = parser.parse_args()
    sys.addaudithook(loopback_only)
    asyncio.run(
        main(args.package.resolve(), browser=args.browser, executable=args.browser_executable)
    )
