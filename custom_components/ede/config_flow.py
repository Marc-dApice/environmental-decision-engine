"""Native onboarding, reconfiguration and entity-picker-based quick mapping."""

from typing import Any

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from .core.contracts import DataType
from .core.errors import ContractError
from .core.incidents import Severity
from .mapping import add_source_mapping
from .panel import _preview, panel_path
from .runtime import (
    CONF_DOCUMENT,
    CONF_LOCAL_NOTIFICATIONS,
    CONF_MINIMUM_SEVERITY,
    CONF_PREVIOUS,
    CONF_SIGNATURES,
    DOMAIN,
    configuration,
    retained_publication,
)

_TITLE = "Environmental Decision Engine"
_TITLE_FORM = probatio.Schema({probatio.Optional("name", default=_TITLE): str})


class EDEConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 3

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None and (title := user_input["name"].strip()):
            return self.async_create_entry(
                title=title,
                data={},
                description=(
                    "EDE is ready. Open **EDE** in the Home Assistant sidebar to configure "
                    "logical inputs and backup sources. If the sidebar item is not visible, "
                    "refresh Home Assistant, then open **Settings → Devices & services → EDE → "
                    "Configure**."
                ),
            )
        return self.async_show_form(
            step_id="user",
            data_schema=_TITLE_FORM,
            errors={"base": "invalid_name"} if user_input is not None else None,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if user_input is not None and (title := user_input["name"].strip()):
            return self.async_update_reload_and_abort(entry, title=title)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=probatio.Schema({probatio.Required("name", default=entry.title): str}),
            errors={"base": "invalid_name"} if user_input is not None else None,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EDEOptionsFlow()


class EDEOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        registered = configuration(self.config_entry).registered_inputs is not None
        return self.async_show_menu(
            step_id="init",
            menu_options=["notifications"] if registered else ["mapping", "notifications"],
            description_placeholders={"panel_url": f"/{panel_path(self.config_entry.entry_id)}"},
        )

    async def async_step_notifications(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title="", data={**self.config_entry.options, **user_input}
            )
        return self.async_show_form(
            step_id="notifications",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_LOCAL_NOTIFICATIONS,
                        default=self.config_entry.options.get(CONF_LOCAL_NOTIFICATIONS, False),
                    ): selector.BooleanSelector(),
                    probatio.Required(
                        CONF_MINIMUM_SEVERITY,
                        default=self.config_entry.options.get(
                            CONF_MINIMUM_SEVERITY, Severity.WARNING.value
                        ),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=[item.value for item in Severity])
                    ),
                }
            ),
        )

    async def async_step_mapping(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        placeholders = {}
        current = configuration(self.config_entry)
        if current.registered_inputs is not None:
            return await self.async_step_init()
        if user_input is not None:
            try:
                candidate = add_source_mapping(self.hass, current.to_dict(), user_input)
                validated, _, _ = _preview(self.hass, self.config_entry, current, candidate)
            except (ContractError, ValueError) as err:
                errors["base"] = "invalid_mapping"
                placeholders["error"] = str(err)
            else:
                return self.async_create_entry(
                    title="",
                    data={
                        **self.config_entry.options,
                        CONF_DOCUMENT: validated.to_dict(),
                        CONF_PREVIOUS: current.to_dict(),
                        CONF_SIGNATURES: retained_publication(
                            self.hass, self.config_entry, validated
                        ),
                    },
                )
        return self.async_show_form(
            step_id="mapping",
            errors=errors,
            description_placeholders=placeholders,
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {
                        probatio.Required("logical_input"): selector.TextSelector(),
                        probatio.Optional("display_name"): selector.TextSelector(),
                        probatio.Required("entity"): selector.EntitySelector(),
                        probatio.Optional("entity_attribute"): selector.TextSelector(),
                        probatio.Optional("timestamp_attribute"): selector.TextSelector(),
                        probatio.Required(
                            "data_type", default=DataType.NUMBER.value
                        ): selector.SelectSelector(
                            selector.SelectSelectorConfig(options=[item.value for item in DataType])
                        ),
                        probatio.Optional("source_unit"): selector.TextSelector(),
                        probatio.Optional("unit"): selector.TextSelector(),
                        probatio.Optional("allowed_values"): selector.TextSelector(),
                        probatio.Required("measurement_scope"): selector.TextSelector(),
                        probatio.Required("priority", default=100): probatio.All(
                            int, probatio.Range(min=0)
                        ),
                        probatio.Required("freshness", default=300): probatio.All(
                            int, probatio.Range(min=1)
                        ),
                        probatio.Optional("cadence"): probatio.All(int, probatio.Range(min=1)),
                        probatio.Required("recovery", default=3): probatio.All(
                            int, probatio.Range(min=1)
                        ),
                        probatio.Required("verified", default=False): selector.BooleanSelector(),
                    }
                ),
                user_input,
            ),
        )
