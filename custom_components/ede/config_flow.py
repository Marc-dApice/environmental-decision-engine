"""Native onboarding, reconfiguration and entity-picker-based quick mapping."""

from typing import Any, cast

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .core.contracts import DataType
from .core.errors import ContractError
from .core.incidents import Severity
from .panel import _preview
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

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None and (title := user_input["name"].strip()):
            return self.async_create_entry(title=title, data={})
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
        return self.async_show_menu(step_id="init", menu_options=["mapping", "notifications"])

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
        if user_input is not None:
            try:
                candidate = self._map_entity(user_input)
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

    def _map_entity(self, data: dict[str, Any]) -> dict[str, object]:
        entry = self.config_entry
        document = configuration(entry).to_dict()
        inputs = cast(list[dict[str, object]], document["logical_inputs"])
        sources = cast(list[dict[str, object]], document["source_mappings"])
        identifier = data["logical_input"].strip()
        if "." not in identifier:
            identifier = f"custom.{identifier}"
        entity_id = data["entity"]
        registered = er.async_get(self.hass).async_get(entity_id)
        selected = next((item for item in inputs if item["identifier"] == identifier), None)
        if selected is None:
            inputs.append(
                {
                    "identifier": identifier,
                    "display_name": (data.get("display_name") or identifier).strip(),
                    "domain": "custom",
                    "data_type": data["data_type"],
                    "unit": data.get("unit"),
                    "measurement_semantics": identifier,
                    "measurement_scope": data["measurement_scope"].strip(),
                    "allowed_values": [
                        item.strip()
                        for item in data.get("allowed_values", "").split(",")
                        if item.strip()
                    ],
                }
            )
        role, object_id = entity_id.split(".", 1)
        provider = f"{role}.entity_{object_id}"
        sources.append(
            {
                "identifier": f"{identifier}.{provider}",
                "logical_input_id": identifier,
                "physical_source_id": provider,
                "integration_domain": registered.platform if registered else role,
                "entity_id": entity_id,
                "registry_id": registered.id if registered else None,
                "entity_attribute": data.get("entity_attribute"),
                "timestamp_attribute": data.get("timestamp_attribute"),
                "data_type": data["data_type"],
                "source_unit": data.get("source_unit"),
                "measurement_boundary": data["measurement_scope"].strip(),
                "priority": data["priority"],
                "freshness_seconds": data["freshness"],
                "expected_update_interval_seconds": data.get("cadence"),
                "recovery_observations": data["recovery"],
                "semantically_verified": data["verified"],
            }
        )
        return document
