"""Admin-only status and staged configuration for the packaged panel."""

import asyncio
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

import probatio
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from . import EDE_VERSION
from .core.configuration import EDEConfiguration, load_configuration
from .core.errors import ContractError
from .mapping import add_source_mapping
from .runtime import (
    CONF_DOCUMENT,
    CONF_LOCAL_NOTIFICATIONS,
    CONF_PREVIOUS,
    CONF_SIGNATURES,
    DOMAIN,
    configuration,
    describe_configuration,
    retained_publication,
    runtime_for,
)

_ASSET = f"/ede-assets/{EDE_VERSION}/ede-panel.js"
_LIMIT = 256_000
_DATA = "ede_panel_setup"


def panel_path(entry_id: str) -> str:
    return f"ede-{entry_id.lower()}"


async def register_panel(hass: HomeAssistant, entry_id: str) -> None:
    setup_lock = hass.data.setdefault(_DATA, asyncio.Lock())
    async with setup_lock:
        if not hass.data.get("ede_panel_registered"):
            await hass.http.async_register_static_paths(
                [
                    StaticPathConfig(
                        _ASSET, str(Path(__file__).parent / "frontend" / "ede-panel.js"), False
                    )
                ]
            )
            websocket_api.async_register_command(hass, websocket_panel)
            hass.data["ede_panel_registered"] = True
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=panel_path(entry_id),
        webcomponent_name="ede-monitoring-panel",
        sidebar_title="EDE",
        sidebar_icon="mdi:chart-timeline-variant",
        module_url=_ASSET,
        config={"entry_id": entry_id},
        require_admin=True,
    )


@callback
def unregister_panel(hass: HomeAssistant, entry_id: str) -> None:
    frontend.async_remove_panel(hass, panel_path(entry_id))


