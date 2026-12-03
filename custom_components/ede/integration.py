"""Config entry setup and shutdown for the observation-only integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError

from .core.errors import ContractError
from .core.history import HistoryError
from .panel import register_panel, unregister_panel
from .runtime import EDEEntry, Runtime, configuration

PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)


async def async_setup_entry(hass: HomeAssistant, entry: EDEEntry) -> bool:
    runtime = None
    registered = False
    forwarded = False
    try:
        runtime = Runtime(hass, entry, configuration(entry))
        entry.runtime_data = runtime
        await runtime.start()
        await register_panel(hass, entry.entry_id)
        registered = True
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        forwarded = True
    except (ContractError, HistoryError, OSError, ValueError) as err:
        raise ConfigEntryError(str(err)) from err
    finally:
        if not forwarded:
            if registered:
                unregister_panel(hass, entry.entry_id)
            if runtime is not None:
                await runtime.close()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EDEEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    unregister_panel(hass, entry.entry_id)
    await entry.runtime_data.close()
    return True
