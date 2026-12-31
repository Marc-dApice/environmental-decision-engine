"""Packaged HA acceptance of native EDE peer sharing; isolated loopback only."""

import argparse
import asyncio
import json
import sys
import tempfile
from datetime import UTC, datetime
from ipaddress import IPv4Interface
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import aiohttp
from accept_ha import bootstrap, loopback_only, promote_http, wait_for
from accept_upgrade import extract_distribution, free_port, onboarding
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER


async def browser_alias(
    endpoint: str, token: str, user_id: str, entry_id: str, draft: dict[str, str]
) -> None:
    """Actual packaged native admin panel, mobile preview + desktop commit."""
    from playwright.async_api import async_playwright

    await promote_http(endpoint, token)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            for width in (390, 1200):
                ctx = await browser.new_context(viewport={"width": width, "height": 844})
                try:
                    await ctx.route(
                        "**/*",
                        lambda route: route.continue_()
                        if route.request.url.startswith(endpoint + "/")
                        else route.abort(),
                    )
                    await ctx.add_init_script(f"""
                      localStorage.setItem("hassTokens",JSON.stringify({{
                        hassUrl:{json.dumps(endpoint)},access_token:{json.dumps(token)},
                        refresh_token:"unused",clientId:{json.dumps(endpoint + "/")},
                        expires:Date.now()+3600000,token_type:"Bearer",expires_in:3600
                      }}));
                      localStorage.setItem("selectedUser",{json.dumps(user_id)});
                    """)
                    page = await ctx.new_page()
                    await page.goto(f"{endpoint}/ede-{entry_id.lower()}")
                    await page.get_by_role(
                        "heading", name="Environmental Decision Engine"
                    ).wait_for(timeout=15000)
                    await page.get_by_role("button", name="EDE Connections", exact=True).click()
                    await page.get_by_role(
                        "heading", name="Legacy registered input export aliases"
                    ).wait_for(timeout=15000)
                    await (
                        page.locator("label")
                        .filter(has=page.get_by_text("Local source", exact=True))
                        .locator("select")
                        .select_option(draft["source_id"])
                    )
                    await (
                        page.locator("label")
                        .filter(has=page.get_by_text("Export name", exact=True))
                        .locator("input")
                        .fill(draft["input_id"])
                    )
                    await (
                        page.locator("label")
                        .filter(has=page.get_by_text("Existing recipient", exact=True))
                        .locator("select")
                        .select_option(draft["peer_id"])
                    )
                    await page.get_by_role(
                        "button", name="Preview legacy export alias", exact=True
                    ).click()
                    await page.get_by_role(
                        "button", name="Save reviewed alias", exact=True
                    ).wait_for(timeout=15000)
                    assert await page.get_by_text(
                        "This creates an outward identity only.", exact=False
                    ).is_visible()
                    if width == 390:
                        # A changed draft must not commit a prior review.
                        await (
                            page.locator("label")
                            .filter(has=page.get_by_text("Export name", exact=True))
                            .locator("input")
                            .fill("ede_input.changed")
                        )
                        await page.get_by_role(
                            "button", name="Save reviewed alias", exact=True
                        ).click()
                        await page.get_by_text(
                            "Draft changed; preview again.", exact=True
                        ).wait_for(timeout=5000)
                    else:
                        await page.get_by_role(
                            "button", name="Save reviewed alias", exact=True
                        ).click()
                        await page.get_by_text(
                            f"{draft['input_id']} to {draft['peer_id']}: "
                            "available for explicit sharing",
                            exact=True,
                        ).wait_for(timeout=15000)
                    print(f"VERIFIED native alias admin UI {width}px", flush=True)
                finally:
                    await ctx.close()
        finally:
            await browser.close()


