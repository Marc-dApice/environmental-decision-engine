"""Shared read-only EDE entity behavior and registry identity."""

from homeassistant.core import callback
from homeassistant.helpers.entity import Entity

from .core.contracts import ScalarValue
from .publication import PublicationDescriptor, PublishedState
from .runtime import Runtime


class PublishedEntity(Entity):
    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, runtime: Runtime, descriptor: PublicationDescriptor) -> None:
        self._runtime = runtime
        self._descriptor = descriptor
        self._attr_unique_id = descriptor.unique_id
        self._attr_name = descriptor.name
        self.entity_id = descriptor.suggested_entity_id
        self._state = self._projected()

    def _projected(self) -> PublishedState:
        return self._runtime.states.get(
            self._descriptor.unique_id,
            PublishedState(False, None, self._descriptor.ownership_attributes),
        )

    async def async_added_to_hass(self) -> None:
        self._runtime.listeners.add(self._update)
        self.async_on_remove(lambda: self._runtime.listeners.discard(self._update))
        self._state = self._projected()

    @callback
    def _update(self) -> None:
        state = self._projected()
        if self._state != state:
            self._state = state
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self._state.available

    @property
    def extra_state_attributes(self) -> dict[str, ScalarValue | None]:
        return dict(self._state.attributes)
