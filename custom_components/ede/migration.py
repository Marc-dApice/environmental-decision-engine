"""Config-entry migrations that preserve EDE v1 public identities."""

from copy import deepcopy
from dataclasses import asdict
from typing import cast

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .compatibility import enrich_temperature_metadata
from .core.configuration import load_configuration
from .publication import describe_input
from .runtime import CONF_DOCUMENT, CONF_PREVIOUS, CONF_SIGNATURES


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate alpha.1 and initial alpha.2 entries to the corrected metadata contract."""
    if entry.version != 1:
        return False
    if entry.minor_version >= 3:
        return True
    options = deepcopy(dict(entry.options))
    changed: set[str] = set()
    document = options.get(CONF_DOCUMENT)
    if isinstance(document, dict):
        changed = enrich_temperature_metadata(cast(dict[str, object], document))
    previous = options.get(CONF_PREVIOUS)
    if isinstance(previous, dict):
        enrich_temperature_metadata(cast(dict[str, object], previous))
    if changed and isinstance(document, dict):
        signatures = cast(dict[str, object], options.setdefault(CONF_SIGNATURES, {}))
        configuration = load_configuration(document)
        for contract in configuration.logical_inputs:
            if contract.identifier not in changed:
                continue
            descriptor = describe_input(contract, entry.entry_id)
            if descriptor is not None:
                signatures[descriptor.unique_id] = asdict(descriptor.signature)
    hass.config_entries.async_update_entry(entry, options=options, minor_version=3)
    return True
