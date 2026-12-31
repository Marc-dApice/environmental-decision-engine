"""Exercise a released EDE runtime in a temporary, loopback-only Home Assistant."""

import argparse
import asyncio
import json
import logging
import re
import socket
import sys
import tempfile
import zipfile
from collections.abc import Awaitable, Callable
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from homeassistant import bootstrap as ha_bootstrap
from homeassistant import loader
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.const import __version__
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import get_instance
from playwright.async_api import async_playwright

PRIMARY = "sensor.synthetic_primary"
BACKUP = "sensor.synthetic_backup"
OUTPUT = "sensor.ede_sm_canopy"


def loopback_only(event: str, args: tuple[Any, ...]) -> None:
    """Keep the isolated Core fixture on loopback, including accidental network setup."""
    if event in {"socket.connect", "socket.sendto", "socket.bind"}:
        address = args[1]
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise OSError("Isolated acceptance allows loopback addresses only")
    elif event == "socket.getaddrinfo" and args[0] not in {"127.0.0.1", "::1", "localhost", None}:
        raise OSError("Isolated acceptance allows loopback DNS names only")


def document() -> dict[str, Any]:
    def mapping(entity: str, identifier: str, priority: int, freshness: int) -> dict[str, Any]:
        return {
            "identifier": identifier,
            "logical_input_id": "custom.canopy",
            "physical_source_id": identifier,
            "integration_domain": "sensor",
            "entity_id": entity,
            "data_type": "number",
            "source_unit": "°C",
            "priority": priority,
            "freshness_seconds": freshness,
            "expected_update_interval_seconds": 2,
            "recovery_observations": 2,
            "measurement_boundary": "synthetic greenhouse",
            "semantically_verified": True,
        }

    return {
        "schema_version": 1,
        "revision": "synthetic",
        "logical_inputs": [
            {
                "identifier": "custom.canopy",
                "display_name": "Canopy",
                "domain": "custom",
                "data_type": "number",
                "unit": "°C",
                "measurement_semantics": "temperature",
                "measurement_scope": "synthetic greenhouse",
                "measurement_kind": "instantaneous",
                "publication": {
                    "device_class": "temperature",
                    "state_class": "measurement",
                    "suggested_entity_id": OUTPUT,
                },
            },
            {
                "identifier": "custom.phase",
                "display_name": "Phase",
                "domain": "custom",
                "data_type": "categorical",
                "allowed_values": ["ready", "waiting"],
                "measurement_semantics": "phase",
            },
            {
                "identifier": "custom.presence",
                "display_name": "Presence",
                "domain": "custom",
                "data_type": "boolean",
                "measurement_semantics": "presence",
            },
            {
                "identifier": "custom.label",
                "display_name": "Label",
                "domain": "custom",
                "data_type": "text",
                "measurement_semantics": "label",
            },
        ],
        "source_mappings": [
            mapping(PRIMARY, "source.primary", 0, 2),
            mapping(BACKUP, "source.backup", 1, 20),
            *(
                {
                    "identifier": f"source.{name}",
                    "logical_input_id": f"custom.{name}",
                    "physical_source_id": f"source.{name}",
                    "integration_domain": "sensor",
                    "entity_id": f"sensor.synthetic_{name}",
                    "data_type": kind,
                    "measurement_boundary": "synthetic",
                    "semantically_verified": True,
                }
                for name, kind in (
                    ("phase", "categorical"),
                    ("presence", "boolean"),
                    ("label", "text"),
                )
            ),
        ],
    }


async def wait_for(predicate: Any, label: str, seconds: float = 12) -> None:
    async with asyncio.timeout(seconds):
        while not predicate():
            await asyncio.sleep(0.04)
    print(f"Verified {label}", flush=True)


async def bootstrap(config: Path, port: int) -> HomeAssistant:
    hass = HomeAssistant(str(config))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    config_data = {
        "homeassistant": {
            "name": "EDE acceptance",
            "time_zone": "Australia/Sydney",
            "latitude": 0,
            "longitude": 0,
            "elevation": 0,
            "unit_system": "metric",
        },
        "http": {"server_host": "127.0.0.1", "server_port": port},
        "frontend": {},
        "input_number": {},
        "automation": {},
        "recorder": {"commit_interval": 1},
    }
    async with asyncio.timeout(45):
        previous = ha_bootstrap.DEFAULT_INTEGRATIONS
        try:
            ha_bootstrap.DEFAULT_INTEGRATIONS = set()
            assert await ha_bootstrap.async_from_config_dict(config_data, hass) is hass
        finally:
            ha_bootstrap.DEFAULT_INTEGRATIONS = previous
        await hass.async_start()
    return hass


