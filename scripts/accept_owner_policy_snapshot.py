"""Isolated actual HA Core test of explicit static owner configuration initialization."""

import argparse
import asyncio
import json
import logging
import socket
import sys
import tempfile
import zipfile
from pathlib import Path

import aiohttp
from accept_ha import bootstrap, loopback_only, wait_for
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.const import __version__
from homeassistant.helpers import entity_registry as er

ROOT = Path(__file__).resolve().parents[1]
OUT = "sensor.ede_rm_zone_range_room"


async def main(package: Path, owner_schedule: bool = False):
    print("Core", __version__, flush=True)
    doc = json.loads((ROOT / "examples/smart-ac.synthetic.json").read_text(encoding="utf-8"))
    observations = json.loads(
        (ROOT / "tests/fixtures/smart-ac-observations.json").read_text(encoding="utf-8")
    )
    if owner_schedule:
        settings = doc["domains"][0]["settings"]
        settings["zone_settings"]["eligibility_mode"] = "owner_schedule"
        settings["zones"][0]["eligible_periods"] = ["day", "night"]
    with tempfile.TemporaryDirectory(prefix="ede-owner-policy-") as directory:
        config = Path(directory)
        sys.path.insert(0, str(config))
        target = config / "custom_components" / "ede"
        target.mkdir(parents=True)
        with zipfile.ZipFile(package) as z:
            for name in z.namelist():
                assert (target / name).resolve().is_relative_to(target.resolve())
            z.extractall(target)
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
            owner = await hass.auth.async_create_user("Synthetic owner", group_ids=[GROUP_ID_ADMIN])
            url = f"http://127.0.0.1:{port}"
            token = hass.auth.async_create_access_token(
                await hass.auth.async_create_refresh_token(owner, client_id=url + "/")
            )
            flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
            created = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {"name": "Owner policy test"}
            )
            entry = created["result"]
            async with (
                aiohttp.ClientSession() as session,
                session.ws_connect(url + "/api/websocket") as ws,
            ):
                assert (await ws.receive_json())["type"] == "auth_required"
                await ws.send_json({"type": "auth", "access_token": token})
                assert (await ws.receive_json())["type"] == "auth_ok"
                serial = 0

                async def request(kind, **payload):
                    nonlocal serial
                    serial += 1
                    await ws.send_json({"id": serial, "type": kind, **payload})
                    async with asyncio.timeout(35):
                        response = await ws.receive_json()
                    assert response["id"] == serial
                    return response

                async def checked(kind, **payload):
                    result = await request(kind, **payload)
                    assert result["success"], result
                    return result["result"]

                async def panel(op, **payload):
                    return await checked(
                        "ede/panel", entry_id=entry.entry_id, operation=op, **payload
                    )

                http = await checked("http/config")
                if http.get("active_config_type") == "pending":
                    assert http["pending"]["server_host"] == ["127.0.0.1"]
                    await checked("http/config/promote")
                keys = {
                    x["logical_input_id"].removeprefix("custom."): x for x in doc["source_mappings"]
                }
                for key, value, low, high in (
                    ("core_setpoint", 21, 12, 30),
                    ("core_variance", 1.5, 0.5, 5),
                    ("room_offset", -2, -2, 2),
                ):
                    slider = await checked(
                        "input_number/create",
                        name="Synthetic " + key,
                        min=low,
                        max=high,
                        step=0.5,
                        initial=value,
                        unit_of_measurement="\u00b0C",
                        mode="slider",
                    )
                    eid = "input_number." + slider["id"]
                    await wait_for(
                        lambda eid=eid: hass.states.get(eid) is not None,
                        "existing native policy " + key,
                    )
                    r = er.async_get(hass).async_get(eid)
                    assert r is not None and r.platform == "input_number"
                    m = keys[key]
                    m.update(
                        entity_id=eid,
                        integration_domain="input_number",
                        registry_id=r.id,
                        consumer_tags=["owner_policy_snapshot"],
                        recovery_observations=1,
                    )
                    m.pop("expected_update_interval_seconds", None)

                if owner_schedule:
                    from homeassistant.setup import async_setup_component

                    assert await async_setup_component(hass, "input_boolean", {})
                    toggle = await checked("input_boolean/create", name="Synthetic Room Override")
                    override_id = "input_boolean." + toggle["id"]
                    await wait_for(
                        lambda: hass.states.is_state(override_id, "off"),
                        "native owner-created override off",
                    )
                    r = er.async_get(hass).async_get(override_id)
                    assert r is not None and r.platform == "input_boolean"
                    m = keys["room_override"]
                    m.update(
                        entity_id=override_id,
                        integration_domain="input_boolean",
                        registry_id=r.id,
                        consumer_tags=["owner_policy_snapshot"],
                        recovery_observations=1,
                    )
                    m.pop("expected_update_interval_seconds", None)

                def observe(key, value, restored=False):
                    m = keys[key]
                    attrs = {"unit_of_measurement": m["source_unit"]} if m["source_unit"] else {}
                    if restored:
                        attrs["restored"] = True
                    if isinstance(value, bool):
                        value = "on" if value else "off"
                    hass.states.async_set(m["entity_id"], str(value), attrs)

                # Unchanged physical snapshot and restored placeholder must not seed.
                observe("room_temperature", 23)
                observe("outdoor_temperature", 30, True)
                import copy

                rejected = copy.deepcopy(doc)
                bad = next(
                    m
                    for m in rejected["source_mappings"]
                    if m["logical_input_id"] == "custom.room_temperature"
                )
                bad["consumer_tags"] = ["owner_policy_snapshot"]
                failed = await request(
                    "ede/panel", entry_id=entry.entry_id, operation="preview", document=rejected
                )
                assert failed["success"] is False, failed
                print("Verified physical source cannot opt into static policy sampling", flush=True)
                preview = await panel("preview", document=doc)
                assert OUT in preview["entities"]
                await panel("activate", document=doc, confirmation=preview["confirmation"])
                await wait_for(lambda: entry.state.value == "loaded", "native config active")

                async def check_initial():
                    for _ in range(80):
                        stat = await panel("status")
                        evidence = stat["smart_ac"]["evidence"]
                        if all(
                            evidence["custom." + key]["value"] == value
                            for key, value in (
                                ("core_setpoint", 21),
                                ("core_variance", 1.5),
                                ("room_offset", -2),
                            )
                        ):
                            assert evidence["custom.room_temperature"]["value"] is None
                            assert evidence["custom.outdoor_temperature"]["value"] is None
                            assert stat["smart_ac"]["action_sent"] is False
                            return
                        await asyncio.sleep(0.15)
                    raise AssertionError("owner policy initial samples missing")

                await check_initial()
                print(
                    "Verified static policy; no writes and no physical/restored values",
                    flush=True,
                )
                for key, value in observations.items():
                    if key not in ("core_setpoint", "core_variance", "room_offset") and not (
                        owner_schedule and key in ("room_occupied", "room_override")
                    ):
                        observe(key, value)
                await wait_for(
                    lambda: hass.states.is_state(OUT, "17.5\u00b0C to 20.5\u00b0C"),
                    "native range after genuine fresh synthetic reports",
                )
                assert hass.states.get(OUT).attributes["action_sent"] is False
                assert hass.services.async_services().get("ede", {}) == {}
                if owner_schedule:

                    async def verify_room(period: str, override: bool):
                        for _ in range(80):
                            stat = (await panel("status"))["smart_ac"]
                            (room,) = stat["zones"]
                            assert stat["action_sent"] is False
                            if (
                                room["eligible_by_owner_policy"] is True
                                and room["override_sources"]["custom.room_override"] is override
                                and room.get("rank") == (1 if period == "day" else 2)
                                and room["call"] is (None if override else True)
                            ):
                                assert room["occupancy"] is None
                                assert room["eligibility_source"] == "owner_schedule"
                                return
                            await asyncio.sleep(0.15)
                        raise AssertionError(
                            f"owner eligibility/override mismatch: {stat['zones']}"
                        )

                    await verify_room("day", False)
                    observe("period", "night")
                    await verify_room("night", False)
                    await hass.services.async_call(
                        "input_boolean", "turn_on", {"entity_id": override_id}, blocking=True
                    )
                    await verify_room("night", True)
                    await hass.services.async_call(
                        "input_boolean", "turn_off", {"entity_id": override_id}, blocking=True
                    )
                    await verify_room("night", False)
                    print(
                        "Verified native owner eligibility without occupancy, rank shift, "
                        "and real isolated helper override changes",
                        flush=True,
                    )
                from custom_components.ede.runtime import runtime_for

                conn = runtime_for(entry).connections
                await conn.prepare()
                net_before = await conn.status()
                assert net_before["active"] is False
                before = await panel("status")
                assert await hass.config_entries.async_reload(entry.entry_id)
                await check_initial()
                after = await panel("status")
                conn = runtime_for(entry).connections
                await conn.prepare()
                net_after = await conn.status()
                assert net_after["identity"] == net_before["identity"]
                assert net_after["active"] is False
                assert before["smart_ac"]["revision"] == after["smart_ac"]["revision"]
                assert not hass.services.async_services().get("ede", {})
                print(
                    "Verified reload, static policy, physical withholding and no actuator services",
                    flush=True,
                )
            entry_id = entry.entry_id
            await hass.async_stop()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                second_port = sock.getsockname()[1]
            hass = await bootstrap(config, second_port)
            entry = hass.config_entries.async_get_entry(entry_id)
            assert entry is not None
            await wait_for(lambda: entry.state.value == "loaded", "cold Core restart loaded EDE")
            rt = runtime_for(entry)

            async def cold_policy():
                for _ in range(100):
                    data = rt._smart_ac_result
                    if data is not None:
                        evidence = data["evidence"]
                        if all(
                            evidence["custom." + k]["value"] == v
                            for k, v in (
                                ("core_setpoint", 21),
                                ("core_variance", 1.5),
                                ("room_offset", -2),
                            )
                        ):
                            assert evidence["custom.room_temperature"]["value"] is None
                            assert evidence["custom.outdoor_temperature"]["value"] is None
                            assert data["action_sent"] is False
                            return
                    await asyncio.sleep(0.15)
                raise AssertionError("cold restart did not resolve native owner settings")

            await cold_policy()
            await rt.connections.prepare()
            cold_status = await rt.connections.status()
            assert cold_status["identity"] == net_before["identity"]
            assert cold_status["active"] is False
            assert not hass.services.async_services().get("ede", {})
            print(
                "Verified cold restart, persisted settings and unchanged disarmed peer",
                flush=True,
            )
        finally:
            await hass.async_stop()
            sys.path.remove(str(config))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.addaudithook(loopback_only)
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("--owner-schedule", action="store_true")
    options = parser.parse_args()
    asyncio.run(main(options.package.resolve(), options.owner_schedule))
