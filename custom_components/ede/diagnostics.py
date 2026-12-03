"""Safe native diagnostics summary. Detailed redacted reports live in the admin panel."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .panel import diagnostics_summary


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> dict[str, object]:
    return await diagnostics_summary(config_entry)