async def accept(hass: HomeAssistant, config: Path, port: int, browser: bool) -> tuple[str, Path]:
    owner = await hass.auth.async_create_user("Isolated admin", group_ids=[GROUP_ID_ADMIN])
    token = hass.auth.async_create_access_token(
        await hass.auth.async_create_refresh_token(owner, client_id=f"http://127.0.0.1:{port}/")
    )
    observer = await hass.auth.async_create_user("Isolated viewer", group_ids=[GROUP_ID_USER])
    viewer_token = hass.auth.async_create_access_token(
        await hass.auth.async_create_refresh_token(observer, client_id=f"http://127.0.0.1:{port}/")
    )
    import aiohttp

    endpoint = f"http://127.0.0.1:{port}"
    events = []

    @callback
    def listen(event: Any) -> None:
        events.append(event.data)

    hass.bus.async_listen("ede_incident", listen)
    if browser:
        await promote_http(endpoint, token)
        await browser_onboard(hass, endpoint, port, token, owner.id)
        entries = hass.config_entries.async_entries("ede")
        assert len(entries) == 1, entries
        entry = entries[0]
        await wait_for(lambda: entry.state.value == "loaded", "browser-created entry loaded")
    else:
        flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
        assert flow["type"] == "form", flow
        created = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"name": "EDE pilot"}
        )
        assert created["type"] == "create_entry", created
        entry = created["result"]
    assert entry.state.value == "loaded", entry
    assert not entry.runtime_data.descriptors
    module = __import__("custom_components.ede", fromlist=["__file__"])
    assert module.__file__ is not None
    assert Path(module.__file__).is_relative_to(config), module.__file__
    print("Verified empty install and onboarding from the extracted release", flush=True)
    registry = er.async_get(hass)
    registered_source = registry.async_get_or_create(
        "sensor", "input_number", "ede_acceptance_primary", suggested_object_id="synthetic_primary"
    )
    assert registered_source.entity_id == PRIMARY
    registered_backup = registry.async_get_or_create(
        "sensor", "input_number", "ede_acceptance_backup", suggested_object_id="synthetic_backup"
    )
    assert registered_backup.entity_id == BACKUP
    options = await hass.config_entries.options.async_init(entry.entry_id)
    assert options["type"] == "menu"
    option_form = await hass.config_entries.options.async_configure(
        options["flow_id"], {"next_step_id": "mapping"}
    )
    assert option_form["type"] == "form"
    quick = await hass.config_entries.options.async_configure(
        option_form["flow_id"],
        {
            "logical_input": "quick_probe",
            "display_name": "Quick probe",
            "entity": PRIMARY,
            "data_type": "number",
            "source_unit": "°C",
            "unit": "°C",
            "measurement_scope": "synthetic greenhouse",
            "priority": 10,
            "freshness": 40,
            "recovery": 1,
            "verified": True,
        },
    )
    assert quick["type"] == "create_entry", quick
    await hass.async_block_till_done()
    assert any("quick" in item.logical_input for item in entry.runtime_data.descriptors)
    await wait_for(
        lambda: registry.async_get("sensor.ede_sm_custom_dquick_uprobe") is not None,
        "native quick mapping and registered entity",
    )
    if browser:
        hass.states.async_set(
            BACKUP,
            "19",
            {"device_class": "temperature", "unit_of_measurement": "°C"},
        )
        hass.states.async_set(
            "weather.synthetic_local",
            "sunny",
            {
                "friendly_name": "Synthetic local weather",
                "temperature": 19.0,
                "temperature_unit": "°C",
            },
        )
        hass.states.async_set(
            "climate.synthetic_ac",
            "cool",
            {
                "friendly_name": "Synthetic air conditioner",
                "hvac_modes": ["heat", "cool", "off"],
                "fan_modes": ["auto", "low", "high"],
                "fan_mode": "auto",
            },
        )
        await browser_add_backup(hass, endpoint, port, token, entry.entry_id, owner.id)
        quick_document = entry.options["document"]
        quick_sources = [
            item
            for item in quick_document["source_mappings"]
            if item["logical_input_id"] == "custom.quick_probe"
        ]
        assert len(quick_sources) == 2, quick_sources
        assert all(
            "registered_input_id" in item and "entity_id" not in item for item in quick_sources
        )
        assert registry.async_get("sensor.ede_sm_custom_dquick_uprobe") is not None
    options = await hass.config_entries.options.async_init(entry.entry_id)
    option_form = await hass.config_entries.options.async_configure(
        options["flow_id"], {"next_step_id": "notifications"}
    )
    notifications = await hass.config_entries.options.async_configure(
        option_form["flow_id"], {"local_notifications": True, "minimum_severity": "info"}
    )
    assert notifications["type"] == "create_entry", notifications
    await hass.async_block_till_done()

    async with aiohttp.ClientSession() as session:
        socket_endpoint = f"{endpoint}/api/websocket"
        async with session.ws_connect(socket_endpoint) as unauthorised:
            assert (await unauthorised.receive_json())["type"] == "auth_required"
            await unauthorised.send_json({"type": "auth", "access_token": viewer_token})
            assert (await unauthorised.receive_json())["type"] == "auth_ok"
            await unauthorised.send_json(
                {
                    "id": 1,
                    "type": "ede/panel",
                    "entry_id": entry.entry_id,
                    "operation": "export",
                }
            )
            assert not (await unauthorised.receive_json())["success"]
        async with session.ws_connect(socket_endpoint) as ws:
            assert (await ws.receive_json())["type"] == "auth_required"
            await ws.send_json({"type": "auth", "access_token": token})
            assert (await ws.receive_json())["type"] == "auth_ok"
            request_id = 0

            async def call(operation: str, *, reject: str = "", **fields: Any) -> Any:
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
                async with asyncio.timeout(15):
                    response = await ws.receive_json()
                assert response["id"] == request_id, response
                if reject:
                    assert not response["success"] and reject in response["error"]["message"], (
                        response
                    )
                    return None
                assert response["success"], response
                return response["result"]

            payload = document()
            generic_boundary = module.EDE_VERSION in {
                "0.1.0-alpha.22",
                "0.1.0-alpha.23",
                "0.1.0-alpha.24",
                "0.1.0-alpha.25",
            }
            if generic_boundary:
                payload["domains"] = [
                    {
                        "identifier": "external_example",
                        "enabled": True,
                        "settings": {"legacy": {"value": 1}},
                    }
                ]
            payload["rules"] = [
                {
                    "id": "review_canopy",
                    "mode": "shadow",
                    "output": "custom.canopy",
                    "required_inputs": ["custom.canopy"],
                    "clauses": [
                        {
                            "id": "warm",
                            "outcome": "recommend",
                            "when": [{"input": "custom.canopy", "op": "gt", "value": 19}],
                        }
                    ],
                }
            ]
            payload["source_mappings"][0]["registry_id"] = registered_source.id
            if browser:
                loaded = __import__(
                    "custom_components.ede.core.registered_inputs",
                    fromlist=["register_legacy_inputs"],
                )
                payload = loaded.register_legacy_inputs(payload)
            preview = await call("preview", document=payload)
            assert OUTPUT in preview["entities"]
            await call("activate", document=payload, confirmation=preview["confirmation"])
            assert (await call("export"))["document"]["revision"] == preview["revision"]
            assert (await call("previous"))["removed"] == [
                "custom.canopy",
                "custom.label",
                "custom.phase",
                "custom.presence",
            ]
            started = datetime.fromisoformat((await call("status"))["through"])
            print("Verified account permissions and staged configuration import/export", flush=True)

            def source(entity: str, value: str) -> None:
                hass.states.async_set(entity, value, {"unit_of_measurement": "°C"})

            def active() -> str | None:
                if current := hass.states.get(OUTPUT):
                    return current.attributes.get("active_source")
                return None

            source(PRIMARY, "20")
            source(BACKUP, "20")
            hass.states.async_set("sensor.synthetic_phase", "ready")
            hass.states.async_set("sensor.synthetic_presence", "off")
            hass.states.async_set("sensor.synthetic_label", "sample")
            await wait_for(lambda: active() == "source.primary", "primary selection")
            trace_decision = (await call("status"))["shadow_decisions"][0]
            assert trace_decision["outcome"] == "recommend"
            assert trace_decision["revision"] == preview["revision"]
            assert trace_decision["output"] == "custom.canopy"
            assert trace_decision["clauses_evaluated"][0]["checks"][0]["result"] == "passed"
            assert trace_decision["evidence"][0]["value"] == 20
            assert trace_decision["evidence"][0]["mapping_id"] == "source.primary"
            assert trace_decision["evidence"][0]["observation_id"]
            assert trace_decision["action_sent"] is False
            if generic_boundary:
                from custom_components.ede.consumer_api import async_read_snapshot

                exact = await async_read_snapshot(
                    hass,
                    entry_id=entry.entry_id,
                    expected_revision=preview["revision"],
                    logical_inputs=("custom.canopy",),
                )
                row = exact.reading("custom.canopy")
                assert row.value == 20 and row.eligible_at(exact.captured_at) == 20
                assert row.source_entity == PRIMARY and row.valid_until is not None
                assert row.eligible_at(row.valid_until) is None
                if module.EDE_VERSION in {"0.1.0-alpha.23", "0.1.0-alpha.24", "0.1.0-alpha.25"}:
                    from threading import Event
                    from unittest.mock import patch

                    runtime = entry.runtime_data
                    history = runtime._historical_status
                    entered, release = Event(), Event()

                    def held_history(*args: Any) -> dict[str, object]:
                        entered.set()
                        if not release.wait(5):
                            raise AssertionError("History concurrency acceptance timed out")
                        return history(*args)

                    with patch.object(runtime, "_historical_status", held_history):
                        historical = asyncio.create_task(runtime.status())
                        try:
                            assert await asyncio.to_thread(entered.wait, 2)
                            fast = await asyncio.wait_for(call("status", include_history=False), 2)
                            assert fast["revision"] == preview["revision"]
                            assert not fast.get("history_complete")
                            peer = await asyncio.wait_for(call("connections"), 2)
                            assert peer["active"] is False
                            fresh = await asyncio.wait_for(
                                async_read_snapshot(
                                    hass,
                                    entry_id=entry.entry_id,
                                    expected_revision=preview["revision"],
                                    logical_inputs=("custom.canopy",),
                                ),
                                2,
                            )
                            assert (
                                fresh.reading("custom.canopy").eligible_at(fresh.captured_at) == 20
                            )
                        finally:
                            release.set()
                            completed = await asyncio.wait_for(historical, 10)
                        assert completed["history_complete"] is True
                    print(
                        "Verified native peer/current/consumer independence while history is held",
                        flush=True,
                    )
                if module.EDE_VERSION in {"0.1.0-alpha.24", "0.1.0-alpha.25"}:
                    import time

                    runtime = entry.runtime_data
                    take = runtime._take_snapshot
                    entered, release = Event(), Event()
                    processed: list[str] = []

                    def slower_batch(reports: Any, *args: Any) -> Any:
                        if not entered.is_set():
                            entered.set()
                            if not release.wait(4):
                                raise AssertionError("Observation fairness fixture timed out")
                        processed.extend(
                            item[1].state
                            for item in reports
                            if item[0] == "source.primary" and item[1] is not None
                        )
                        return take(reports, *args)

                    values = [str(20 + index / 100) for index in range(1, 41)]
                    with patch.object(runtime, "_take_snapshot", slower_batch):
                        source(PRIMARY, values[0])
                        try:
                            assert await asyncio.to_thread(entered.wait, 2)
                            for value in values[1:]:
                                source(PRIMARY, value)
                            await asyncio.sleep(0)
                            pending = asyncio.create_task(call("status", include_history=False))
                            await asyncio.sleep(0.03)
                            begin = time.monotonic()
                            release.set()
                            partial_status = await asyncio.wait_for(pending, 3)
                            assert partial_status["observation_pending"] is True
                            assert partial_status["revision"] == preview["revision"]
                            print(
                                "Verified native status while actual HA reports queue:",
                                round(time.monotonic() - begin, 3),
                                "seconds",
                                flush=True,
                            )
                            await wait_for(
                                lambda: not runtime._reports
                                and runtime._task is not None
                                and runtime._task.done(),
                                "native observation queue drain",
                            )
                        finally:
                            release.set()
                        assert processed == values
                    controller = await async_read_snapshot(
                        hass,
                        entry_id=entry.entry_id,
                        expected_revision=preview["revision"],
                        logical_inputs=("custom.canopy",),
                    )
                    row = controller.reading("custom.canopy")
                    # Backup remains 20; conflicting primary readings must be withheld.
                    assert row.value is None and row.quality == "conflict"
                    latest = hass.states.get(PRIMARY)
                    assert latest is not None and row.received_at == latest.last_reported
                    assert row.valid_until is not None
                    assert row.eligible_at(row.valid_until) is None
                    print(
                        "Verified 40 native HA reports processed with exact receipt preserved",
                        flush=True,
                    )
                    source(PRIMARY, "20")
                    await wait_for(
                        lambda: (state := hass.states.get(OUTPUT)) is not None
                        and float(state.state) == 20,
                        "restore fixture source",
                    )
                    restored = await async_read_snapshot(
                        hass,
                        entry_id=entry.entry_id,
                        expected_revision=preview["revision"],
                        logical_inputs=("custom.canopy",),
                    )
                    assert restored.reading("custom.canopy").eligible_at(restored.captured_at) == 20
                for rev, inputs in (
                    ("wrong", ("custom.canopy",)),
                    (preview["revision"], ("custom.unknown",)),
                    (preview["revision"], ("custom.canopy", "custom.canopy")),
                ):
                    try:
                        await async_read_snapshot(
                            hass,
                            entry_id=entry.entry_id,
                            expected_revision=rev,
                            logical_inputs=inputs,
                        )
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("Invalid external consumer scope accepted")
                stat = await call("status")
                assert stat["external_domain_review_required"] == ["external_example"]
                assert entry.options["document"]["domains"] == payload["domains"]
                assert "smart_ac" not in stat
                assert hass.services.async_services().get("ede", {}) == {}
                print(
                    "Verified generic read-only snapshot scope/expiry and opaque legacy settings",
                    flush=True,
                )
            print("Verified runtime shadow rule and exact source evidence", flush=True)
            await wait_for(
                lambda: hass.states.is_state("sensor.ede_sm_custom_dlabel", "sample"),
                "text publication",
            )
            assert hass.states.is_state("binary_sensor.ede_sm_custom_dpresence", "off")
            phase_state = hass.states.get("sensor.ede_sm_custom_dphase")
            assert phase_state is not None
            assert phase_state.attributes["options"] == [
                "ready",
                "waiting",
            ]
            output_state = hass.states.get(OUTPUT)
            assert output_state is not None
            assert output_state.attributes["ede_source"] == "source_manager"
            due = started + timedelta(seconds=2)
            await asyncio.sleep(max(0.0, (due - datetime.now(UTC)).total_seconds()))
            source(PRIMARY, "20")
            await wait_for(
                lambda: active() == "source.backup", "expiry and fallback at an identical value"
            )
            assert hass.states.is_state(OUTPUT, "20.0")
            closed_slots = started + timedelta(seconds=6.28)
            await asyncio.sleep(max(0.0, (closed_slots - datetime.now(UTC)).total_seconds()))
            await entry.runtime_data._cycle()
            independent = await call("status")
            delivery = independent["sources"][0]["reliability"]["today"]["delivery"]
            availability = independent["inputs"][0]["history"]["today"]["availability"]
            assert (delivery["numerator"], delivery["denominator"]) == (1, 3), delivery
            assert availability["numerator"] / availability["denominator"] > 0.95, availability
            print(
                "Verified 1/3 delivered opportunities with uninterrupted post-start fallback",
                flush=True,
            )
            source(PRIMARY, "20")
            await asyncio.sleep(0.2)
            assert active() == "source.backup"
            source(PRIMARY, "20")
            await wait_for(
                lambda: active() == "source.primary",
                "recovery from a distinct unchanged HA state report",
            )
            hass.states.async_set("sensor.synthetic_phase", "unrecognised")
            await wait_for(
                lambda: hass.states.is_state("sensor.ede_sm_custom_dphase", "unavailable"),
                "invalid category withholding",
            )
            status = await call("status")
            assert (
                status["sources"][0]["reliability"]["today"]["request_success"]["denominator"] == 0
            )
            assert status["sources"][0]["reliability"]["today"]["entity_reports"] >= 3, status[
                "sources"
            ][0]
            assert status["inputs"][0]["history"]["today"]["failovers"] >= 1
            diagnostic = await call("diagnostic", identifier=status["diagnostics"][-1]["id"])
            assert "unrecognised" not in json.dumps(diagnostic)
            assert await call("diagnostic", identifier=status["diagnostics"][-1]["id"], human=True)
            assert any(event["category"] == "failover_initiated" for event in events)
            assert any(event["category"] == "preferred_source_restored" for event in events)
            assert hass.services.async_services().get("ede", {}) == {}
            request_id += 1
            await ws.send_json({"id": request_id, "type": "persistent_notification/get"})
            result = await ws.receive_json()
            assert result["id"] == request_id and result["success"], result
            assert any(row["title"] == "EDE incident" for row in result["result"]), result
            print(
                "Verified reports, diagnostics, incident events, in-app notifications and services",
                flush=True,
            )
            source(PRIMARY, "20")
            await wait_for(lambda: active() == "source.primary", "live source ready for trial")
            trial = await call(
                "simulate", identifier="source.primary", fault="unavailable", seconds=1
            )
            assert trial["active"]["selected"] == "source.backup", trial
            assert active() == "source.primary"
            await asyncio.sleep(1.15)
            trial = await call("simulation_status")
            assert trial["active"] is None and trial["history"][-1]["action"] == "expired", trial
            assert all("simulation" not in event for event in events)
            print("Verified independent simulation, audit and expiry", flush=True)
            if browser:
                manifest = json.loads(
                    (config / "custom_components" / "ede" / "manifest.json").read_text(
                        encoding="utf-8"
                    )
                )
                await render(endpoint, port, token, entry.entry_id, owner.id, manifest["version"])
            renamed = registry.async_update_entity(
                PRIMARY, new_entity_id="sensor.synthetic_renamed"
            )
            assert renamed.id == registered_source.id
            await hass.async_block_till_done()
            source(renamed.entity_id, "20")
            source(BACKUP, "20")
            await wait_for(
                lambda: active() in ("source.backup", "source.primary"), "source registry rename"
            )
            assert (await call("status"))["sources"][0]["entity"] == renamed.entity_id
            # Recovery requires two distinct reports, even if the value has not changed.
            await asyncio.sleep(0.2)
            source(renamed.entity_id, "20")
            await wait_for(lambda: active() == "source.primary", "renamed primary evidence")
            await entry.runtime_data._cycle()
            renamed_decision = (await call("status"))["shadow_decisions"][0]
            assert renamed_decision["evidence"][0]["source_entity"] == renamed.entity_id
            hass.states.async_set(renamed.entity_id, "unavailable")
            hass.states.async_set(BACKUP, "unavailable")
            await wait_for(
                lambda: hass.states.is_state(OUTPUT, "unavailable"), "loss of every eligible source"
            )
            lost = (await call("status"))["shadow_decisions"][0]
            assert lost["outcome"] == "withhold"
            assert lost["reason"] == "unresolved_clause"
            assert lost["evidence"][0]["value"] is None
            assert lost["evidence"][0]["observation_id"] is None
            assert lost["action_sent"] is False
            print("Verified shadow evaluation withholds when every source is lost", flush=True)
            # Recovery requires distinct fresh reports, even when the readings agree.
            source(BACKUP, "20")
            await asyncio.sleep(0.2)
            source(BACKUP, "20")
            await wait_for(
                lambda: active() == "source.backup", "fresh fallback after complete source loss"
            )
            await entry.runtime_data._cycle()
            recovered = (await call("status"))["shadow_decisions"][0]
            assert recovered["outcome"] == "recommend"
            assert recovered["revision"] == lost["revision"] == preview["revision"]
            assert recovered["evidence"][0]["mapping_id"] == "source.backup"
            assert recovered["evidence"][0]["observation_id"]
            assert recovered["evaluated_at"] > lost["evaluated_at"]
            assert recovered["action_sent"] is False
            assert hass.services.async_services().get("ede", {}) == {}
            print("Verified fresh evidence restores the shadow recommendation only", flush=True)
            await verify_recorder(hass, started)
            if browser:
                rule = {
                    "id": "manager_rule",
                    "mode": "shadow",
                    "output": "custom.canopy",
                    "required_inputs": ["custom.canopy"],
                    "clauses": [
                        {
                            "id": "first",
                            "outcome": "decline",
                            "when": [{"input": "custom.canopy", "op": "gt", "value": 1}],
                        }
                    ],
                }
                base = preview["revision"]
                await call("preview_shadow_rule", rule=rule, base_revision="old", reject="Refresh")
                invalid = {
                    **rule,
                    "clauses": [
                        {
                            "id": "first",
                            "outcome": "decline",
                            "when": [{"input": "custom.canopy", "op": "gt", "value": "wrong type"}],
                        }
                    ],
                }
                await call(
                    "preview_shadow_rule", rule=invalid, base_revision=base, reject="finite number"
                )
                draft_result = await call("preview_shadow_rule", rule=rule, base_revision=base)
                assert draft_result["decision"]["outcome"] == "decline"
                assert draft_result["decision"]["action_sent"] is False
                assert (await call("status"))["shadow_decisions"][0]["id"] == "review_canopy"
                await call(
                    "save_shadow_rule",
                    rule=rule,
                    base_revision=base,
                    confirmation="wrong",
                    reject="Preview this exact rule",
                )
                before = (await call("export"))["document"]
                assert before["revision"] == base

                async def set_rule_source(available: bool) -> None:
                    hass.states.async_set(
                        BACKUP,
                        "20" if available else "unavailable",
                        {"unit_of_measurement": "\u00b0C"},
                    )
                    if available:
                        await asyncio.sleep(0.2)
                        source(BACKUP, "20")
                    await wait_for(
                        lambda: active() == ("source.backup" if available else None),
                        "rule-test source availability",
                    )
                    await entry.runtime_data._cycle()

                await rule_manager_browser(
                    endpoint, port, token, entry.entry_id, owner.id, set_rule_source
                )
                saved = (await call("export"))["document"]
                assert [item["id"] for item in saved["rules"]] == ["review_canopy", "manager_rule"]
                assert saved["revision"] != base
                assert saved["source_mappings"] == before["source_mappings"]
                if json.loads(
                    (config / "custom_components/ede/manifest.json").read_text(encoding="utf-8")
                )["version"] in (
                    "0.1.0-alpha.15",
                    "0.1.0-alpha.16",
                    "0.1.0-alpha.17",
                    "0.1.0-alpha.19",
                    "0.1.0-alpha.20",
                    "0.1.0-alpha.21",
                    "0.1.0-alpha.22",
                    "0.1.0-alpha.23",
                    "0.1.0-alpha.24",
                    "0.1.0-alpha.25",
                ):
                    updated = saved["rules"][1]
                    assert updated["clauses"][0]["when"][0]["value"] == 999
                    assert updated["priority"] == 10
                    assert [clause["id"] for clause in updated["clauses"]] == [
                        "clause_1",
                        "clause_2",
                    ]
                    assert saved["rules"][0] == before["rules"][0]
                    stale_edit = await call(
                        "preview_shadow_rule",
                        rule=updated,
                        edit_rule_id="manager_rule",
                        base_revision=saved["revision"],
                    )
                    assert stale_edit["decision"]["id"] == "manager_rule"
                    assert stale_edit["decision"]["outcome"] == "decline"
                    await call(
                        "preview_shadow_rule",
                        rule={**updated, "id": "other"},
                        edit_rule_id="manager_rule",
                        base_revision=saved["revision"],
                        reject="cannot be changed",
                    )
                    await call(
                        "preview_shadow_rule",
                        rule={**updated, "id": "missing"},
                        edit_rule_id="missing",
                        base_revision=saved["revision"],
                        reject="no longer exists",
                    )
                    await call(
                        "save_shadow_rule",
                        rule=updated,
                        edit_rule_id="manager_rule",
                        base_revision=base,
                        confirmation=stale_edit["confirmation"],
                        reject="Refresh",
                    )
                    altered = json.loads(json.dumps(updated))
                    altered["clauses"][0]["when"][0]["value"] = 1000
                    await call(
                        "save_shadow_rule",
                        rule=altered,
                        edit_rule_id="manager_rule",
                        base_revision=saved["revision"],
                        confirmation=stale_edit["confirmation"],
                        reject="Preview this exact rule",
                    )
                    await call(
                        "save_shadow_rule",
                        rule={**updated, "output": "invalid"},
                        edit_rule_id="manager_rule",
                        base_revision=saved["revision"],
                        confirmation=stale_edit["confirmation"],
                        reject="unknown",
                    )
                    assert (await call("export"))["document"] == saved
                await call(
                    "save_shadow_rule",
                    rule=rule,
                    base_revision=base,
                    confirmation=draft_result["confirmation"],
                    reject="Refresh",
                )
                assert hass.services.async_services().get("ede", {}) == {}
                print(
                    "Verified Rule Manager save, conflict checks, and no device commands",
                    flush=True,
                )
    return entry.entry_id, entry.runtime_data.path


