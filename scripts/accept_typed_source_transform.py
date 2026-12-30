"""Verify strict typed conversion on actual isolated native Core and exact package."""

import asyncio
import logging
import socket
import sys
import tempfile
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiohttp
from accept_ha import bootstrap, loopback_only, promote_http, wait_for
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.helpers import entity_registry as er

ENTITY = "climate.synthetic_hvac"
OUTPUT = "binary_sensor.ede_sm_custom_dsynthetic_dcooling"


async def main(package: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ede-typed-source-") as directory:
        config = Path(directory)
        sys.path.insert(0, str(config))
        target = config / "custom_components" / "ede"
        target.mkdir(parents=True)
        with zipfile.ZipFile(package) as archive:
            assert all(
                (target / n).resolve().is_relative_to(target.resolve()) for n in archive.namelist()
            )
            archive.extractall(target)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        hass = await bootstrap(config, port)
        try:
            owner = await hass.auth.async_create_user(
                "Synthetic typed owner", group_ids=[GROUP_ID_ADMIN]
            )
            url = f"http://127.0.0.1:{port}"
            token = hass.auth.async_create_access_token(
                await hass.auth.async_create_refresh_token(owner, client_id=url + "/")
            )
            await promote_http(url, token)
            flow = await hass.config_entries.flow.async_init("ede", context={"source": "user"})
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], {"name": "Synthetic typed"}
            )
            entry = result["result"]
            registry = er.async_get(hass)
            binding = registry.async_get_or_create(
                "climate", "synthetic_test", "hvac", suggested_object_id="synthetic_hvac"
            )
            assert binding.entity_id == ENTITY
            doc = {
                "schema_version": 1,
                "revision": "synthetic",
                "logical_inputs": [
                    {
                        "identifier": "custom.synthetic.cooling",
                        "display_name": "Synthetic cooling",
                        "domain": "custom",
                        "data_type": "boolean",
                        "measurement_semantics": "synthetic cooling evidence",
                        "freshness_seconds": 30,
                        "publication": {
                            "enabled": True,
                            "platform": "binary_sensor",
                            "suggested_entity_id": OUTPUT,
                        },
                    }
                ],
                "registered_inputs": [
                    {
                        "identifier": "ede_input.synthetic_hvac_action",
                        "integration_domain": binding.platform,
                        "entity_id": binding.entity_id,
                        "registry_id": binding.id,
                        "entity_attribute": "hvac_action",
                        "timestamp_attribute": "observed",
                        "data_type": "boolean",
                        "display_name": "Synthetic source action",
                    }
                ],
                "source_mappings": [
                    {
                        "identifier": "mapping.synthetic_hvac_action",
                        "logical_input_id": "custom.synthetic.cooling",
                        "physical_source_id": "synthetic.hvac_action",
                        "registered_input_id": "ede_input.synthetic_hvac_action",
                        "data_type": "boolean",
                        "measurement_boundary": "synthetic",
                        "semantically_verified": True,
                        "freshness_seconds": 30,
                        "recovery_observations": 1,
                        "categorical_mapping": {"cooling": "true", "idle": "false", "off": "false"},
                    }
                ],
            }
            old = datetime.now(UTC) - timedelta(seconds=1)
            hass.states.async_set(
                ENTITY,
                "cool",
                {"hvac_action": "cooling", "observed": old.isoformat(), "restored": True},
            )
            async with (
                aiohttp.ClientSession() as session,
                session.ws_connect(url + "/api/websocket") as ws,
            ):
                assert (await ws.receive_json())["type"] == "auth_required"
                await ws.send_json({"type": "auth", "access_token": token})
                assert (await ws.receive_json())["type"] == "auth_ok"
                serial = 0

                async def panel(op, **fields):
                    nonlocal serial
                    serial += 1
                    await ws.send_json(
                        {
                            "id": serial,
                            "type": "ede/panel",
                            "entry_id": entry.entry_id,
                            "operation": op,
                            **fields,
                        }
                    )
                    async with asyncio.timeout(35):
                        response = await ws.receive_json()
                    assert response["id"] == serial and response["success"], response
                    return response["result"]

                preview = await panel("preview", document=doc)
                assert OUTPUT in preview["entities"], preview
                await panel("activate", document=doc, confirmation=preview["confirmation"])
                await wait_for(
                    lambda: entry.state.value == "loaded" and hass.states.get(OUTPUT) is not None,
                    "typed configuration loaded",
                )
                assert hass.states.is_state(OUTPUT, "unavailable"), hass.states.get(OUTPUT)
                from custom_components.ede.runtime import runtime_for

                for raw, expected in [
                    ("cooling", "on"),
                    ("idle", "off"),
                    ("unknown", "unavailable"),
                    ("future", "unavailable"),
                    ("off", "off"),
                ]:
                    stamp = datetime.now(UTC) - timedelta(milliseconds=10)
                    hass.states.async_set(
                        ENTITY, "cool", {"hvac_action": raw, "observed": stamp.isoformat()}
                    )
                    await wait_for(
                        lambda expected=expected: hass.states.is_state(OUTPUT, expected),
                        f"native {raw} becomes {expected}",
                    )
                    runtime = runtime_for(entry)
                    observation = await runtime._job(
                        lambda runtime=runtime: runtime._monitor.result("custom.synthetic.cooling")
                    )
                    if expected in ("on", "off"):
                        assert observation.value is (expected == "on")
                        assert observation.observation.observed_at == stamp
                    else:
                        assert observation.value is None
                await hass.config_entries.async_reload(entry.entry_id)
                await wait_for(
                    lambda: entry.state.value == "loaded"
                    and hass.states.is_state(OUTPUT, "unavailable"),
                    "physical state not restamped on reload",
                )
                assert not hass.services.async_services().get("ede", {})
                print(
                    "VERIFIED typed native attribute, strict token handling, exact timestamp, "
                    "restored/reload withholding, no device service",
                    flush=True,
                )
        finally:
            await hass.async_stop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.addaudithook(loopback_only)
    asyncio.run(main(Path(sys.argv[1]).resolve()))