async def main(archive: Path, *, browser: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="ede-native-peers-") as temp:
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
            from custom_components.ede import connections, peer_lan
            from custom_components.ede.peer_store import PeerStore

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

            with (
                patch.object(connections, "open_store", open_isolated),
                patch.object(connections, "async_get_adapters", adapters),
                patch.object(connections, "local_network", interface),
                patch.object(connections, "check_peer_address", peer_address),
                patch.object(peer_lan, "check_peer_address", peer_address),
            ):
                source_id = "ede_input.synthetic_temperature"
                source = "sensor.synthetic_temperature"
                from homeassistant.helpers import entity_registry as er

                legacy_id = "ha.input_" + "a" * 64
                legacy_out = "ede_input.synthetic_legacy_temperature"
                legacy = er.async_get(hass).async_get_or_create(
                    "sensor",
                    "sensor",
                    "synthetic-legacy-fixture",
                    suggested_object_id="synthetic_legacy_temperature",
                )
                doc = {
                    "schema_version": 1,
                    "revision": "synthetic-source",
                    "registered_inputs": [
                        {
                            "identifier": source_id,
                            "entity_id": source,
                            "integration_domain": "sensor",
                            "source_unit": "C",
                            "data_type": "number",
                            "display_name": "Synthetic temperature",
                        },
                        {
                            "identifier": legacy_id,
                            "entity_id": legacy.entity_id,
                            "registry_id": legacy.id,
                            "integration_domain": "sensor",
                            "source_unit": "C",
                            "data_type": "number",
                            "display_name": "Synthetic legacy temperature",
                        },
                    ],
                }
                hass.config_entries.async_update_entry(sender, options={"document": doc})
                assert await hass.config_entries.async_reload(sender.entry_id)
                hass.states.async_set(source, "0", {"unit_of_measurement": "C"})
                hass.states.async_set(legacy.entity_id, "22", {"unit_of_measurement": "C"})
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
                            assert response["success"], response.get("error", {}).get("code")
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
                        for _ in range(30):
                            status = await conn(receiver)
                            offers = status["peers"][0]["incoming"]
                            if offers:
                                break
                            await asyncio.sleep(1)
                        assert len(offers) == 1 and not offers[0]["approved"]
                        assert bundle["credential"] not in str(status)
                        row = offers[0]
                        from custom_components.ede import EDE_VERSION

                        generic_display = EDE_VERSION in {
                            "0.1.0-alpha.22",
                            "0.1.0-alpha.23",
                            "0.1.0-alpha.24",
                            "0.1.0-alpha.25",
                        }
                        if generic_display:
                            scope = {
                                "version": 1,
                                "exports": [],
                                "imports": {a["identity"]: [source_id]},
                            }
                            try:
                                await conn(receiver, "display_scope_preview", scope=scope)
                            except AssertionError:
                                pass
                            else:
                                raise AssertionError(
                                    "Unapproved raw input accepted for display scope"
                                )
                        result = await conn(
                            receiver,
                            "accept",
                            peer_id=a["identity"],
                            input_id=source_id,
                            revision=row["revision"],
                        )
                        registered_id = result["registered_input_id"]
                        doc = (await call(receiver, "export"))["document"]
                        registration = next(
                            x for x in doc["registered_inputs"] if x["identifier"] == registered_id
                        )
                        doc["logical_inputs"] = [
                            {
                                "identifier": "custom.remote_temperature",
                                "domain": "custom",
                                "display_name": "Remote temperature",
                                "data_type": "number",
                                "unit": "C",
                                "measurement_semantics": "temperature",
                                "measurement_scope": "synthetic",
                                "publication": {
                                    "suggested_entity_id": "sensor.ede_sm_remote_temperature"
                                },
                            }
                        ]
                        doc["source_mappings"] = [
                            {
                                "identifier": "source.remote_temperature",
                                "logical_input_id": "custom.remote_temperature",
                                "physical_source_id": "peer.remote_temperature",
                                "registered_input_id": registered_id,
                                "data_type": "number",
                                "source_unit": "C",
                                "measurement_boundary": "synthetic",
                                "freshness_seconds": 120,
                                "recovery_observations": 1,
                                "semantically_verified": True,
                            }
                        ]
                        preview = await call(receiver, "preview", document=doc)
                        await call(
                            receiver, "activate", document=doc, confirmation=preview["confirmation"]
                        )
                        # Fresh native source update after both reloads. A fake HA state with
                        # the virtual peer ID must never replace the authenticated value.
                        hass.states.async_set(
                            registration["entity_id"], "999", {"unit_of_measurement": "C"}
                        )
                        hass.states.async_set(source, "7", {"unit_of_measurement": "C"})
                        async with asyncio.timeout(35):
                            while not hass.states.is_state(
                                "sensor.ede_sm_remote_temperature", "7.0"
                            ) and not hass.states.is_state("sensor.ede_sm_remote_temperature", "7"):
                                await asyncio.sleep(1)
                        observed = await call(
                            receiver,
                            "preview_source",
                            document=(await call(receiver, "export"))["document"],
                            identifier="source.remote_temperature",
                        )
                        assert observed["value"] == 7
                        if generic_display:
                            from custom_components.ede.core.contracts import DataType
                            from custom_components.ede.core.peer_display import DisplayReading

                            before = (await conn(receiver))["peers"]
                            before_doc = (await call(receiver, "export"))["document"]
                            for invalid in (
                                {
                                    "version": 1,
                                    "exports": [],
                                    "imports": {str(uuid4()): [source_id]},
                                },
                                {
                                    "version": 1,
                                    "exports": [],
                                    "imports": {a["identity"]: ["ede_input.unknown"]},
                                },
                            ):
                                try:
                                    await conn(receiver, "display_scope_preview", scope=invalid)
                                except AssertionError:
                                    pass
                                else:
                                    raise AssertionError(
                                        "Unapproved receiver display scope accepted"
                                    )
                            reviewed = await conn(receiver, "display_scope_preview", scope=scope)
                            assert (
                                reviewed["imports"] == 1 and reviewed["decision_eligible"] is False
                            )
                            try:
                                await conn(
                                    receiver,
                                    "display_scope_commit",
                                    scope=scope,
                                    confirmation="wrong",
                                )
                            except AssertionError:
                                pass
                            else:
                                raise AssertionError("Wrong preview confirmation accepted")
                            await conn(
                                receiver,
                                "display_scope_commit",
                                scope=scope,
                                confirmation=reviewed["confirmation"],
                            )
                            assert receiver.options["display_provider_scope"] == scope
                            listener = sender.runtime_data.connections.listener
                            assert listener is not None
                            # Sender provider has separate native acceptance.
                            # This fixture supplies a distinct display-only value.
                            listener.display_readings = lambda peer: (
                                DisplayReading(
                                    source_id,
                                    row["revision"],
                                    DataType.NUMBER,
                                    99,
                                    datetime.now(UTC),
                                    True,
                                    "synthetic_report",
                                    120,
                                ),
                            )
                            for _ in range(30):
                                status = await conn(receiver)
                                evidence = status["display_only"].get(a["identity"], [])
                                if evidence and evidence[0]["value"] == 99:
                                    break
                                await asyncio.sleep(1)
                            assert len(evidence) == 1 and evidence[0]["decision_eligible"] is False
                            assert (
                                evidence[0]["can_animate"] is False and evidence[0]["value"] == 99
                            )
                            assert hass.states.get("sensor.ede_sm_remote_temperature").state in (
                                "7",
                                "7.0",
                            )
                            empty = {"version": 1, "exports": [], "imports": {}}
                            reviewed = await conn(receiver, "display_scope_preview", scope=empty)
                            await conn(
                                receiver,
                                "display_scope_commit",
                                scope=empty,
                                confirmation=reviewed["confirmation"],
                            )
                            after = await conn(receiver)
                            assert (
                                after["display_provider_scope"] == empty
                                and not after["display_only"]
                            )
                            assert (await call(receiver, "export"))["document"] == before_doc
                            assert [
                                (
                                    x["peer_id"],
                                    x["receiving"],
                                    x["sharing"],
                                    [i["spec"]["input_id"] for i in x["incoming"] if i["approved"]],
                                )
                                for x in after["peers"]
                            ] == [
                                (
                                    x["peer_id"],
                                    x["receiving"],
                                    x["sharing"],
                                    [i["spec"]["input_id"] for i in x["incoming"] if i["approved"]],
                                )
                                for x in before
                            ]
                            print(
                                "VERIFIED receiver denies unapproved peer/input/confirmation; "
                                "display-only never drives raw mapping; undo retains raw grant",
                                flush=True,
                            )
                        old_sender = (await call(sender, "export"))["document"]
                        old_peer = (await conn(sender))["peers"][0]["shared_input_ids"]
                        assert old_peer == [source_id]
                        draft = {
                            "source_id": legacy_id,
                            "input_id": legacy_out,
                            "peer_id": b["identity"],
                        }
                        preview = await conn(sender, "alias_preview", **draft)
                        assert (
                            preview["new_grants"] == 0 and preview["spec"]["input_id"] == legacy_out
                        )
                        try:
                            await conn(sender, "alias_commit", **draft, confirmation="invalid")
                        except AssertionError:
                            pass
                        else:
                            raise AssertionError("Unreviewed alias committed")
                        if browser:
                            await browser_alias(
                                endpoint, await token(owner), owner.id, sender.entry_id, draft
                            )
                        else:
                            await conn(
                                sender,
                                "alias_commit",
                                **draft,
                                confirmation=preview["confirmation"],
                            )
                        current = await conn(sender)
                        assert current["peers"][0]["shared_input_ids"] == old_peer
                        assert (await call(sender, "export"))["document"] == old_sender
                        assert any(x["input_id"] == legacy_out for x in current["local_inputs"])
                        assert all(
                            x["spec"]["input_id"] != legacy_out
                            for x in (await conn(receiver))["peers"][0]["incoming"]
                        )
                        await conn(
                            sender,
                            "share",
                            peer_id=b["identity"],
                            share_ids=[source_id, legacy_out],
                        )
                        hass.states.async_set(legacy.entity_id, "23", {"unit_of_measurement": "C"})
                        for _ in range(35):
                            after = await conn(receiver)
                            candidates = [
                                x
                                for x in after["peers"][0]["incoming"]
                                if x["spec"]["input_id"] == legacy_out
                            ]
                            if candidates:
                                break
                            await asyncio.sleep(1)
                        assert len(candidates) == 1 and not candidates[0]["approved"]
                        await conn(
                            receiver,
                            "accept",
                            peer_id=a["identity"],
                            input_id=legacy_out,
                            revision=candidates[0]["revision"],
                        )
                        assert (await call(sender, "export"))["document"] == old_sender
                        removal = await conn(sender, "alias_disable_preview", input_id=legacy_out)
                        await conn(
                            sender,
                            "alias_disable_commit",
                            input_id=legacy_out,
                            confirmation=removal["confirmation"],
                        )
                        for _ in range(35):
                            after = await conn(receiver)
                            rows = [
                                x
                                for x in after["peers"][0]["incoming"]
                                if x["spec"]["input_id"] == legacy_out
                            ]
                            if not rows or not rows[0]["usable"]:
                                break
                            await asyncio.sleep(1)
                        assert not rows or not rows[0]["usable"]
                        assert (await call(sender, "export"))["document"] == old_sender
                        print(
                            "VERIFIED native legacy alias preview/commit, explicit raw grant "
                            "and independent receipt, disabled withheld; source document unchanged",
                            flush=True,
                        )
                        await conn(receiver, "revoke", peer_id=a["identity"])
                        await wait_for(
                            lambda: hass.states.is_state(
                                "sensor.ede_sm_remote_temperature", "unavailable"
                            ),
                            "revoked peer withheld",
                        )
                        assert not (await conn(receiver))["peers"][0]["receiving"]
                        await conn(sender, "disable")
                        assert not (await conn(sender))["active"]
                        print(
                            "VERIFIED native HA gate, TLS pairing, registered and mapped input, "
                            "spoof protection, reload, revoke and cleanup",
                            flush=True,
                        )
        finally:
            await hass.async_stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    sys.addaudithook(loopback_only)
    asyncio.run(main(args.package.resolve(), browser=args.browser))