async def verify_recorder(hass: HomeAssistant, started: datetime) -> None:
    recorder = get_instance(hass)
    async with asyncio.timeout(8):
        while True:
            await recorder.async_block_till_done()
            history = await recorder.async_add_executor_job(
                partial(
                    get_significant_states,
                    hass,
                    started,
                    datetime.now(UTC),
                    [OUTPUT],
                    significant_changes_only=False,
                    include_start_time_state=False,
                )
            )
            sources = {
                item.attributes.get("active_source")
                for item in history.get(OUTPUT, [])
                if not isinstance(item, dict) and item.state == "20.0"
            }
            if {"source.primary", "source.backup"} <= sources:
                break
            await asyncio.sleep(0.2)
    print("Verified Recorder retained both source provenances at the same value", flush=True)


async def promote_http(endpoint: str, token: str) -> None:
    """Promote the isolated HTTP configuration before opening the frontend."""
    import aiohttp

    async with (
        aiohttp.ClientSession() as session,
        session.ws_connect(f"{endpoint}/api/websocket") as ws,
    ):
        assert (await ws.receive_json())["type"] == "auth_required"
        await ws.send_json({"type": "auth", "access_token": token})
        assert (await ws.receive_json())["type"] == "auth_ok"
        await ws.send_json({"id": 1, "type": "http/config/promote"})
        result = await ws.receive_json()
        assert result["id"] == 1 and result["success"], result


