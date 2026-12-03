"""Resolved boolean inputs and incident attention status."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PublishedEntity
from .publication import EntityPlatform, PublicationDescriptor
from .runtime import EDEEntry, Runtime


class EDEBinarySensor(PublishedEntity, BinarySensorEntity):
    def __init__(self, runtime: Runtime, descriptor: PublicationDescriptor) -> None:
        super().__init__(runtime, descriptor)
        if device_class := descriptor.signature.device_class:
            self._attr_device_class = BinarySensorDeviceClass(device_class)

    @property
    def is_on(self) -> bool | None:
        value = self._state.value
        return value if isinstance(value, bool) else None


async def async_setup_entry(
    hass: HomeAssistant, entry: EDEEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        EDEBinarySensor(runtime, desc)
        for desc in runtime.descriptors
        if desc.platform is EntityPlatform.BINARY_SENSOR
    )
