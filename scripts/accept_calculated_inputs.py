"""Loopback-only packaged Core acceptance for Alpha 14 reusable calculations."""

import asyncio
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

SCOPE = "synthetic home"
SOC, DRAW, MEASURED = (
    "sensor.synthetic_soc",
    "sensor.synthetic_discharge",
    "sensor.synthetic_runtime",
)
OUT, OTHER = "sensor.ede_sm_runtime_test", "sensor.ede_sm_runtime_other"


def fixture() -> dict[str, Any]:
    specs = [
        ("soc", "battery_state_of_charge", "%", None),
        ("discharge", "battery_discharge_power", "W", None),
        ("runtime_test", "battery_runtime_to_reserve", "h", OUT),
        ("runtime_other", "battery_runtime_to_reserve", "h", OTHER),
    ]
    readings = [
        ("soc", SOC, "%", "sensor"),
        ("discharge", DRAW, "W", "sensor"),
        ("direct", MEASURED, "h", "sensor"),
        ("runtime", "calculated.runtime", "h", "calculated"),
    ]
    return {
        "schema_version": 1,
        "revision": "isolated",
        "logical_inputs": [
            {
                "identifier": f"custom.{name}",
                "domain": "custom",
                "display_name": name,
                "data_type": "number",
                "unit": unit,
                "measurement_semantics": semantic,
                "measurement_scope": SCOPE,
                "freshness_seconds": 60,
                "publication": {"suggested_entity_id": output} if output else {"enabled": False},
            }
            for name, semantic, unit, output in specs
        ],
        "registered_inputs": [
            {
                "identifier": f"ede_input.{name}",
                "display_name": name,
                "entity_id": entity,
                "integration_domain": domain,
                "data_type": "number",
                "source_unit": unit,
            }
            for name, entity, unit, domain in readings
        ],
        "calculated_inputs": [
            {
                "id": "calculated.runtime",
                "kind": "battery_runtime",
                "scope": SCOPE,
                "inputs": {"soc": "custom.soc", "discharge": "custom.discharge"},
                "parameters": {"capacity_kwh": 10, "reserve_percent": 20},
                "maximum_skew_seconds": 10,
            }
        ],
        "source_mappings": [
            {
                "identifier": f"mapping.{name}",
                "logical_input_id": f"custom.{target}",
                "physical_source_id": "calculated.runtime"
                if source == "runtime"
                else f"synthetic.{source}",
                "registered_input_id": f"ede_input.{source}",
                "data_type": "number",
                "source_unit": unit,
                "priority": priority,
                "measurement_boundary": SCOPE,
                "freshness_seconds": 40,
                "semantically_verified": True,
                "recovery_observations": 1,
            }
            for name, target, source, unit, priority in [
                ("soc", "soc", "soc", "%", 1),
                ("discharge", "discharge", "discharge", "W", 1),
                ("runtime_test", "runtime_test", "runtime", "h", 1),
                ("runtime_direct", "runtime_test", "direct", "h", 2),
                ("runtime_other", "runtime_other", "runtime", "h", 2),
                ("other_direct", "runtime_other", "direct", "h", 1),
            ]
        ],
        "rules": [
            {
                "id": "test_runtime",
                "mode": "shadow",
                "output": "custom.runtime_test",
                "required_inputs": ["custom.runtime_test"],
                "clauses": [
                    {
                        "id": "enough",
                        "outcome": "recommend",
                        "when": [{"input": "custom.runtime_test", "op": "gt", "value": 2}],
                    }
                ],
            }
        ],
    }