async def browser_onboard(
    hass: HomeAssistant, url: str, port: int, token: str, user_id: str
) -> None:
    """Create an EDE config entry through the rendered integration dialog."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(viewport={"width": 1100, "height": 800})
        await context.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{port}/")
            else route.abort(),
        )
        await context.add_init_script(f"""
          localStorage.setItem("hassTokens", JSON.stringify({{
            hassUrl: {json.dumps(url)}, access_token: {json.dumps(token)}, refresh_token: "unused",
            clientId: {json.dumps(url + "/")}, expires: Date.now() + 3600000,
            token_type: "Bearer", expires_in: 3600
          }}));
          localStorage.setItem("selectedUser", {json.dumps(user_id)});
        """)
        page = await context.new_page()
        await page.goto(f"{url}/config/integrations/dashboard/add?domain=ede")
        confirmation = page.get_by_text("Do you want to set up Environmental Decision Engine?")
        try:
            await confirmation.wait_for(timeout=10000)
            await page.get_by_role("button", name="OK", exact=True).click()
        except Exception:
            pass
        try:
            await page.get_by_text("Create an observation-only monitoring instance").wait_for(
                timeout=15000
            )
        except Exception:
            visible = await page.evaluate("""() => {
              const text = root => Array.from(root.children).map(el =>
                (el.shadowRoot ? text(el.shadowRoot) : text(el)) ||
                (el.checkVisibility?.() && el.textContent ? el.textContent.trim() : "")
              ).filter(Boolean).join(" | ");
              return text(document.body).slice(-2400);
            }""")
            print(f"Onboarding view {page.url}, {visible}", flush=True)
            raise
        name = page.locator("step-flow-form ha-form-string input").first
        try:
            await name.fill("EDE pilot", timeout=5000)
        except Exception:
            fields = await page.locator("*").evaluate_all("""els => els
              .filter(el => /(input|field|selector|form)/i.test(el.tagName))
              .map(el => `${el.tagName} label=${el.getAttribute("label")}`)
            """)
            print(f"Onboarding fields {fields}", flush=True)
            raise
        await page.get_by_role("button", name="Submit").click()
        await page.get_by_text("EDE", exact=True).first.wait_for(timeout=15000)
        await wait_for(
            lambda: bool(hass.config_entries.async_entries("ede"))
            and hass.config_entries.async_entries("ede")[0].state.value == "loaded",
            "rendered setup completion",
        )
        print(
            "Verified rendered Devices & Services onboarding and sidebar guidance",
            flush=True,
        )
        await context.close()
        await browser.close()


async def browser_add_backup(
    hass: HomeAssistant,
    url: str,
    port: int,
    token: str,
    entry_id: str,
    user_id: str,
) -> None:
    """Add a second source to an existing input through the rendered EDE panel."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(viewport={"width": 1100, "height": 900})
        await context.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{port}/")
            else route.abort(),
        )
        await context.add_init_script(f"""
          localStorage.setItem("hassTokens", JSON.stringify({{
            hassUrl: {json.dumps(url)}, access_token: {json.dumps(token)}, refresh_token: "unused",
            clientId: {json.dumps(url + "/")}, expires: Date.now() + 3600000,
            token_type: "Bearer", expires_in: 3600
          }}));
          localStorage.setItem("selectedUser", {json.dumps(user_id)});
        """)
        page = await context.new_page()
        await page.goto(f"{url}/ede-{entry_id.lower()}")
        await page.get_by_role("heading", name="Environmental Decision Engine").wait_for(
            timeout=15000
        )
        await page.wait_for_function(
            """() => document.querySelector("home-assistant")?.hass?.states
                       ["weather.synthetic_local"]?.attributes?.temperature === 19""",
            timeout=15000,
        )
        await page.get_by_role("button", name="Inputs", exact=True).click()
        await page.get_by_role("button", name="Add Input", exact=True).click()
        assert not await page.get_by_label("Primary source", exact=True).count()
        assert not await page.get_by_label("Backup source (optional)", exact=True).count()
        await page.get_by_label("Input name", exact=True).fill("Local BOM test")
        search = page.get_by_label("Search home assistant reading", exact=True)
        await search.fill("Synthetic local weather")
        choice = page.get_by_label("Home Assistant reading", exact=True)
        options = await choice.evaluate(
            "(select) => [...select.options].map(item => item.textContent)"
        )
        assert any("weather.synthetic_local" in item for item in options), options
        await search.fill("weather.synthetic_local")
        await choice.select_option("weather.synthetic_local")
        await page.get_by_role("button", name="Preview registration", exact=True).click()
        await page.get_by_role("button", name="Register input", exact=True).click()
        await wait_for(
            lambda: (
                (entry := hass.config_entries.async_get_entry(entry_id)) is not None
                and entry.state.value == "loaded"
                and len(entry.options.get("document", {}).get("registered_inputs", [])) == 2
            ),
            "registration without creating a mapped sensor",
        )
        document = hass.config_entries.async_get_entry(entry_id).options["document"]
        assert len(document["source_mappings"]) == len(document["logical_inputs"]) == 1
        weather = next(
            item
            for item in document["registered_inputs"]
            if item["entity_id"] == "weather.synthetic_local"
        )
        assert weather["entity_attribute"] == "temperature"
        assert weather["display_name"] == "Local BOM test", weather
        await page.get_by_role("cell", name="Local BOM test", exact=True).wait_for(timeout=15000)
        await page.reload()
        await page.get_by_role("cell", name="Local BOM test", exact=True).wait_for(timeout=15000)
        await page.get_by_role("button", name="Input mappings", exact=True).click()
        await page.get_by_role("heading", name="Add a backup source").wait_for(timeout=15000)
        await page.get_by_text("Primary source", exact=False).wait_for(timeout=15000)
        await page.get_by_label("Registered input", exact=True).select_option(weather["identifier"])
        await page.get_by_label("I verified this source measures the same input and scope").check()
        await page.get_by_role("button", name="Preview backup source").click()
        await page.get_by_text("Existing sensor will be updated", exact=False).wait_for(
            timeout=15000
        )
        await (
            page.locator(".sensor-preview")
            .filter(has_text="sensor.ede_sm_custom_dquick_uprobe")
            .wait_for()
        )
        await page.get_by_role("button", name="Save backup source").click()
        await wait_for(
            lambda: (
                (entry := hass.config_entries.async_get_entry(entry_id)) is not None
                and entry.state.value == "loaded"
                and len(entry.options.get("document", {}).get("source_mappings", [])) == 2
            ),
            "rendered backup save and config-entry reload",
        )
        await page.goto(f"{url}/ede-{entry_id.lower()}")
        await page.get_by_role("heading", name="Environmental Decision Engine").wait_for(
            timeout=15000
        )
        await page.get_by_role("button", name="Input mappings", exact=True).click()
        await page.get_by_text("Backup source 1", exact=False).wait_for(timeout=15000)
        await page.get_by_role("button", name="New mapped output", exact=True).click()
        form = page.locator(".new-mapping")
        await form.get_by_label("Registered input", exact=True).select_option(weather["identifier"])
        await form.get_by_label("Output name", exact=True).fill("Outdoor probe")
        output_id = form.get_by_label("Output ID", exact=True)
        assert await output_id.input_value() == "outdoor_probe"
        await output_id.fill("ede_input.outdoor_probe")
        await form.get_by_label("Measurement scope", exact=True).fill("synthetic local outdoors")
        await form.get_by_label("I verified this source measures the same input and scope").check()
        await form.get_by_role("button", name="Preview mapped output").click()
        await form.get_by_text("ede_input. is for registered inputs.", exact=False).first.wait_for()
        assert (
            await form.get_by_label("Registered input", exact=True).input_value()
            == (weather["identifier"])
        )
        assert not await form.get_by_role("button", name="Save mapped output").count()
        await output_id.fill("outdoor_probe")
        await form.get_by_role("button", name="Preview mapped output").click()
        await (
            form.locator(".sensor-preview")
            .filter(has_text="sensor.ede_sm_outdoor_probe")
            .wait_for()
        )
        await form.get_by_role("button", name="Save mapped output").click()
        await wait_for(
            lambda: (
                (entry := hass.config_entries.async_get_entry(entry_id)) is not None
                and entry.state.value == "loaded"
                and len(entry.options.get("document", {}).get("source_mappings", [])) == 3
            ),
            "new mapped output from a reused registered reading",
        )
        print(
            "Verified registered weather input, backup and new mapped output in Chromium",
            flush=True,
        )
        climate = "climate.synthetic_ac"
        for count, label, attribute in ((3, "AC mode", ""), (4, "Fan mode", "fan_mode")):
            await page.goto(f"{url}/ede-{entry_id.lower()}")
            await page.get_by_role("button", name="Inputs", exact=True).click()
            await page.get_by_role("button", name="Add Input", exact=True).click()
            await page.get_by_label("Input name", exact=True).fill(label)
            await page.get_by_label("Search home assistant reading", exact=True).fill(climate)
            await page.get_by_label("Home Assistant reading", exact=True).select_option(climate)
            await page.get_by_label("State or attribute", exact=True).select_option(attribute)
            await page.get_by_role("button", name="Preview registration", exact=True).click()
            await page.get_by_role("button", name="Register input", exact=True).click()
            await wait_for(
                lambda count=count: (
                    (entry := hass.config_entries.async_get_entry(entry_id)) is not None
                    and entry.state.value == "loaded"
                    and len(entry.options["document"]["registered_inputs"]) == count
                ),
                f"{label} registered separately",
            )

        entry = hass.config_entries.async_get_entry(entry_id)
        assert entry is not None
        registered = {
            row["display_name"]: row
            for row in entry.options["document"]["registered_inputs"]
            if row["entity_id"] == climate
        }
        assert registered["AC mode"].get("entity_attribute") is None
        assert registered["Fan mode"]["entity_attribute"] == "fan_mode"
        for count, label, target in ((4, "AC mode", "hvac_mode"), (5, "Fan mode", "fan_mode")):
            await page.goto(f"{url}/ede-{entry_id.lower()}")
            await page.get_by_role("button", name="Input mappings", exact=True).click()
            await page.get_by_role("button", name="New mapped output", exact=True).click()
            form = page.locator(".new-mapping")
            await form.get_by_label("Registered input", exact=True).select_option(
                registered[label]["identifier"]
            )
            await form.get_by_label("Output name", exact=True).fill(label)
            await form.get_by_label("Output ID", exact=True).fill(target)
            await form.get_by_label("Measurement scope", exact=True).fill(
                "synthetic air conditioner"
            )
            await form.get_by_label("Distinct observations before recovery", exact=True).fill("1")
            await form.get_by_label(
                "I verified this source measures the same input and scope"
            ).check()
            await form.get_by_role("button", name="Preview mapped output").click()
            await form.get_by_role("button", name="Save mapped output").click()
            await wait_for(
                lambda count=count: (
                    (entry := hass.config_entries.async_get_entry(entry_id)) is not None
                    and entry.state.value == "loaded"
                    and len(entry.options["document"]["source_mappings"]) == count
                ),
                f"{label} mapped as its own output",
            )

        hass.states.async_set(
            climate,
            "heat",
            {
                "friendly_name": "Synthetic air conditioner",
                "hvac_modes": ["heat", "cool", "off"],
                "fan_modes": ["auto", "low", "high"],
                "fan_mode": "low",
            },
        )
        await wait_for(
            lambda: hass.states.is_state("sensor.ede_sm_hvac_mode", "heat")
            and hass.states.is_state("sensor.ede_sm_fan_mode", "low"),
            "distinct HVAC state and fan attribute on the resolved sensors",
        )
        print(
            "Verified independent categorical HVAC state and fan attribute in Chromium", flush=True
        )

        for index, (raw_id, name, value, attrs, output_id, changed) in enumerate(
            (
                (
                    "sensor.synthetic_damper",
                    "Test damper",
                    "35",
                    {"unit_of_measurement": "%"},
                    "sensor.ede_sm_test_damper",
                    "0",
                ),
                (
                    "switch.synthetic_zone",
                    "Test zone",
                    "on",
                    {},
                    "binary_sensor.ede_sm_test_zone",
                    "off",
                ),
            ),
            start=5,
        ):
            hass.states.async_set(raw_id, value, attrs)
            await page.get_by_role("button", name="Inputs", exact=True).click()
            await page.get_by_role("button", name="Add Input", exact=True).click()
            await page.get_by_label("Input name", exact=True).fill(name)
            await page.get_by_label("Search home assistant reading", exact=True).fill(raw_id)
            await page.get_by_label("Home Assistant reading", exact=True).select_option(raw_id)
            await page.get_by_role("button", name="Preview registration", exact=True).click()
            await page.get_by_role("button", name="Register input", exact=True).click()
            await page.get_by_role("cell", name=name, exact=True).wait_for()
            await page.get_by_role("button", name="Input mappings", exact=True).click()
            await page.get_by_role("button", name="New mapped output", exact=True).click()
            form = page.locator(".new-mapping")
            await form.get_by_label("Filter by name, entity ID or attribute").fill(raw_id)
            source = form.get_by_label("Registered input", exact=True)
            assert await source.locator("option").count() == 2
            await source.select_option(index=1)
            await form.get_by_label("Output name", exact=True).fill(name)
            await form.get_by_label("Measurement scope", exact=True).fill("synthetic zone")
            await form.get_by_label("Distinct observations before recovery").fill("1")
            await form.get_by_label(
                "I verified this source measures the same input and scope"
            ).check()
            if raw_id.startswith("switch"):
                assert not await form.get_by_label("Output unit", exact=True).is_visible()
                assert not await form.get_by_label("Source unit", exact=True).is_visible()
            await form.get_by_role("button", name="Preview mapped output").click()
            await form.get_by_text("Home Assistant entity ID: " + output_id, exact=True).wait_for()
            await form.locator('.mapping-wire[data-validation="good"]').wait_for()
            await form.locator(".mapping-value").last.get_by_text(value, exact=True).wait_for()
            # A changed source refreshes the draft without saving or losing its output ID.
            hass.states.async_set(raw_id, changed, attrs)
            await form.locator(".mapping-value").last.get_by_text(changed, exact=True).wait_for()
            assert hass.states.get(output_id) is None
            if raw_id.startswith("switch"):
                await page.set_viewport_size({"width": 390, "height": 844})
                layout = form.locator(".mapping-layout")
                assert await layout.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
            await form.get_by_role("button", name="Save mapped output").click()
            await wait_for(
                lambda index=index: (
                    (entry := hass.config_entries.async_get_entry(entry_id)) is not None
                    and entry.state.value == "loaded"
                    and len(entry.options["document"]["source_mappings"]) == index + 1
                ),
                f"{name} saved through the mapping editor",
            )
            hass.states.async_set(raw_id, value, {**attrs, "test_report": True})
            await wait_for(
                lambda eid=output_id, state=value: (
                    (actual := hass.states.get(eid)) is not None
                    and (actual.state == state or (state == "35" and actual.state == "35.0"))
                ),
                f"{name} published",
            )
        print(
            "Verified numeric and on/off preview, live refresh, save and mobile layout",
            flush=True,
        )

        await context.close()
        await browser.close()


