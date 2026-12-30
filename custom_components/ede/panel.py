"""Admin-only status and staged configuration for the packaged panel."""

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

import probatio
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_get_integration

from . import EDE_VERSION
from .core.configuration import EDEConfiguration, load_configuration, shadow_rule_document
from .core.errors import ContractError
from .core.identifiers import validate_dotted_identifier
from .core.registered_inputs import register_legacy_inputs
from .mapping import (
    add_source_mapping,
    map_registered_input,
    numeric_source_options,
    register_numeric_input,
)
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
from .synthetic_lab import SyntheticLab
from .version_info import dashboard_versions

_ASSET = f"/ede-assets/{EDE_VERSION}/ede-panel.js"
_LIMIT = 256_000
_DATA = "ede_panel_setup"
_RETAIN_PANELS = "ede_panels_during_activation"
_LAB_MARKER = ".ede-enable-synthetic-sandbox-lab"
_LAB = "ede_synthetic_sandbox_lab"


def panel_path(entry_id: str) -> str:
    return f"ede-{entry_id.lower()}"


async def register_panel(hass: HomeAssistant, entry_id: str) -> None:
    setup_lock = hass.data.setdefault(_DATA, asyncio.Lock())
    async with setup_lock:
        if not hass.data.get("ede_panel_registered"):
            if await hass.async_add_executor_job(Path(hass.config.path(_LAB_MARKER)).is_file):
                hass.data[_LAB] = SyntheticLab()
            await hass.http.async_register_static_paths(
                [
                    StaticPathConfig(
                        _ASSET, str(Path(__file__).parent / "frontend" / "ede-panel.js"), False
                    )
                ]
            )
            websocket_api.async_register_command(hass, websocket_panel)
            hass.data["ede_panel_registered"] = True
    if _retained_panel(hass, entry_id):
        return
    integration = await async_get_integration(hass, DOMAIN)
    versions = dashboard_versions(integration.manifest.get("version"))
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=panel_path(entry_id),
        webcomponent_name="ede-monitoring-panel",
        sidebar_title="EDE",
        sidebar_icon="mdi:chart-timeline-variant",
        module_url=_ASSET,
        config={"entry_id": entry_id, "versions": versions},
        require_admin=True,
    )


def _retained_panel(hass: HomeAssistant, entry_id: str) -> bool:
    return entry_id in hass.data.get(_RETAIN_PANELS, ()) and frontend.async_panel_exists(
        hass, panel_path(entry_id)
    )


@callback
def unregister_panel(hass: HomeAssistant, entry_id: str) -> None:
    if not _retained_panel(hass, entry_id):
        frontend.async_remove_panel(hass, panel_path(entry_id))


@contextmanager
def _hold_panel_for_activation(hass: HomeAssistant, entry: ConfigEntry) -> Iterator[None]:
    """Keep HA from routing away when a configuration save reloads EDE."""
    retained: set[str] = hass.data.setdefault(_RETAIN_PANELS, set())
    retained.add(entry.entry_id)
    try:
        yield
    finally:
        retained.discard(entry.entry_id)
        if entry.state is not ConfigEntryState.LOADED:
            frontend.async_remove_panel(hass, panel_path(entry.entry_id), warn_if_unknown=False)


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
    if (
        current.registered_inputs is not None
        and isinstance(value, dict)
        and "registered_inputs" not in value
    ):
        if not restoring:
            raise ValueError("This configuration requires registered input references.")
        value = register_legacy_inputs(value)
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


async def _activate(
    hass: HomeAssistant, entry: ConfigEntry, document: EDEConfiguration, *, restoring: bool
) -> None:
    options = dict(entry.options)
    previous = runtime_for(entry).document.to_dict()
    signatures = retained_publication(hass, entry, document)
    reserved = [] if restoring else _reserve_new_outputs(hass, entry, document)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **options,
            CONF_DOCUMENT: document.to_dict(),
            CONF_PREVIOUS: previous,
            CONF_SIGNATURES: signatures,
        },
    )
    with _hold_panel_for_activation(hass, entry):
        if await hass.config_entries.async_reload(entry.entry_id):
            return
        hass.config_entries.async_update_entry(entry, options=options)
        for entity_id in reserved:
            er.async_get(hass).async_remove(entity_id)
        recovered = await hass.config_entries.async_reload(entry.entry_id)
    raise ValueError(
        "Activation failed; "
        + (
            "previous configuration restored"
            if recovered
            else "review Home Assistant integration logs"
        )
    )