def _preview(
    hass: HomeAssistant,
    entry: ConfigEntry,
    current: EDEConfiguration,
    value: object,
    *,
    restoring: bool = False,
) -> tuple[EDEConfiguration, str, dict[str, object]]:
    raw = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))
    if len(raw) > _LIMIT:
        raise ValueError("Configuration exceeds the size limit")
    candidate = load_configuration(value, previous=current)
    if not restoring:
        contents = candidate.to_dict()
        contents.pop("revision")
        revision = sha256(json.dumps(contents, sort_keys=True).encode()).hexdigest()[:16]
        candidate = replace(candidate, revision=revision)
    descriptors = describe_configuration(hass, entry, candidate)
    canonical = json.dumps(
        candidate.to_dict(), allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    digest = sha256((current.revision + canonical).encode()).hexdigest()
    before = {item.identifier for item in current.logical_inputs}
    after = {item.identifier for item in candidate.logical_inputs}
    details: dict[str, object] = {
        "revision": candidate.revision,
        "added": sorted(after - before),
        "removed": sorted(before - after),
        "inputs": len(after),
        "sources": len(candidate.source_mappings),
        "entities": [item.suggested_entity_id for item in descriptors],
        "entity_changes": [
            {
                "logical_input": item.logical_input,
                "name": item.name,
                "entity_id": actual or item.suggested_entity_id,
                "change": "existing" if actual else "new",
            }
            for item in descriptors
            if item.owner.value == "source_manager"
            for actual in (
                er.async_get(hass).async_get_entity_id(item.platform.value, DOMAIN, item.unique_id),
            )
        ],
        "confirmation": digest,
    }
    return candidate, digest, details


async def _activate(hass: HomeAssistant, entry: ConfigEntry, document: EDEConfiguration) -> None:
    options = dict(entry.options)
    previous = runtime_for(entry).document.to_dict()
    signatures = retained_publication(hass, entry, document)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **options,
            CONF_DOCUMENT: document.to_dict(),
            CONF_PREVIOUS: previous,
            CONF_SIGNATURES: signatures,
        },
    )
    if await hass.config_entries.async_reload(entry.entry_id):
        return
    hass.config_entries.async_update_entry(entry, options=options)
    recovered = await hass.config_entries.async_reload(entry.entry_id)
    raise ValueError(
        "Activation failed; "
        + (
            "previous configuration restored"
            if recovered
            else "review Home Assistant integration logs"
        )
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): "ede/panel",
        probatio.Required("entry_id"): str,
        probatio.Required("operation"): probatio.In(
            (
                "status",
                "export",
                "preview",
                "activate",
                "previous",
                "restore",
                "preview_source",
                "preview_add_source",
                "diagnostic",
                "acknowledge",
                "simulate",
                "simulation_status",
                "cancel_simulation",
                "pause_source",
            )
        ),
        probatio.Optional("document"): dict,
        probatio.Optional("confirmation"): str,
        probatio.Optional("identifier"): str,
        probatio.Optional("human"): bool,
        probatio.Optional("fault"): str,
        probatio.Optional("seconds"): int,
        probatio.Optional("paused"): bool,
        probatio.Optional("logical_input"): str,
        probatio.Optional("entity"): str,
        probatio.Optional("entity_attribute"): str,
        probatio.Optional("timestamp_attribute"): str,
        probatio.Optional("source_unit"): str,
        probatio.Optional("measurement_scope"): str,
        probatio.Optional("priority"): int,
        probatio.Optional("freshness"): int,
        probatio.Optional("cadence"): int,
        probatio.Optional("recovery"): int,
        probatio.Optional("verified"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_panel(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        connection.send_error(msg["id"], "not_loaded", "EDE instance is unavailable")
        return
    runtime = runtime_for(entry)
    operation = msg["operation"]
    result: object
    try:
        if operation == "status":
            result = await runtime.status()
        elif operation == "export":
            result = {
                "document": runtime.document.to_dict(),
                "can_restore": CONF_PREVIOUS in entry.options,
            }
        elif operation == "diagnostic":
            result = await runtime.diagnostic(msg["identifier"], human=msg.get("human", False))
        elif operation == "acknowledge":
            result = await runtime.acknowledge(msg["identifier"])
        elif operation == "pause_source":
            await runtime.pause_source(msg["identifier"], msg["paused"])
            result = None
        elif operation in ("simulate", "simulation_status", "cancel_simulation"):
            result = await runtime.simulation(
                operation,
                target=msg.get("identifier", ""),
                fault=msg.get("fault", ""),
                seconds=msg.get("seconds", 0),
            )
        elif operation == "preview_source":
            document, _, _ = _preview(hass, entry, runtime.document, msg["document"])
            result = runtime.preview(document, msg["identifier"])
        elif operation == "preview_add_source":
            addition = add_source_mapping(
                hass,
                runtime.document.to_dict(),
                {
                    "logical_input": msg["logical_input"],
                    "entity": msg["entity"],
                    "entity_attribute": msg.get("entity_attribute"),
                    "timestamp_attribute": msg.get("timestamp_attribute"),
                    "source_unit": msg.get("source_unit"),
                    "measurement_scope": msg["measurement_scope"],
                    "priority": msg["priority"],
                    "freshness": msg["freshness"],
                    "cadence": msg.get("cadence"),
                    "recovery": msg["recovery"],
                    "verified": msg["verified"],
                },
                existing_only=True,
            )
            candidate, _, details = _preview(hass, entry, runtime.document, addition)
            result = {"document": candidate.to_dict(), "details": details}
        else:
            restoring = operation in ("previous", "restore")
            value = entry.options.get(CONF_PREVIOUS) if restoring else msg.get("document")
            candidate, token, result = _preview(
                hass, entry, runtime.document, value, restoring=restoring
            )
            if operation in ("activate", "restore"):
                async with runtime.configuration_lock:
                    if (
                        msg.get("confirmation") != token
                        or entry.runtime_data is not runtime
                        or configuration(entry).revision != runtime.document.revision
                    ):
                        raise ValueError("Preview the configuration again before activating")
                    await _activate(hass, entry, candidate)
    except (ContractError, ValueError, KeyError, StopIteration, RecursionError) as err:
        message = (
            str(err)
            if isinstance(err, ContractError | ValueError)
            else "Requested item is unavailable"
        )
        connection.send_error(msg["id"], "invalid_request", message)
        return
    connection.send_result(msg["id"], result)


async def diagnostics_summary(entry: ConfigEntry) -> dict[str, object]:
    status = await runtime_for(entry).status()
    summary = {
        "version": EDE_VERSION,
        "revision": status.get("revision"),
        "error": status.get("error"),
        "configured_source_count": len(runtime_for(entry).document.source_mappings),
        "configured_input_count": len(runtime_for(entry).document.logical_inputs),
        "local_notifications": bool(entry.options.get(CONF_LOCAL_NOTIFICATIONS)),
        "rule_context": "unavailable_until_rule_manager",
    }
    return async_redact_data(summary, set())