async def render(
    url: str, port: int, token: str, entry_id: str, user_id: str, manifest_version: str
) -> None:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(viewport={"width": 390, "height": 844})
        await context.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{port}/")
            else route.abort(),
        )
        await context.add_init_script(f"""
          localStorage.setItem("hassTokens", JSON.stringify({{
            hassUrl: {json.dumps(url)}, access_token: {json.dumps(token)}, refresh_token: "unused",
            clientId: {json.dumps(url + "/")}, expires: Date.now() + 3600000,
            token_type: "Bearer", expires_in: 3600
          }}));
          localStorage.setItem("selectedUser", {json.dumps(user_id)});
        """)
        page = await context.new_page()
        await page.goto(f"{url}/ede-{entry_id.lower()}")
        try:
            await page.get_by_role("heading", name="Environmental Decision Engine").wait_for(
                timeout=12000
            )
        except Exception:
            print(f"Browser URL {page.url} title {await page.title()}", flush=True)
            raise
        versions = page.get_by_role("region", name="EDE version information")
        await versions.get_by_text(f"EDE version: {manifest_version}", exact=True).wait_for()
        for label in ("Integration layer", "Mapping layer", "Fault simulator"):
            await versions.get_by_text(label, exact=True).wait_for()
        component_versions = await versions.locator("dd").all_text_contents()
        assert len(component_versions) == 3
        assert all(re.fullmatch(r"\d+\.\d+\.\d+", version) for version in component_versions)
        await page.get_by_role("button", name="Resolved entities", exact=True).click()
        assert await versions.is_visible()
        print("Verified installed release and component versions in mobile panel", flush=True)
        await page.get_by_text(OUTPUT, exact=True).wait_for(timeout=12000)
        await page.get_by_role("button", name="Decision trace", exact=True).click()
        await page.get_by_role("combobox", name="Output").select_option("custom.canopy")
        trace = page.locator(".trace-diagram")
        await trace.get_by_text("review_canopy:", exact=False).wait_for(timeout=12000)
        await trace.get_by_text("Readings used at evaluation", exact=True).wait_for(timeout=12000)
        await trace.get_by_text("Observation ID:", exact=False).wait_for(timeout=12000)
        await trace.get_by_text(f"{PRIMARY} · State", exact=True).wait_for(timeout=12000)
        await trace.get_by_text(f"{BACKUP} · State", exact=True).wait_for(timeout=12000)
        await trace.get_by_text("Current source selection", exact=True).wait_for()
        branch = trace.locator(".trace-branches li").first
        grid_columns = (
            "node => getComputedStyle(node).gridTemplateColumns.trim().split(/\\s+/).length"
        )
        assert await branch.evaluate(grid_columns) == 1
        await page.set_viewport_size({"width": 1260, "height": 840})
        assert await branch.evaluate(grid_columns) == 3
        await page.set_viewport_size({"width": 390, "height": 844})
        print("Verified installed Decision trace graph at mobile and desktop widths", flush=True)
        await page.get_by_role("button", name="Reliability history", exact=True).click()
        await page.get_by_text("Request success", exact=True).wait_for(timeout=12000)
        print("Verified rendered mobile panel, entity ID and reliability headers", flush=True)
        await page.set_viewport_size({"width": 1260, "height": 840})
        await page.get_by_role("button", name="Source health", exact=True).click()
        await page.get_by_text(PRIMARY, exact=True).wait_for(timeout=12000)
        await page.evaluate(
            """async output => {
              const hass = document.querySelector("home-assistant").hass;
              await hass.callWS({type: "lovelace/dashboards/create",
                title: "Synthetic EDE pilot", url_path: "ede-pilot", show_in_sidebar: false});
              await hass.callWS({
                type: "lovelace/config/save", url_path: "ede-pilot",
                config: {views: [{
                  title: "Synthetic EDE pilot", path: "pilot",
                  cards: [{type: "entities", entities: [output]}]
                }]}
              });
            }""",
            OUTPUT,
        )
        await page.goto(f"{url}/ede-pilot/pilot")
        try:
            await page.get_by_text("EDE SM \N{EN DASH} Canopy", exact=True).wait_for(timeout=12000)
        except Exception:
            view = await page.evaluate("""() => {
              const text = root => Array.from(root.children).map(el =>
                (el.shadowRoot ? text(el.shadowRoot) : text(el)) ||
                (el.checkVisibility?.() && el.textContent ? el.textContent.trim() : "")
              ).filter(Boolean).join(" | ");
              return text(document.body).slice(-1800);
            }""")
            print(f"Dashboard view {page.url}, {view}", flush=True)
            raise
        print(
            "Verified rendered desktop panel and ordinary dashboard entity consumption", flush=True
        )
        await page.goto(f"{url}/config/automation/edit/new")
        try:
            await page.get_by_text("New automation", exact=False).first.wait_for(timeout=15000)
        except Exception:
            view = await page.locator("*").evaluate_all("""els => els
              .filter(el => el.checkVisibility?.() && el.textContent?.trim())
              .map(el => `${el.tagName}:${el.textContent.trim()}`).slice(-120)
            """)
            print(f"Automation editor view {page.url}, {view}", flush=True)
            raise
        await page.get_by_text("Add trigger", exact=True).click()
        await page.wait_for_timeout(500)
        await page.get_by_text("Entities", exact=True).last.click()
        await page.wait_for_timeout(500)
        await page.get_by_text("Sensor", exact=True).last.click()
        await page.wait_for_timeout(500)
        await page.get_by_text("EDE SM \N{EN DASH} Canopy", exact=True).last.click()
        await page.locator("ha-list-item-button").filter(has_text="State changed").first.click()
        try:
            await (
                page.locator("ha-automation-row")
                .filter(has_text="EDE SM \N{EN DASH} Canopy")
                .wait_for(timeout=15000)
            )
        except Exception:
            controls = await page.locator("ha-automation-row").all_inner_texts()
            visible = await page.locator("*").evaluate_all("""els => els
              .filter(el => el.checkVisibility?.() && el.textContent?.trim())
              .map(el => `${el.tagName}:${el.textContent.trim()}`).slice(-120)
            """)
            print(f"Automation selection controls {controls}; view {visible}", flush=True)
            raise
        print(
            "Verified the resolved EDE sensor can be selected in the rendered visual "
            "automation editor",
            flush=True,
        )
        await context.close()
        await browser.close()


