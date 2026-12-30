"""Versioned read-only API for separately installed, trusted local integrations.

This is not a remote endpoint or an authorization mechanism for untrusted code.
A local application's saved owner-reviewed configuration chooses the exact EDE
entry, revision and logical input identifiers. No observation injection or
actuator service is provided by this interface.
"""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .consumer_contract import CONSUMER_API_VERSION, ConsumerSnapshot
from .runtime import DOMAIN, runtime_for

__all__ = ["CONSUMER_API_VERSION", "ConsumerSnapshot", "async_read_snapshot"]


async def async_read_snapshot(
    hass: HomeAssistant,
    *,
    entry_id: str,
    expected_revision: str,
    logical_inputs: tuple[str, ...],
) -> ConsumerSnapshot:
    """Read one bounded coherent snapshot from the exact, loaded instance."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise ValueError("EDE instance unavailable")
    return await runtime_for(entry).consumer_snapshot(expected_revision, logical_inputs)