async def main(package: Path) -> None:
    print("Core", __version__, flush=True)
    with tempfile.TemporaryDirectory(prefix="ede-alpha14-") as directory:
        config = Path(directory)
        sys.path.insert(0, str(config))
        target = config / "custom_components" / "ede"
        target.mkdir(parents=True)
        with zipfile.ZipFile(package) as archive:
            for name in archive.namelist():
                dest = (target / name).resolve()
                assert dest.is_relative_to(target.resolve())
            archive.extractall(target)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        hass = await bootstrap(config, port)
        try:
            owner = await hass.auth.async_create_user(
                "Isolated calculation owner", group_ids=[GROUP_ID_ADMIN]
            )
            token = hass.auth.async_create_access_token(
                await hass.auth.async_create_refresh_token(
                    owner, client_id=f"http://127.0.0.1:{port}/"
                )
            )
            flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
            created = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {"name": "Calculated inputs"}
            )
            assert created["type"] == "create_entry"
            entry = created["result"]
            async with (
                aiohttp.ClientSession() as session,
                session.ws_connect(f"http://127.0.0.1:{port}/api/websocket") as ws,
            ):
                assert (await ws.receive_json())["type"] == "auth_required"
                await ws.send_json({"type": "auth", "access_token": token})
                assert (await ws.receive_json())["type"] == "auth_ok"
                serial = 0

                async def call(operation: str, **payload: Any) -> Any:
                    nonlocal serial
                    serial += 1
                    await ws.send_json(
                        {
                            "id": serial,
                            "type": "ede/panel",
                            "entry_id": entry.entry_id,
                            "operation": operation,
                            **payload,
                        }
                    )
                    async with asyncio.timeout(15):
                        response = await ws.receive_json()
                    assert response["success"], response
                    return response["result"]

                doc = fixture()
                preview = await call("preview", document=doc)
                await call("activate", document=doc, confirmation=preview["confirmation"])
                await wait_for(
                    lambda: entry.state.value == "loaded", "calculation registry activated"
                )
                assert (await call("export"))["document"]["calculated_inputs"][0][
                    "id"
                ] == "calculated.runtime"
                assert hass.states.is_state(OUT, "unavailable")
                hass.states.async_set(SOC, "60", {"unit_of_measurement": "%"})
                hass.states.async_set(DRAW, "1000", {"unit_of_measurement": "W"})
                await wait_for(
                    lambda: hass.states.is_state(OUT, "4.0") or hass.states.is_state(OUT, "4"),
                    "calculated primary",
                )
                assert float(hass.states.get(OTHER).state) == 4
                status = await call("status")
                selected = next(
                    x for x in status["inputs"] if x["logical_input"] == "custom.runtime_test"
                )
                assert selected["calculation"]["id"] == "calculated.runtime"
                assert len(selected["calculation"]["components"]) == 2
                assert (
                    status["shadow_decisions"][0]["evidence"][0]["calculation"]["kind"]
                    == "battery_runtime"
                )
                assert status["shadow_decisions"][0]["action_sent"] is False
                assert status["output_arbitrations"][0]["outcome"] == "recommend"
                # Preview a second rule against the actual same calculated snapshot.
                rule = {
                    "id": "test_guard",
                    "mode": "shadow",
                    "priority": 1,
                    "output": "custom.runtime_test",
                    "required_inputs": ["custom.runtime_test"],
                    "clauses": [
                        {
                            "id": "guard",
                            "outcome": "decline",
                            "when": [{"input": "custom.runtime_test", "op": "gt", "value": 2}],
                        }
                    ],
                }
                original_revision = (await call("export"))["document"]["revision"]
                guard = await call(
                    "preview_shadow_rule", rule=rule, base_revision=original_revision
                )
                assert guard["decision"]["arbitration"]["outcome"] == "decline"
                assert guard["decision"]["arbitration"]["selected_rules"] == ["test_guard"]
                assert guard["decision"]["arbitration"]["suppressed_rules"] == ["test_runtime"]
                conflict = await call(
                    "preview_shadow_rule",
                    rule={**rule, "priority": 100},
                    base_revision=original_revision,
                )
                combined = conflict["decision"]["arbitration"]
                assert combined["outcome"] == "withhold"
                assert combined["reason"] == "priority_conflict"
                assert set(combined["blocking_rules"]) == {"test_guard", "test_runtime"}
                assert combined["action_sent"] is False
                assert (await call("export"))["document"]["revision"] == original_revision
                assert (await call("status"))["output_arbitrations"][0]["outcome"] == "recommend"
                print(
                    "Verified same-snapshot candidate priority, conflict and read-only preview",
                    flush=True,
                )
                hass.states.async_set(MEASURED, "4", {"unit_of_measurement": "h"})
                await wait_for(
                    lambda: hass.states.get(OTHER).attributes.get("active_source")
                    == "synthetic.direct",
                    "measured primary",
                )
                hass.states.async_set(DRAW, "unavailable", {"unit_of_measurement": "W"})
                await wait_for(
                    lambda: hass.states.get(OUT).attributes.get("active_source")
                    == "synthetic.direct",
                    "measured fallback",
                )
                hass.states.async_set(DRAW, "1000", {"unit_of_measurement": "W"})
                await wait_for(
                    lambda: hass.states.get(OUT).attributes.get("active_source")
                    == "calculated.runtime",
                    "calculated recovery",
                )
                hass.states.async_set(MEASURED, "unavailable", {"unit_of_measurement": "h"})
                await wait_for(
                    lambda: hass.states.get(OTHER).attributes.get("active_source")
                    == "calculated.runtime",
                    "calculated fallback",
                )
                # A synthetic attempt to spoof an internal ID is not an accepted source.
                hass.states.async_set("calculated.runtime", "999", {"unit_of_measurement": "h"})
                await asyncio.sleep(0.3)
                assert float(hass.states.get(OUT).state) == 4
                await hass.config_entries.async_reload(entry.entry_id)
                await wait_for(lambda: entry.state.value == "loaded", "entry reloaded")
                await wait_for(
                    lambda: hass.states.is_state(OUT, "unavailable"),
                    "no replay of cached calculation",
                )
                hass.states.async_set(SOC, "61", {"unit_of_measurement": "%"})
                hass.states.async_set(DRAW, "1000", {"unit_of_measurement": "W"})
                await wait_for(
                    lambda: hass.states.get(OUT).state not in ("unknown", "unavailable"),
                    "fresh upstream recovery after reload",
                )
                assert float(hass.states.get(OUT).state) == 4.1
                # Save the independently verified priority against its exact preview.
                base = (await call("export"))["document"]["revision"]
                guard = await call("preview_shadow_rule", rule=rule, base_revision=base)
                assert guard["decision"]["arbitration"]["outcome"] == "decline"
                await call(
                    "save_shadow_rule",
                    rule=rule,
                    base_revision=base,
                    confirmation=guard["confirmation"],
                )
                await wait_for(lambda: entry.state.value == "loaded", "arbitration rule saved")
                assert (await call("export"))["document"]["rules"][1]["priority"] == 1
                hass.states.async_set(SOC, "62", {"unit_of_measurement": "%"})
                hass.states.async_set(DRAW, "1000", {"unit_of_measurement": "W"})
                await wait_for(
                    lambda: hass.states.get(OUT).state == "4.2",
                    "fresh calculated output after save",
                )
                status = await call("status")
                result = status["output_arbitrations"][0]
                assert result["outcome"] == "decline"
                assert result["selected_rules"] == ["test_guard"]
                assert result["action_sent"] is False
                assert float(hass.states.get(OUT).state) == 4.2
                print(
                    "Verified saved priority arbitration leaves calculated output unchanged",
                    flush=True,
                )

                print(
                    "Verified calculated reuse, reciprocal failover, trace, "
                    "spoof rejection and reload.",
                    flush=True,
                )
        finally:
            await hass.async_stop()
            sys.path.remove(str(config))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.addaudithook(loopback_only)
    asyncio.run(main(Path(sys.argv[1]).resolve()))
