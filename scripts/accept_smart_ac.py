"""Exact-package isolated Home Assistant acceptance of Smart AC shadow range and priority."""

import asyncio
import json
import logging
import socket
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import aiohttp
from accept_ha import bootstrap, loopback_only, wait_for
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.const import __version__
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = "sensor.ede_rm_zone_range_room"


async def browser_test(url: str, token: str, uid: str, entry: str) -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 390, "height": 844})
        await context.route(
            "**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort()
        )
        await context.add_init_script(f"""
          localStorage.setItem("hassTokens", JSON.stringify({{
            hassUrl: {json.dumps(url)}, access_token: {json.dumps(token)}, refresh_token: "unused",
            clientId: {json.dumps(url + "/")}, expires: Date.now() + 3600000,
            token_type: "Bearer", expires_in: 3600
          }}));
          localStorage.setItem("selectedUser", {json.dumps(uid)});
        """)
        page = await context.new_page()
        await page.goto(url + "/ede-" + entry.lower(), wait_until="domcontentloaded")
        await page.get_by_role("button", name="Rule Manager", exact=True).click()
        panel = page.locator(".smart-ac-shadow")
        await panel.get_by_text("Zone range:", exact=False).wait_for(timeout=20000)
        assert "shadow" in await panel.inner_text()
        assert await panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        await page.get_by_role("button", name="Decision trace", exact=True).click()
        await page.get_by_role("combobox", name="Output").select_option("smart_ac.range.room")
        await page.locator(".trace-diagram").get_by_text("Zone range:", exact=False).wait_for()
        await page.get_by_text("Resolved input evidence", exact=True).click()
        await (
            page.locator(".trace-diagram").get_by_text("custom.room_offset", exact=True).wait_for()
        )
        await page.set_viewport_size({"width": 1440, "height": 900})
        assert await page.locator(".panel-layout").evaluate(
            "el => el.scrollWidth <= el.clientWidth + 1"
        )
        print("Verified Smart AC mobile/desktop range, priority and input trace", flush=True)
        await browser.close()


