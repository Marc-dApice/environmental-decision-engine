"""Environmental Decision Engine integration and portable engine."""

from typing import TYPE_CHECKING

from .core.version import CORE_CONTRACT_VERSION, EDE_VERSION

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .runtime import EDEEntry

__all__ = ["CORE_CONTRACT_VERSION", "EDE_VERSION"]


async def async_setup_entry(hass: HomeAssistant, entry: EDEEntry) -> bool:
    from .integration import async_setup_entry as setup

    return await setup(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: EDEEntry) -> bool:
    from .integration import async_unload_entry as unload

    return await unload(hass, entry)


async def async_migrate_entry(hass: HomeAssistant, entry: EDEEntry) -> bool:
    from .migration import async_migrate_entry as migrate

    return await migrate(hass, entry)
