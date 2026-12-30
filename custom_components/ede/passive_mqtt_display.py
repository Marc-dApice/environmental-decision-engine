"""Opt-in passive exact MQTT state subscriptions, no publishes or control outputs."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite
from re import fullmatch
from time import monotonic, time
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .core.connections import LocalReading
from .core.contracts import DataType
from .core.errors import ContractError
from .core.peer_display import MAX_DISPLAY, DisplayReading, valid_value


@dataclass(frozen=True, slots=True)
class Binding:
    input_id: str
    registry_id: str
    spec_revision: str
    topic: str
    kind: str

    @classmethod
    def from_config(cls, row: object) -> Binding:
        if (
            not isinstance(row, dict)
            or set(row) != {"input_id", "registry_id", "spec_revision", "topic", "kind"}
            or not all(isinstance(value, str) and value for value in row.values())
        ):
            raise ContractError("explicit display binding required")
        binding = cls(**row)
        # Exact topic; no wildcard, system topics, commands or invalid unicode.
        topic = binding.topic
        if (
            len(topic) > 256
            or any(c in topic for c in ("+", "#", "\0"))
            or topic.startswith("$")
            or topic.endswith("/set")
            or binding.kind not in {"position", "zone", "mode", "action"}
        ):
            raise ContractError("invalid passive state topic")
        suffix = {
            "zone": r"zone[1-8]",
            "position": r"zone[1-8]/position",
            "mode": "mode",
            "action": "compressor",
        }[binding.kind]
        if not fullmatch(r"[A-Za-z0-9_-]+/" + suffix, topic):
            raise ContractError("only explicitly reviewed Actron state topic forms are supported")
        return binding


class PassiveMQTTDisplay:
    """Per-entry local cache. Never writes HA states or EDE observation paths."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.bindings: dict[str, Binding] = {}
        self.receipts: dict[str, DisplayReading] = {}
        self.unsub: list[Callable[[], None]] = []
        self._generation = 0
        self._connected = False
        self._started_monotonic = 0.0

    async def start(
        self, configured: object, candidates: tuple[LocalReading, ...], registry_ids: dict[str, str]
    ) -> None:
        self.stop()
        if configured is None:
            return
        if not isinstance(configured, list) or len(configured) > MAX_DISPLAY:
            raise ContractError("bounded explicit display binding list required")
        by_id = {r.reading.spec.input_id: r.reading.spec for r in candidates}
        registry = er.async_get(self.hass)
        bindings = [Binding.from_config(row) for row in configured]
        if len({r.input_id for r in bindings}) != len(bindings) or len(
            {r.topic for r in bindings}
        ) != len(bindings):
            raise ContractError("ambiguous display binding")
        for row in bindings:
            reg = registry.async_get(row.registry_id)
            spec = by_id.get(row.input_id)
            if (
                reg is None
                or reg.platform != "mqtt"
                or registry_ids.get(row.input_id) != row.registry_id
                or spec is None
                or spec.revision != row.spec_revision
                or (
                    row.kind == "position"
                    and (spec.data_type is not DataType.NUMBER or spec.unit != "%")
                )
                or (
                    row.kind != "position"
                    and spec.data_type not in {DataType.TEXT, DataType.CATEGORICAL}
                )
            ):
                raise ContractError("display binding no longer matches approved MQTT registration")
        # Additional entity identity/topic relation is explicitly owner-reviewed against
        # native MQTT Info. The public HA API does not expose discovery topic by registry.
        self.bindings = {r.input_id: r for r in bindings}
        self._started_monotonic = monotonic()
        generation = self._generation
        try:
            # Optional dependency: a non-MQTT installation must load EDE normally.
            from homeassistant.components import mqtt

            self._connected = mqtt.is_connected(self.hass)
            for row in bindings:

                def bind(item: Binding) -> Callable[[Any], None]:
                    @callback
                    def receive(message: Any) -> None:
                        if (
                            generation != self._generation
                            or message.topic != item.topic
                            or message.retain
                            or not self._connected
                        ):
                            return
                        # HA's monotonic receive timestamp, not callback/poll/peer time.
                        tick = message.timestamp
                        if (
                            type(tick) not in (int, float)
                            or not isfinite(tick)
                            or tick < self._started_monotonic
                            or tick > monotonic()
                        ):
                            return
                        at = datetime.fromtimestamp(time() - monotonic() + tick, UTC)
                        if not isinstance(message.payload, str):
                            return
                        value: str | float = message.payload
                        if item.kind == "position":
                            try:
                                value = float(value)
                            except ValueError:
                                value = "invalid"
                        key = item.input_id
                        previous = self.receipts.get(key)
                        if previous is not None and at <= previous.mqtt_received_at:
                            return
                        if not valid_value(item.kind, value):
                            if previous is not None:
                                self.receipts[key] = DisplayReading(
                                    previous.input_id,
                                    previous.spec_revision,
                                    previous.kind,
                                    previous.value,
                                    previous.mqtt_received_at,
                                    False,
                                )
                            return
                        self.receipts[key] = DisplayReading(
                            key, item.spec_revision, item.kind, value, at, self._connected
                        )

                    return receive

                self.unsub.append(await mqtt.async_subscribe(self.hass, row.topic, bind(row)))

            @callback
            def connection(connected: bool) -> None:
                if generation != self._generation:
                    return
                self._connected = connected
                if not connected:
                    self._started_monotonic = monotonic()
                    self.receipts = {
                        key: DisplayReading(
                            r.input_id, r.spec_revision, r.kind, r.value, r.mqtt_received_at, False
                        )
                        for key, r in self.receipts.items()
                    }

            self.unsub.append(mqtt.async_subscribe_connection_status(self.hass, connection))
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        self._generation += 1
        for unsubscribe in self.unsub:
            unsubscribe()
        self.unsub.clear()
        self.bindings.clear()
        self.receipts.clear()
        self._connected = False

    def snapshot(self) -> tuple[DisplayReading, ...]:
        return tuple(self.receipts.values())