async def main(package: Path) -> None:
    print("Core", __version__, flush=True)
    doc = json.loads((ROOT / "examples/smart-ac.synthetic.json").read_text(encoding="utf-8"))
    observations = json.loads(
        (ROOT / "tests/fixtures/smart-ac-observations.json").read_text(encoding="utf-8")
    )
    with tempfile.TemporaryDirectory(prefix="ede-smart-ac-") as directory:
        config = Path(directory)
        sys.path.insert(0, str(config))
        target = config / "custom_components" / "ede"
        target.mkdir(parents=True)
        with zipfile.ZipFile(package) as archive:
            for name in archive.namelist():
                assert (target / name).resolve().is_relative_to(target.resolve())
            archive.extractall(target)
        storage = config / ".storage"
        storage.mkdir()
        (storage / "onboarding").write_text(
            json.dumps(
                {
                    "version": 4,
                    "minor_version": 1,
                    "key": "onboarding",
                    "data": {"done": ["user", "core_config", "analytics", "integration"]},
                }
            )
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        hass = await bootstrap(config, port)
        try:
            owner = await hass.auth.async_create_user(
                "Isolated Smart AC owner", group_ids=[GROUP_ID_ADMIN]
            )
            url = f"http://127.0.0.1:{port}"
            token = hass.auth.async_create_access_token(
                await hass.auth.async_create_refresh_token(owner, client_id=url + "/")
            )
            flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
            created = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {"name": "Smart AC test"}
            )
            assert created["type"] == "create_entry"
            entry = created["result"]
            async with (
                aiohttp.ClientSession() as session,
                session.ws_connect(url + "/api/websocket") as ws,
            ):
                assert (await ws.receive_json())["type"] == "auth_required"
                await ws.send_json({"type": "auth", "access_token": token})
                assert (await ws.receive_json())["type"] == "auth_ok"
                serial = 0

                async def request(kind: str, **payload: Any) -> Any:
                    nonlocal serial
                    serial += 1
                    await ws.send_json({"id": serial, "type": kind, **payload})
                    async with asyncio.timeout(15):
                        response = await ws.receive_json()
                    assert response["success"], response
                    return response["result"]

                async def call(operation: str, **payload: Any) -> Any:
                    return await request(
                        "ede/panel", entry_id=entry.entry_id, operation=operation, **payload
                    )

                # Confirm only this isolated loopback HTTP configuration, not a live host.
                http = await request("http/config")
                if http.get("active_config_type") == "pending":
                    pending = http["pending"]
                    assert pending["server_host"] == ["127.0.0.1"]
                    assert pending["server_port"] == port
                    await request("http/config/promote")
                # Create a native HA slider in the isolated Core only.
                slider = await request(
                    "input_number/create",
                    name="Synthetic zone offset",
                    min=-2,
                    max=2,
                    step=0.5,
                    initial=-2,
                    unit_of_measurement="°C",
                    mode="slider",
                )
                slider_id = "input_number." + slider["id"]
                await wait_for(
                    lambda: hass.states.get(slider_id) is not None, "native zone offset slider"
                )
                for mapping in doc["source_mappings"]:
                    if mapping["logical_input_id"] == "custom.room_offset":
                        mapping["entity_id"] = slider_id
                        mapping["integration_domain"] = "input_number"
                preview = await call("preview", document=doc)
                assert OUT in preview["entities"]
                await call("activate", document=doc, confirmation=preview["confirmation"])
                await wait_for(lambda: entry.state.value == "loaded", "Smart AC configured")
                keys = {
                    x["logical_input_id"].removeprefix("custom."): x for x in doc["source_mappings"]
                }

                def observe(key: str, value: Any) -> None:
                    mapping = keys[key]
                    attrs = (
                        {"unit_of_measurement": mapping["source_unit"]}
                        if mapping["source_unit"]
                        else {}
                    )
                    if isinstance(value, bool):
                        value = "on" if value else "off"
                    hass.states.async_set(mapping["entity_id"], str(value), attrs)

                for key, value in observations.items():
                    if key != "room_offset":
                        observe(key, value)

                async def offset(value: float) -> None:
                    await hass.services.async_call(
                        "input_number",
                        "set_value",
                        {"entity_id": slider_id, "value": value},
                        blocking=True,
                    )

                await offset(-1.5)
                await offset(-2)
                await wait_for(
                    lambda: hass.states.is_state(OUT, "17.5°C to 20.5°C"), "native range, -2 offset"
                )
                await offset(-1)
                await wait_for(
                    lambda: hass.states.is_state(OUT, "18.5°C to 21.5°C"),
                    "native slider changed range",
                )
                observe("outdoor_temperature", 38)
                observe("extreme_mode", "bias")
                await wait_for(
                    lambda: hass.states.is_state(OUT, "19.5°C to 22.5°C"),
                    "extreme bias shifts cooling toward energy efficiency",
                )
                await offset(-2)
                observe("extreme_mode", "narrow")
                await wait_for(
                    lambda: hass.states.is_state(OUT, "18.5°C to 21.5°C")
                    and hass.states.get(OUT).attributes.get("selectable_min_c") == -1,
                    "extreme narrow clamps effective offset",
                )
                assert hass.states.get(OUT).attributes["selectable_min_c"] == -1
                observe("extreme_mode", "none")
                observe("outdoor_temperature", 30)
                await offset(-1)
                await wait_for(
                    lambda: hass.states.is_state(OUT, "18.5°C to 21.5°C")
                    and hass.states.get(OUT).attributes.get("selectable_min_c") == -2,
                    "ordinary range restored",
                )
                observe("period", "night")
                await wait_for(
                    lambda: hass.states.is_state(OUT, "19.5°C to 22.5°C"), "night reset applied"
                )
                await offset(1)
                await wait_for(
                    lambda: hass.states.is_state(OUT, "20.5°C to 23.5°C"), "fresh night selection"
                )
                observe("demand_active", True)
                observe("battery_runtime", 1)
                await wait_for(
                    lambda: hass.states.is_state(OUT, "20°C to 24°C"), "demand widened variance"
                )
                status = await call("status")
                assert status["smart_ac"]["demand"]["stage"] == "widen_variance"
                observe("battery_soc", 12)
                await wait_for(
                    lambda: hass.states.get(OUT).attributes.get("shadow_recommendation")
                    == "decline",
                    "stop guard has final priority",
                )
                status = await call("status")
                assert status["smart_ac"]["demand"]["stage"] == "stop_before_reserve"
                assert status["smart_ac"]["action_sent"] is False
                assert hass.services.async_services().get("ede", {}) == {}
                await browser_test(url, token, owner.id, entry.entry_id)
                print(
                    "Verified native range entity, HA slider, reset, widening and reserve veto",
                    flush=True,
                )
        finally:
            await hass.async_stop()
            sys.path.remove(str(config))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.addaudithook(loopback_only)
    asyncio.run(main(Path(sys.argv[1]).resolve()))
