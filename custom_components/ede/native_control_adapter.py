"""Dormant native execution boundary. No automatic arming or public service.

A separately reviewed commissioning and independent provider attestation are required.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isclose, isfinite
from typing import TypeGuard, cast

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from .core.native_control_gate import Decision, Op

_WRITER_SLOT = "ede_native_control_exclusive_writer"


@dataclass(frozen=True, slots=True)
class Binding:
    entity_id: str
    registry_id: str
    platform: str
    # feedback is a separately commissioned native evidence source
    feedback_id: str
    feedback_registry_id: str
    feedback_platform: str

    device_id: str
    config_entry_id: str
    unique_id: str
    feedback_device_id: str
    feedback_config_entry_id: str
    feedback_unique_id: str

    def complete(self) -> bool:
        return (
            all(
                isinstance(value, str) and bool(value.strip())
                for value in (
                    self.entity_id,
                    self.registry_id,
                    self.platform,
                    self.feedback_id,
                    self.feedback_registry_id,
                    self.feedback_platform,
                    self.device_id,
                    self.config_entry_id,
                    self.unique_id,
                    self.feedback_device_id,
                    self.feedback_config_entry_id,
                    self.feedback_unique_id,
                )
            )
            and self.entity_id != self.feedback_id
            and self.registry_id != self.feedback_registry_id
        )


@dataclass(frozen=True, slots=True)
class OwnerBinding:
    entity_id: str
    registry_id: str
    integration: str
    unique_id: str

    def pinned(self, hass: HomeAssistant) -> bool:
        entry = er.async_get(hass).async_get(self.registry_id)
        return bool(
            entry is not None
            and self.entity_id == entry.entity_id
            and self.integration == entry.platform
            and self.unique_id == entry.unique_id
            and entry.disabled_by is None
        )


@dataclass(frozen=True, slots=True)
class Commissioning:
    # No default production limits are supplied.
    target_min_c: float
    target_max_c: float
    target_step_c: float
    fan_modes: frozenset[str]
    feedback_age: timedelta
    ack_timeout: float
    verified: bool


@dataclass(frozen=True, slots=True)
class Lease:
    epoch: str
    revision: str
    expires_at: datetime
    owner_authorized: bool


@dataclass(frozen=True, slots=True)
class Guard:
    # The callback must obtain these from a single qualified native snapshot;
    # this fixture deliberately cannot derive production ownership proof.
    epoch: str
    revision: str
    observed_at: datetime
    legacy_quiesced: bool | None
    manual_override: bool | None
    equipment_verified: bool
    decision: Decision


@dataclass(frozen=True, slots=True)
class Evidence:
    entity_id: str
    registry_id: str
    platform: str
    observed_at: datetime
    provider_sequence: int
    value: str | float
    authority: object


@dataclass(frozen=True, slots=True)
class Receipt:
    status: str
    attempted: bool = False
    confirmed: bool = False


def valid_number(value: object) -> TypeGuard[float]:
    return type(value) in (int, float) and isfinite(cast(float, value))


class NativeControlAdapter:
    """Native service boundary with no automatic arm or arbitrary service operation."""

    def __init__(
        self,
        hass: HomeAssistant,
        climate: Binding,
        zones: dict[str, Binding],
        commissioning: Commissioning,
        guard: Callable[[], Awaitable[Guard | None]],
        feedback: Callable[[Binding], Awaitable[Evidence | None]],
        authority: object,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not climate.complete() or not zones or any(not b.complete() for b in zones.values()):
            raise ValueError("commissioned native registry and provider identity required")
        if (
            not climate.entity_id.startswith("climate.")
            or any(not b.entity_id.startswith("switch.") for b in zones.values())
            or len({b.entity_id for b in (climate, *zones.values())}) != len(zones) + 1
            or len({b.feedback_id for b in (climate, *zones.values())}) != len(zones) + 1
        ):
            raise ValueError("duplicate or wrong-domain equipment")
        self._hass = hass
        self._climate = climate
        self._zones = dict(zones)
        self._cap = commissioning
        self._guard = guard
        self._feedback = feedback
        self._authority = authority
        self._clock = clock
        self._lease: Lease | None = None
        self._lock = asyncio.Lock()
        self._closed = False
        self._uncertain_delivery = False
        self._disarm_generation = 0
        self._used_epochs: set[str] = set()
        self._owner_unsubscribe: Callable[[], None] | None = None
        self._watched_owner: tuple[OwnerBinding, OwnerBinding] | None = None
        self._seen: dict[str, int] = {}

    def _pinned(self, binding: Binding) -> bool:
        registry = er.async_get(self._hass)
        for registry_id, entity_id, platform, device_id, config_entry_id, unique_id in (
            (
                binding.registry_id,
                binding.entity_id,
                binding.platform,
                binding.device_id,
                binding.config_entry_id,
                binding.unique_id,
            ),
            (
                binding.feedback_registry_id,
                binding.feedback_id,
                binding.feedback_platform,
                binding.feedback_device_id,
                binding.feedback_config_entry_id,
                binding.feedback_unique_id,
            ),
        ):
            entry = registry.async_get(registry_id)
            provider = self._hass.config_entries.async_get_entry(config_entry_id)
            device = dr.async_get(self._hass).async_get(device_id)
            if (
                provider is None
                or provider.state is not ConfigEntryState.LOADED
                or device is None
                or config_entry_id != device.config_entry_id
                or entry is None
            ) or (
                entry.entity_id != entity_id
                or entry.platform != platform
                or entry.disabled_by is not None
                or entry.device_id != device_id
                or entry.config_entry_id != config_entry_id
                or entry.unique_id != unique_id
            ):
                return False
        return True

    def _valid_commissioning(self) -> bool:
        c = self._cap
        return (
            c.verified is True
            and all(
                valid_number(v)
                for v in (c.target_min_c, c.target_max_c, c.target_step_c, c.ack_timeout)
            )
            and c.target_min_c < c.target_max_c
            and c.target_step_c > 0
            and c.ack_timeout > 0
            and c.feedback_age > timedelta(0)
            and bool(c.fan_modes)
            and c.fan_modes <= {"low", "medium", "high"}
        )

    def _lease_valid(self, lease: Lease) -> bool:
        now = self._clock()
        return (
            lease.owner_authorized is True
            and bool(lease.epoch)
            and bool(lease.revision)
            and lease.expires_at.tzinfo is not None
            and lease.expires_at.utcoffset() is not None
            and now < lease.expires_at
        )

    async def arm(self, lease: Lease) -> bool:
        """Explicit fresh owner action; no persistence or auto-rearm."""
        if self._closed or self._lock.locked() or not self._valid_commissioning():
            return False
        async with self._lock:
            if (
                not self._lease_valid(lease)
                or lease.epoch in self._used_epochs
                or self._lease is not None
                or self._uncertain_delivery
                or self._closed
            ):
                return False
            generation = self._disarm_generation
            guard = await self._read_guard()
            if (
                self._closed
                or generation != self._disarm_generation
                or not self._guard_valid(guard, lease)
                or self._hass.data.get(_WRITER_SLOT) not in (None, self)
            ):
                return False
            self._hass.data[_WRITER_SLOT] = self
            self._used_epochs.add(lease.epoch)
            self._lease = lease
            return True

    async def _read_guard(self) -> Guard | None:
        try:
            return await asyncio.wait_for(self._guard(), self._cap.ack_timeout)
        except Exception:
            return None

    def _guard_valid(self, g: Guard | None, lease: Lease) -> TypeGuard[Guard]:
        if g is None or g.observed_at.tzinfo is None or g.observed_at.utcoffset() is None:
            return False
        age = self._clock() - g.observed_at
        return (
            self._lease_valid(lease)
            and g.epoch == lease.epoch
            and g.revision == lease.revision
            and timedelta(0) <= age <= self._cap.feedback_age
            and g.legacy_quiesced is True
            and g.manual_override is False
            and g.equipment_verified is True
            and self._native_owner_permits()
        )

    def _release_if_safe(self) -> None:
        if (
            self._lease is None
            and not self._lock.locked()
            and not self._uncertain_delivery
            and self._hass.data.get(_WRITER_SLOT) is self
        ):
            self._hass.data.pop(_WRITER_SLOT, None)

    def disarm(self) -> None:
        self._lease = None
        self._disarm_generation += 1
        self._release_if_safe()

    def close(self) -> None:
        self.disarm()
        self._closed = True
        self._watched_owner = None
        if self._owner_unsubscribe is not None:
            self._owner_unsubscribe()
            self._owner_unsubscribe = None

    def watch_owner(self, override: OwnerBinding, legacy: OwnerBinding) -> None:
        override_id, legacy_id = override.entity_id, legacy.entity_id
        if (
            self._closed
            or self._owner_unsubscribe is not None
            or not override_id.startswith("input_boolean.")
            or not legacy_id.startswith("binary_sensor.")
            or not override.pinned(self._hass)
            or not legacy.pinned(self._hass)
        ):
            raise ValueError("explicit native owner guard fixtures required")

        @callback
        def changed(_event: object) -> None:
            override = self._hass.states.get(override_id)
            legacy = self._hass.states.get(legacy_id)
            self.owner_changed(
                False if override is not None and override.state == "off" else None,
                True if legacy is not None and legacy.state == "on" else None,
            )

        self._watched_owner = (override, legacy)
        self._owner_unsubscribe = async_track_state_change_event(
            self._hass, (override_id, legacy_id), changed
        )
        changed(None)

    def _native_owner_permits(self) -> bool:
        if self._watched_owner is None:
            return False
        override_binding, legacy_binding = self._watched_owner
        if not (override_binding.pinned(self._hass) and legacy_binding.pinned(self._hass)):
            return False
        override = self._hass.states.get(override_binding.entity_id)
        legacy = self._hass.states.get(legacy_binding.entity_id)
        return bool(
            override is not None
            and override.state == "off"
            and not override.attributes.get("restored")
            and legacy is not None
            and legacy.state == "on"
            and not legacy.attributes.get("restored")
        )

    def owner_changed(self, manual_override: bool | None, legacy_quiesced: bool | None) -> None:
        """A state-change listener must call this immediately; outstanding send cannot be undone."""
        if manual_override is not False or legacy_quiesced is not True:
            self.disarm()

    def _command(
        self, d: Decision
    ) -> tuple[Binding, str, str, dict[str, str | float], str | float] | None:
        if not isinstance(cast(object, d.op), Op):
            return None
        if d.op in (Op.OPEN, Op.CLOSE) and d.zone in self._zones and d.value is None:
            b = self._zones[d.zone]
            on = d.op is Op.OPEN
            return (
                b,
                "switch",
                "turn_on" if on else "turn_off",
                {"entity_id": b.entity_id},
                ("open" if on else "closed"),
            )
        b = self._climate
        if d.zone is not None:
            return None
        if d.op in (Op.START, Op.STOP) and d.value is None:
            value = "cool" if d.op is Op.START else "off"
            return (
                b,
                "climate",
                "set_hvac_mode",
                {"entity_id": b.entity_id, "hvac_mode": value},
                value,
            )
        if d.op is Op.SETPOINT and valid_number(d.value):
            v = d.value
            c = self._cap
            if c.target_min_c <= v <= c.target_max_c and isclose(
                (v - c.target_min_c) / c.target_step_c,
                round((v - c.target_min_c) / c.target_step_c),
                abs_tol=1e-8,
            ):
                return (
                    b,
                    "climate",
                    "set_temperature",
                    {"entity_id": b.entity_id, "temperature": v},
                    v,
                )
        if d.op is Op.FAN and isinstance(d.value, str) and d.value in self._cap.fan_modes:
            return (
                b,
                "climate",
                "set_fan_mode",
                {"entity_id": b.entity_id, "fan_mode": d.value},
                d.value,
            )
        return None

    async def execute(self, decision: Decision) -> Receipt:
        try:
            return await self._execute(decision)
        finally:
            self._release_if_safe()

    async def _execute(self, decision: Decision) -> Receipt:
        if self._lock.locked():
            return Receipt("in_flight")
        async with self._lock:
            lease = self._lease
            if self._closed or lease is None or not self._lease_valid(lease):
                self.disarm()
                return Receipt("not_armed")
            g = await self._read_guard()
            if (
                self._lease is not lease
                or not self._guard_valid(g, lease)
                or g.decision != decision
            ):
                self.disarm()
                return Receipt("guard_changed")
            if decision.op is Op.HOLD:
                return Receipt("hold")
            command = self._command(decision)
            if command is None:
                self.disarm()
                return Receipt("invalid_command")
            binding, domain, service, data, expected = command
            if not self._pinned(binding):
                self.disarm()
                return Receipt("binding_changed")
            # Capture independent feedback watermark before sending, never treat
            # pre-existing device state as acknowledgement.
            try:
                prior = await asyncio.wait_for(self._feedback(binding), self._cap.ack_timeout)
            except Exception:
                self.disarm()
                return Receipt("feedback_unavailable")
            if not self._feedback_valid(prior, binding, None):
                self.disarm()
                return Receipt("feedback_unavailable")
            watermark = max(self._seen.get(binding.feedback_id, -1), prior.provider_sequence)
            g = await self._read_guard()
            if (
                self._lease is not lease
                or not self._guard_valid(g, lease)
                or g.decision != decision
            ):
                self.disarm()
                return Receipt("guard_changed")
            sent_at = self._clock()
            self._uncertain_delivery = True
            try:
                # Actual HA ServiceRegistry, constrained to commissioned pinned targets.
                await asyncio.wait_for(
                    self._hass.services.async_call(domain, service, data, blocking=True),
                    self._cap.ack_timeout,
                )
                result = await asyncio.wait_for(self._feedback(binding), self._cap.ack_timeout)
            except Exception:
                self.disarm()
                return Receipt("delivery_unknown", True)
            if (
                not self._feedback_valid(result, binding, sent_at)
                or result.provider_sequence <= watermark
                or result.value != expected
                or not self._pinned(binding)
            ):
                self.disarm()
                return Receipt("feedback_unconfirmed", True)
            self._uncertain_delivery = False
            self._seen[binding.feedback_id] = result.provider_sequence
            if self._lease is not lease:
                return Receipt("disarmed_after_attempt", True, True)
            g = await self._read_guard()
            if self._lease is not lease or not self._guard_valid(g, lease):
                self.disarm()
                return Receipt("disarmed_after_attempt", True, True)
            return Receipt("confirmed_provider_feedback", True, True)

    def _feedback_valid(
        self, e: Evidence | None, b: Binding, sent_at: datetime | None
    ) -> TypeGuard[Evidence]:
        if e is None or e.observed_at.tzinfo is None or e.observed_at.utcoffset() is None:
            return False
        age = self._clock() - e.observed_at
        # Authority is provided only by the reviewed independent provider attestor.
        # HA State.context and caller-controlled state attributes are not attestation.
        return (
            e.authority is self._authority
            and e.entity_id == b.feedback_id
            and e.registry_id == b.feedback_registry_id
            and e.platform == b.feedback_platform
            and type(e.provider_sequence) is int
            and e.provider_sequence >= 0
            and timedelta(0) <= age <= self._cap.feedback_age
            and (sent_at is None or e.observed_at >= sent_at)
        )