async def rule_manager_browser(
    url: str,
    port: int,
    token: str,
    entry_id: str,
    user_id: str,
    set_source: Callable[[bool], Awaitable[None]],
) -> None:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(viewport={"width": 390, "height": 844})
        await context.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(f"http://127.0.0.1:{port}/")
            else route.abort(),
        )
        await context.add_init_script(f"""
          localStorage.setItem("hassTokens", JSON.stringify({{
            hassUrl: {json.dumps(url)}, access_token: {json.dumps(token)}, refresh_token: "unused",
            clientId: {json.dumps(url + "/")}, expires: Date.now() + 3600000,
            token_type: "Bearer", expires_in: 3600
          }}));
          localStorage.setItem("selectedUser", {json.dumps(user_id)});
        """)
        page = await context.new_page()
        await page.goto(f"{url}/ede-{entry_id.lower()}")
        await page.get_by_role("button", name="Rule Manager", exact=True).click()
        form = page.locator(".rule-editor")
        await form.get_by_label("Rule ID", exact=False).fill("manager_rule")
        await form.get_by_label("Published output").select_option("custom.canopy")
        await form.get_by_role("checkbox", name=re.compile("custom.canopy")).check()
        priority = form.get_by_label("Rule priority", exact=False)
        arbitration = await priority.count() == 1
        if arbitration:
            assert await priority.input_value() == "100"
            await priority.fill("10")

        preview_rule = form.get_by_role("button", name="Preview shadow rule")
        save_rule = form.get_by_role("button", name="Save shadow rule")
        assert await save_rule.is_disabled()
        for number in (1, 2):
            if number == 2:
                await form.get_by_role("button", name="Add clause", exact=True).click()
            await form.get_by_label(f"Input for clause {number}, condition 1").select_option(
                "custom.canopy"
            )
            await form.get_by_label(f"Comparison for clause {number}, condition 1").select_option(
                "gt"
            )
            await form.get_by_label(f"Value for clause {number}, condition 1", exact=False).fill(
                "1"
            )
        await form.get_by_label("Outcome for clause 2").select_option("recommend")
        await set_source(False)
        await preview_rule.click()
        await form.get_by_role("heading", name="Preview: Withhold").wait_for()
        await set_source(True)
        await preview_rule.click()
        await form.get_by_role("heading", name="Preview: Decline").wait_for()
        if arbitration:
            await form.get_by_role(
                "heading", name="Final recommendation for this draft: decline", exact=True
            ).wait_for()
            await form.get_by_text("Suppressed by priority: review_canopy", exact=True).wait_for()

        await form.get_by_text("Not evaluated", exact=True).wait_for()
        await form.get_by_role("button", name="Move up clause 2", exact=True).click()
        assert await save_rule.is_disabled()
        await preview_rule.click()
        await form.get_by_role("heading", name="Preview: Recommend").wait_for()
        assert await form.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        await save_rule.click()
        await page.get_by_text("manager_rule \u2022 custom.canopy", exact=True).wait_for()
        if await page.get_by_role("button", name="Edit manager_rule", exact=True).count():
            edit = page.get_by_role("button", name="Edit manager_rule", exact=True)
            await edit.click()
            await set_source(True)
            assert (
                await form.get_by_label("Rule ID", exact=False).get_attribute("readonly")
                is not None
            )
            first_value = form.get_by_label("Value for clause 1, condition 1", exact=False)
            assert await first_value.input_value() == "1"
            await first_value.fill("999")
            assert await save_rule.is_disabled()
            await preview_rule.click()
            await form.get_by_role("heading", name="Preview: Decline").wait_for()
            if arbitration:
                assert await priority.input_value() == "10"
                await priority.fill("100")
                assert await save_rule.is_disabled()
                await preview_rule.click()
                await form.get_by_role(
                    "heading", name="Final recommendation for this draft: withhold", exact=True
                ).wait_for()
                await form.get_by_text(
                    "Conflicting outcomes at the same priority; withheld", exact=True
                ).wait_for()

            await page.get_by_role("button", name="Discard draft", exact=True).click()
            await edit.click()
            assert await first_value.input_value() == "1"
            await first_value.fill("999")
            await preview_rule.click()
            await form.get_by_role("heading", name="Preview: Decline").wait_for()
            await save_rule.click()
            await page.get_by_text("Shadow rule updated.", exact=False).wait_for()
            await set_source(True)
            await edit.click()
            assert await first_value.input_value() == "999"
            await page.get_by_role("button", name="Discard draft", exact=True).click()
            print("Verified edit, read-only ID, preview, discard, save and reopen", flush=True)
        await page.get_by_role("button", name="Decision trace", exact=True).click()
        await page.get_by_role("combobox", name="Output").select_option("custom.canopy")
        await page.locator(".trace-diagram").get_by_text("manager_rule:", exact=False).wait_for()
        if arbitration:
            await (
                page.locator(".trace-diagram")
                .get_by_role("heading", name="Final shadow recommendation:", exact=False)
                .wait_for()
            )

        await page.get_by_role("button", name="Summary", exact=True).click()
        summary = page.locator(".summary-grid")
        await summary.wait_for()
        nav = page.get_by_role("navigation", name="EDE views")
        sections = {
            "Inputs": [
                "Inputs",
                "Input mappings",
                "Source health",
                "Reliability history",
                "Active fallback sources",
            ],
            "Rules": ["Rule Manager", "Fault simulation"],
            "Outputs": ["Resolved entities", "Decision trace"],
            "Settings": ["Settings", "EDE Connections", "Incidents", "Diagnostics"],
        }
        for heading, views in sections.items():
            region = nav.locator(f'section[aria-label="{heading}"]')
            for view in views:
                assert await region.get_by_role("button", name=view, exact=True).count() == 1
        await page.get_by_role("button", name="EDE Connections", exact=True).click()
        await page.get_by_role("button", name="Create this EDE identity", exact=True).wait_for()
        assert await page.locator(".panel-layout").evaluate(
            "el => el.scrollWidth <= el.clientWidth + 1"
        )
        await page.get_by_role("button", name="Summary", exact=True).click()
        await summary.locator(".summary-card").first.wait_for()
        assert await summary.locator(".summary-card").count() == 7
        card = summary.locator('[data-key="rules"]')
        await card.click()
        details = page.locator(".summary-detail")
        await details.get_by_text("manager_rule", exact=True).wait_for()
        assert await card.get_attribute("aria-expanded") == "true"
        await summary.locator('[data-key="stale24"]').click()
        await details.get_by_role("heading", name=re.compile("No check-in")).wait_for()
        assert await card.get_attribute("aria-expanded") == "false"
        await page.get_by_role("button", name="Sections", exact=True).click()
        assert not await nav.is_visible()
        await page.get_by_role("button", name="Sections", exact=True).click()
        assert await nav.is_visible()
        assert await summary.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        await page.set_viewport_size({"width": 1440, "height": 900})
        assert await nav.is_visible()
        assert await nav.evaluate("el => getComputedStyle(el).position === 'sticky'")
        assert await page.locator(".panel-layout").evaluate(
            "el => el.scrollWidth <= el.clientWidth + 1"
        )
        print(
            "Verified hierarchical desktop sidebar, mobile toggle and Summary drill-down",
            flush=True,
        )
        await browser.close()


