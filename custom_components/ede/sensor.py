"""Resolved inputs and assurance sensors."""

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PublishedEntity
from .publication import EntityPlatform, PublicationDescriptor
from .runtime import EDEEntry, Runtime


class EDESensor(PublishedEntity, SensorEntity):
    def __init__(self, runtime: Runtime, descriptor: PublicationDescriptor) -> None:
        super().__init__(runtime, descriptor)
        signature = descriptor.signature
        if signature.device_class:
            self._attr_device_class = SensorDeviceClass(signature.device_class)
        if signature.state_class:
            self._attr_state_class = SensorStateClass(signature.state_class)
        self._attr_native_unit_of_measurement = signature.unit
        if signature.options:
            self._attr_options = list(signature.options)
        self._attr_suggested_display_precision = descriptor.suggested_display_precision

    @property
    def native_value(self) -> str | int | float | datetime | None:
        value = self._state.value
        return None if isinstance(value, bool) else value


async def async_setup_entry(
    hass: HomeAssistant, entry: EDEEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        EDESensor(runtime, desc)
        for desc in runtime.descriptors
        if desc.platform is EntityPlatform.SENSOR
    )