def _reserve_new_outputs(
    hass: HomeAssistant, entry: ConfigEntry, document: EDEConfiguration
) -> list[str]:
    current_ids = {item.identifier for item in runtime_for(entry).document.logical_inputs}
    explicit_ids = {
        item.identifier: item.publication.suggested_entity_id
        for item in document.logical_inputs
        if item.identifier not in current_ids and item.publication.suggested_entity_id
    }
    registry = er.async_get(hass)
    reserved: list[str] = []
    try:
        for desc in describe_configuration(hass, entry, document):
            target = explicit_ids.get(desc.logical_input)
            if desc.owner.value != "source_manager" or not target:
                continue
            domain, object_id = target.split(".", 1)
            existing = registry.async_get_entity_id(domain, DOMAIN, desc.unique_id)
            if existing == target:
                continue
            if existing or registry.async_get_available_entity_id(domain, object_id) != target:
                raise ValueError("The previewed entity ID is no longer available. Preview again.")
            record = registry.async_get_or_create(
                domain, DOMAIN, desc.unique_id, suggested_object_id=object_id, config_entry=entry
            )
            reserved.append(record.entity_id)
            if record.entity_id != target:
                raise ValueError("The previewed entity ID is no longer available. Preview again.")
    except Exception:
        for entity_id in reserved:
            registry.async_remove(entity_id)
        raise
    return reserved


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
                "preview_shadow_rule",
                "save_shadow_rule",
                "preview_source",
                "preview_add_source",
                "preview_add_input",
                "preview_register_input",
                "preview_map_registered",
                "diagnostic",
                "acknowledge",
                "simulate",
                "simulation_status",
                "synthetic_lab",
                "cancel_simulation",
                "pause_source",
                "connections",
            )
        ),
        probatio.Optional("document"): dict,
        probatio.Optional("connection_action"): str,
        probatio.Optional("connection_data"): dict,
        probatio.Optional("rule"): dict,
        probatio.Optional("edit_rule_id"): str,
        probatio.Optional("base_revision"): str,
        probatio.Optional("confirmation"): str,
        probatio.Optional("identifier"): str,
        probatio.Optional("human"): bool,
        probatio.Optional("include_history"): bool,
        probatio.Optional("fault"): str,
        probatio.Optional("lab_action"): str,
        probatio.Optional("seconds"): int,
        probatio.Optional("paused"): bool,
        probatio.Optional("logical_input"): str,
        probatio.Optional("display_name"): str,
        probatio.Optional("unit"): str,
        probatio.Optional("backup"): str,
        probatio.Optional("registered_input_id"): str,
        probatio.Optional("new_mapping"): bool,
        probatio.Optional("backup_entity_attribute"): str,
        probatio.Optional("entity"): str,
        probatio.Optional("entity_attribute"): str,
        probatio.Optional("timestamp_attribute"): str,
        probatio.Optional("source_unit"): str,
        probatio.Optional("measurement_scope"): str,
        probatio.Optional("measurement_semantics"): str,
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
            result = await runtime.status(include_history=msg.get("include_history", True))
        elif operation == "connections":
            action = msg.get("connection_action", "status")
            data = msg.get("connection_data", {})
            # Pairing credential and certificate errors have a deliberately generic result.
            # Runtime reloading is serialized against other configuration edits.
            async with runtime.configuration_lock:
                if entry.runtime_data is not runtime:
                    raise ValueError("Configuration changed; refresh Connections")
                try:
                    result = await runtime.connections.command(action, data)
                    if action == "accept":
                        row = cast(dict[str, Any], result)
                        current = runtime.document
                        draft = register_legacy_inputs(current.to_dict())
                        rows = cast(list[dict[str, Any]], draft["registered_inputs"])
                        draft["registered_inputs"] = [
                            item for item in rows if item["identifier"] != row["identifier"]
                        ] + [row]
                        try:
                            candidate, _, _ = _preview(hass, entry, current, draft)
                            await _activate(hass, entry, candidate, restoring=False)
                        except Exception:
                            active = runtime_for(entry)
                            await active.connections.command("reject", data)
                            raise
                        result = {"registered_input_id": row["identifier"]}
                except (OSError, PermissionError, TypeError, KeyError) as err:
                    raise ValueError(
                        "Connection operation unavailable; review configuration"
                    ) from err
        elif operation == "export":
            result = {
                "document": register_legacy_inputs(runtime.document.to_dict()),
                "can_restore": CONF_PREVIOUS in entry.options,
            }
        elif operation in ("preview_shadow_rule", "save_shadow_rule"):
            async with runtime.configuration_lock:
                current = runtime.document
                if (
                    entry.runtime_data is not runtime
                    or msg.get("base_revision") != current.revision
                    or configuration(entry).revision != current.revision
                ):
                    raise ValueError("Configuration changed. Refresh and preview your draft again.")
                rule = msg.get("rule")
                if not isinstance(rule, dict):
                    raise ValueError("Provide a shadow rule to preview or save.")
                rule_document = shadow_rule_document(
                    current, rule, edit_rule_id=msg.get("edit_rule_id")
                )
                candidate, token, _ = _preview(hass, entry, current, rule_document)
                if operation == "save_shadow_rule":
                    if msg.get("confirmation") != token:
                        raise ValueError("Preview this exact rule before saving.")
                    await _activate(hass, entry, candidate, restoring=False)
                    result = {"revision": candidate.revision}
                else:
                    edited = next(item for item in candidate.rules if item.identifier == rule["id"])
                    decision = await runtime.preview_shadow_rule(
                        edited, candidate.revision, candidate.rules
                    )
                    result = {
                        "base_revision": current.revision,
                        "confirmation": token,
                        "decision": decision,
                    }
        elif operation == "diagnostic":
            result = await runtime.diagnostic(msg["identifier"], human=msg.get("human", False))
        elif operation == "acknowledge":
            result = await runtime.acknowledge(msg["identifier"])
        elif operation == "pause_source":
            await runtime.pause_source(msg["identifier"], msg["paused"])
            result = None
        elif operation == "synthetic_lab":
            lab = hass.data.get(_LAB)
            if not isinstance(lab, SyntheticLab):
                raise ValueError("The synthetic lab is disabled")
            result = lab.apply(msg.get("lab_action", "status"), msg.get("identifier", ""))
        elif operation in ("simulate", "simulation_status", "cancel_simulation"):
            result = await runtime.simulation(
                operation,
                target=msg.get("identifier", ""),
                fault=msg.get("fault", ""),
                seconds=msg.get("seconds", 0),
            )
            result["synthetic_lab_enabled"] = isinstance(hass.data.get(_LAB), SyntheticLab)
        elif operation == "preview_source":
            document, _, _ = _preview(hass, entry, runtime.document, msg["document"])
            result = runtime.preview(document, msg["identifier"])
        elif operation == "preview_register_input":
            addition = register_numeric_input(
                hass,
                runtime.document.to_dict(),
                msg["entity"],
                msg.get("entity_attribute"),
                msg["display_name"],
                source_unit_override=msg.get("source_unit"),
            )
            candidate, _, details = _preview(hass, entry, runtime.document, addition)
            result = {"document": candidate.to_dict(), "details": details}
        elif operation == "preview_map_registered":
            creating = msg.get("new_mapping", False)
            identifier = msg["logical_input"].strip()
            if "." not in identifier:
                identifier = f"custom.{identifier}"
            if creating and not identifier.startswith("custom."):
                raise ValueError(
                    "Use an Output ID without a prefix; ede_input. is for source registrations."
                )
            validate_dotted_identifier(identifier)
            if creating and any(
                item.identifier == identifier for item in runtime.document.logical_inputs
            ):
                raise ValueError("That mapped input already exists.")
            if not msg["verified"]:
                raise ValueError("Confirm the source measures the specified input.")
            addition = map_registered_input(
                hass,
                runtime.document.to_dict(),
                msg["registered_input_id"],
                {
                    "logical_input": identifier,
                    "display_name": msg.get("display_name"),
                    "data_type": "number" if creating else None,
                    "unit": msg.get("unit"),
                    "source_unit": msg.get("source_unit"),
                    "measurement_scope": msg["measurement_scope"],
                    "measurement_semantics": msg.get("measurement_semantics"),
                    "priority": msg["priority"],
                    "freshness": msg["freshness"],
                    "cadence": msg.get("cadence"),
                    "recovery": msg["recovery"],
                    "verified": True,
                },
                existing_only=not creating,
            )
            if creating:
                new_input = cast(list[dict[str, Any]], addition["logical_inputs"])[-1]
                publication: dict[str, Any] = new_input.setdefault("publication", {})
                reserved_ids = {
                    desc.suggested_entity_id
                    for desc in describe_configuration(hass, entry, runtime.document)
                }
                readable = identifier.removeprefix("custom.").replace(".", "_")
                registry = er.async_get(hass)
                platform = "binary_sensor" if new_input["data_type"] == "boolean" else "sensor"
                publication["suggested_entity_id"] = registry.async_get_available_entity_id(
                    platform, f"ede_sm_{readable}", reserved_entity_ids=reserved_ids
                )
            candidate, _, details = _preview(hass, entry, runtime.document, addition)
            result = {"document": candidate.to_dict(), "details": details}
        elif operation == "preview_add_input":
            if runtime.document.registered_inputs is not None:
                raise ValueError("Register sources in Inputs, then open Input mappings.")
            identifier = msg["logical_input"].strip()
            if "." not in identifier:
                identifier = f"custom.{identifier}"
            validate_dotted_identifier(identifier)
            if any(item.identifier == identifier for item in runtime.document.logical_inputs):
                raise ValueError("That logical input already exists. Edit it from Inputs.")
            if not msg["verified"]:
                raise ValueError("Confirm that the sources measure the specified input.")
            registry = er.async_get(hass)
            primary_options = numeric_source_options(
                hass, msg["entity"], msg.get("entity_attribute")
            )
            data = {
                "logical_input": identifier,
                "display_name": msg["display_name"],
                "data_type": "number",
                "unit": msg.get("unit"),
                "measurement_scope": msg["measurement_scope"],
                "entity": msg["entity"],
                "priority": 10,
                "freshness": msg["freshness"],
                "recovery": 3,
                "verified": True,
            }
            addition = add_source_mapping(
                hass, runtime.document.to_dict(), {**data, **primary_options}
            )
            if backup := msg.get("backup"):
                backup_options = numeric_source_options(
                    hass, backup, msg.get("backup_entity_attribute")
                )
                addition = add_source_mapping(
                    hass,
                    addition,
                    {**data, "entity": backup, "priority": 100, **backup_options},
                    existing_only=True,
                )
            # Store the allocated suggestion only on inputs created through this flow.
            # Existing inputs keep their original descriptor and registry identity.
            new_input = cast(list[dict[str, Any]], addition["logical_inputs"])[-1]
            legacy_publication: dict[str, Any] = new_input.setdefault("publication", {})
            reserved_ids = {
                desc.suggested_entity_id
                for desc in describe_configuration(hass, entry, runtime.document)
            }
            readable = identifier.removeprefix("custom.").replace(".", "_")
            legacy_publication["suggested_entity_id"] = registry.async_get_available_entity_id(
                "sensor", f"ede_sm_{readable}", reserved_entity_ids=reserved_ids
            )
            candidate, _, details = _preview(hass, entry, runtime.document, addition)
            result = {"document": candidate.to_dict(), "details": details}
        elif operation == "preview_add_source":
            if runtime.document.registered_inputs is not None:
                raise ValueError("Register sources in Inputs, then open Input mappings.")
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
            if (
                operation == "preview"
                and msg.get("base_revision") is not None
                and (msg["base_revision"] != runtime.document.revision)
            ):
                raise ValueError("Configuration changed. Refresh and preview again.")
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
                    await _activate(hass, entry, candidate, restoring=restoring)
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
    status = await runtime_for(entry).status(include_history=False)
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