async def main(archive: Path, browser: bool) -> None:
    print(f"Home Assistant Core {__version__}", flush=True)
    with tempfile.TemporaryDirectory(prefix="ede-accept-") as temp, ExitStack() as cleanup:
        config = Path(temp)
        # Keep the fixture namespace visible when Core restores its temporary import path.
        sys.path.insert(0, str(config))
        cleanup.callback(sys.path.remove, str(config))
        with zipfile.ZipFile(archive) as package:
            members = package.namelist()
            if "manifest.json" in members and all(
                not member.startswith("custom_components/") for member in members
            ):
                target = config / "custom_components" / "ede"
            elif "custom_components/ede/manifest.json" in members and all(
                member.startswith("custom_components/ede/") for member in members
            ):
                target = config
            else:
                raise ValueError("Use an EDE distribution or recovery ZIP")
            package.extractall(target)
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
            ),
            encoding="utf-8",
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        hass = await bootstrap(config, port)
        try:
            entry_id, history_path = await accept(hass, config, port, browser)
        finally:
            await hass.async_stop()
        assert history_path.stat().st_size > 0
        restarted = await bootstrap(config, port)
        try:
            entry = restarted.config_entries.async_get_entry(entry_id)
            assert entry is not None and entry.state.value == "loaded"
            if browser:
                saved_rule = next(
                    rule
                    for rule in entry.runtime_data.document.rules
                    if rule.identifier == "manager_rule"
                )
                if json.loads(
                    (config / "custom_components/ede/manifest.json").read_text(encoding="utf-8")
                )["version"] in (
                    "0.1.0-alpha.15",
                    "0.1.0-alpha.16",
                    "0.1.0-alpha.17",
                    "0.1.0-alpha.19",
                    "0.1.0-alpha.20",
                    "0.1.0-alpha.21",
                    "0.1.0-alpha.22",
                    "0.1.0-alpha.23",
                    "0.1.0-alpha.24",
                    "0.1.0-alpha.25",
                ):
                    assert saved_rule.clauses[0].when[0].value == 999
                    assert saved_rule.priority == 10
            state = await entry.runtime_data.status()
            assert state["sources"][0]["reliability"]["today"]["entity_reports"] >= 3
            assert state["diagnostics"]
            assert restarted.states.is_state(OUTPUT, "unavailable")
            print(
                "Verified restart, retained evidence and diagnostics, and no cached restoration; "
                f"{history_path.stat().st_size} bytes"
            )
        finally:
            await restarted.async_stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--browser", action="store_true")
    options = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    sys.addaudithook(loopback_only)
    asyncio.run(main(options.package.resolve(), options.browser))
