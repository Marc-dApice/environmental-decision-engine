"""Owner-approved local display provider registration. No remote injection or device control."""

from collections.abc import Callable, Mapping
from typing import cast

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

API_VERSION = 1
_REGISTRY = "ede_display_provider_registry_v1"
DisplayProvider = Callable[[], tuple[Mapping[str, object], ...]]


@callback
def async_register_display_provider(
    hass: HomeAssistant, *, provider_entry_id: str, snapshot: DisplayProvider
) -> Callable[[], None]:
    """Register from a trusted, already-loaded local integration; not an export grant."""
    entry = hass.config_entries.async_get_entry(provider_entry_id)
    if (
        entry is None
        or entry.state is not ConfigEntryState.LOADED
        or entry.domain == "ede"
        or not callable(snapshot)
    ):
        raise ValueError("Display provider must be a loaded separate config entry")
    registry = cast(dict[str, DisplayProvider], hass.data.setdefault(_REGISTRY, {}))
    if provider_entry_id in registry:
        raise ValueError("Provider already registered")
    registry[provider_entry_id] = snapshot

    @callback
    def unregister() -> None:
        if registry.get(provider_entry_id) is snapshot:
            registry.pop(provider_entry_id, None)

    return unregister


@callback
def provider_snapshot(
    hass: HomeAssistant, provider_entry_id: str
) -> tuple[Mapping[str, object], ...]:
    entry = hass.config_entries.async_get_entry(provider_entry_id)
    if entry is None or entry.state is not ConfigEntryState.LOADED:
        return ()
    snapshot = cast(dict[str, DisplayProvider], hass.data.get(_REGISTRY, {})).get(provider_entry_id)
    if snapshot is None:
        return ()
    try:
        result = snapshot()
        if (
            not isinstance(result, tuple)
            or len(result) > 32
            or not all(isinstance(x, Mapping) for x in result)
        ):
            return ()
        return result
    except Exception:
        # Optional provider must never break raw peer service or expose private data.
        return ()


@callback
def provider_registered(hass: HomeAssistant, provider_entry_id: str) -> bool:
    entry = hass.config_entries.async_get_entry(provider_entry_id)
    return (
        entry is not None
        and entry.state is ConfigEntryState.LOADED
        and provider_entry_id in cast(dict[str, DisplayProvider], hass.data.get(_REGISTRY, {}))
    )
