"""Panel route retention is limited to the editor's configuration reload."""

from typing import cast
from unittest.mock import Mock, patch

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.ede.panel import _hold_panel_for_activation, panel_path, unregister_panel


def test_deliberate_unload_removes_the_panel_but_activation_reload_does_not() -> None:
    hass = cast(HomeAssistant, Mock(data={}))
    entry = cast(ConfigEntry, Mock(entry_id="synthetic", state=ConfigEntryState.LOADED))
    with (
        patch("custom_components.ede.panel.frontend.async_panel_exists", return_value=True),
        patch("custom_components.ede.panel.frontend.async_remove_panel") as remove,
    ):
        with _hold_panel_for_activation(hass, entry):
            unregister_panel(hass, entry.entry_id)
            remove.assert_not_called()
        remove.assert_not_called()
        unregister_panel(hass, entry.entry_id)
        remove.assert_called_once_with(hass, panel_path(entry.entry_id))


def test_unrecoverable_activation_removes_the_retained_panel() -> None:
    hass = cast(HomeAssistant, Mock(data={}))
    entry = cast(ConfigEntry, Mock(entry_id="synthetic", state=ConfigEntryState.SETUP_ERROR))
    with patch("custom_components.ede.panel.frontend.async_remove_panel") as remove:
        with _hold_panel_for_activation(hass, entry):
            remove.assert_not_called()
        remove.assert_called_once_with(hass, panel_path(entry.entry_id), warn_if_unknown=False)
