"""Home Assistant observation and SQLite worker lifecycle."""

import asyncio
import logging
import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Never, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from homeassistant.components.persistent_notification import async_create
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_RESTORED,
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_HOMEASSISTANT_STOP,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Event,
    EventStateChangedData,
    EventStateReportedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_state_report_event,
)

from .assurance_publication import describe_assurance, project_assurance
from .connections import Connections
from .core.assurance import Assurance
from .core.configuration import EDEConfiguration, load_configuration
from .core.consumer import (
    CONSUMER_API_VERSION,
    MAX_CONSUMER_INPUTS,
    ConsumerSnapshot,
    project_consumer_reading,
)
from .core.contracts import DataType, MeasurementKind, SourceMapping
from .core.errors import ConfigurationError, ContractError
from .core.health import HealthMonitor, SourceIdentity
from .core.history import HistoryError, HistoryRecord, SQLiteHistory, from_us, utc_us
from .core.incidents import INCIDENT_EVENT, NotificationEvent, Severity
from .core.mapped_exchange import LocalMappedOffer
from .core.normalization import ReportIssue, SourceReport, normalize_report
from .core.observation import ObservationStatus
from .core.reliability import Evidence, Period, ReliabilityMonitor
from .core.rules import ShadowDecision, ShadowRule, arbitrate, evaluate_resolved
from .peer_mapped_projection import (
    AcceptedNativeEvidence,
    DirectSource,
    NativeMappedResult,
    capture_source,
    project_verified_source,
)
from .policy_snapshot import POLICY_TAG, accepts_policy_binding, policy_snapshot
from .publication import (
    PublicationDescriptor,
    PublicationSignature,
    PublishedState,
    prepare_publication,
    project_state,
)
from .simulation import Fault, Trial

DOMAIN = "ede"
CONF_DOCUMENT = "document"
CONF_PREVIOUS = "previous"
CONF_LOCAL_NOTIFICATIONS = "local_notifications"
CONF_MINIMUM_SEVERITY = "minimum_severity"
CONF_SIGNATURES = "publication_signatures"
EMPTY_DOCUMENT = {"schema_version": 1, "revision": "initial"}
_LOGGER = logging.getLogger(__name__)
_MAX_REPORTS = 2048
_BATCH = 16
_SEVERITY = {severity.value: rank for rank, severity in enumerate(Severity)}


def configuration(entry: ConfigEntry) -> EDEConfiguration:
    return load_configuration(entry.options.get(CONF_DOCUMENT, EMPTY_DOCUMENT))


def binding(registry: er.EntityRegistry, mapping: SourceMapping) -> tuple[str, SourceIdentity]:
    """Resolve configured registry identity, with entity-ID binding for legacy documents."""
    if mapping.integration_domain in {"calculated", "ede_peer"}:
        return mapping.entity_id, SourceIdentity(
            mapping.physical_source_id, mapping.integration_domain, mapping.entity_id
        )
    registered = registry.async_get(mapping.registry_id or mapping.entity_id)
    if registered is not None and registered.platform == DOMAIN:
        raise ConfigurationError("$.source_mappings", "EDE output selected as a source")
    entity_id = registered.entity_id if registered is not None else mapping.entity_id
    instance = registered.config_entry_id if registered is not None else None
    return entity_id, SourceIdentity(
        mapping.physical_source_id,
        registered.platform if registered is not None else mapping.integration_domain,
        entity_id,
        mapping.registry_id or (registered.id if registered is not None else None),
        instance,
        registered.device_id if registered is not None else None,
        mapping.upstream_dependency_id,
    )


def describe_configuration(
    hass: HomeAssistant, entry: ConfigEntry, document: EDEConfiguration
) -> tuple[PublicationDescriptor, ...]:
    registry = er.async_get(hass)
    bindings = set()
    for mapping in document.source_mappings:
        entity, _ = binding(registry, mapping)
        key = (mapping.logical_input_id, entity)
        if POLICY_TAG in mapping.consumer_tags and not accepts_policy_binding(registry, mapping):
            raise ConfigurationError(
                "$.source_mappings",
                "Owner policy snapshot needs a pinned native helper and reviewed semantics",
            )
        if mapping.enabled and key in bindings:
            raise ConfigurationError("$.source_mappings", "Duplicate source registry binding")
        if mapping.enabled:
            bindings.add(key)
        for dependency in mapping.depends_on_entities:
            if (
                registered := registry.async_get(dependency)
            ) is not None and registered.platform == DOMAIN:
                raise ConfigurationError("$.source_mappings", "Dependency contains an EDE output")
    assurance = describe_assurance(document, entry.entry_id)
    other = (*tuple(item.descriptor for item in assurance),)
    return (
        *prepare_publication(
            document, entry.entry_id, other_outputs=other, retained_signatures=_retained(entry)
        ),
        *other,
    )


def _retained(entry: ConfigEntry) -> dict[str, PublicationSignature]:
    return {
        key: PublicationSignature(
            DataType(value["data_type"]),
            value["unit"],
            MeasurementKind(value["measurement_kind"]),
            value["semantics"],
            value["scope"],
            value["device_class"],
            value["state_class"],
            tuple(value["options"]),
        )
        for key, value in entry.options.get(CONF_SIGNATURES, {}).items()
    }


def retained_publication(
    hass: HomeAssistant, entry: ConfigEntry, document: EDEConfiguration
) -> dict[str, object]:
    previous = _retained(entry)
    for descriptor in describe_configuration(hass, entry, document):
        previous[descriptor.unique_id] = descriptor.signature
    return {key: asdict(signature) for key, signature in previous.items()}


def state_report(
    mapping: SourceMapping, state: State | None, received: datetime
) -> tuple[SourceReport, Evidence]:
    """Use report arrival and optional explicit provider time as separate evidence."""
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        status = (
            ObservationStatus.UNKNOWN
            if state is not None and state.state == STATE_UNKNOWN
            else ObservationStatus.UNAVAILABLE
        )
        return SourceReport(
            None, mapping.source_unit, received, status=status
        ), Evidence.ENTITY_REPORT
    attrs = state.attributes
    missing = mapping.entity_attribute is not None and mapping.entity_attribute not in attrs
    value = attrs.get(mapping.entity_attribute) if mapping.entity_attribute else state.state
    unit = mapping.source_unit if mapping.entity_attribute else attrs.get(ATTR_UNIT_OF_MEASUREMENT)
    timestamp = attrs.get(mapping.timestamp_attribute) if mapping.timestamp_attribute else None
    observed = None
    if mapping.timestamp_attribute is not None:
        try:
            observed = (
                datetime.fromisoformat(timestamp) if isinstance(timestamp, str) else timestamp
            )
            if (
                not isinstance(observed, datetime)
                or observed.utcoffset() is None
                or observed > received
            ):
                raise ValueError
        except ValueError:
            return (
                SourceReport(
                    value,
                    unit,
                    received,
                    boundary_issue=ReportIssue.MISSING_ATTRIBUTES
                    if timestamp is None
                    else ReportIssue.INVALID_VALUE,
                ),
                Evidence.ENTITY_REPORT,
            )
    return (
        SourceReport(
            value,
            unit,
            received,
            observed_at=observed,
            reported_entity_id=state.entity_id,
            boundary_issue=ReportIssue.MISSING_ATTRIBUTES if missing else None,
        ),
        Evidence.PROVIDER if observed is not None else Evidence.ENTITY_REPORT,
    )


type Reports = tuple[tuple[str, State | None, datetime, DirectSource | None], ...]
type Snapshot = tuple[
    dict[str, PublishedState],
    datetime | None,
    tuple[tuple[str, NotificationEvent], ...],
    tuple[NativeMappedResult, ...],
]
type EDEEntry = ConfigEntry[Runtime]


class Runtime:
    """Own one portable assurance instance on a dedicated serial worker."""

    def __init__(self, hass: HomeAssistant, entry: EDEEntry, document: EDEConfiguration) -> None:
        self.hass = hass
        self.entry = entry
        self.document = document
        self.descriptors = describe_configuration(hass, entry, document)
        self.outputs = describe_assurance(document, entry.entry_id)
        self.path = Path(hass.config.path(".storage", "ede_history", f"{entry.entry_id}.sqlite3"))
        self.zone = ZoneInfo(hass.config.time_zone)
        self.states: dict[str, PublishedState] = {}
        self.error: str | None = None
        self.listeners: set[Callable[[], None]] = set()
        self._sources: dict[str, list[str]] = {}
        self._mappings = {
            item.identifier: item for item in document.source_mappings if item.enabled
        }
        self._registry = er.async_get(hass)
        self.connections = Connections(self)
        self._peer_live: set[str] = set()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ede-history")
        self._reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ede-history-reader")
        self._history_job: asyncio.Future[dict[str, object]] | None = None
        self._lock = asyncio.Lock()
        self.configuration_lock = asyncio.Lock()
        self._reports: deque[tuple[str, State | None, datetime, DirectSource | None]] = deque()
        self._native_reports: dict[str, AcceptedNativeEvidence] = {}
        self._native_snapshot: tuple[NativeMappedResult, ...] = ()
        self._watermarks: dict[str, datetime] = {}
        self._subscriptions: list[Callable[[], None]] = []
        self._state_subscriptions: list[Callable[[], None]] = []
        self._timer: Callable[[], None] | None = None
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._monitor: Assurance | None = None
        self._decisions: tuple[ShadowDecision, ...] = ()
        self._trial: Trial | None = None
        self._recent: dict[str, tuple[SourceReport, Evidence]] = {}
        self._report_times: dict[str, datetime] = {}
        self._clock = datetime.now(UTC)
        self._poll_interval = min(timedelta(seconds=5), document.assurance.maximum_gap / 2)
        self._next_policy_sample = self._clock
        self._next_cleanup = self._clock
        self._gap = False

    async def _job[T](self, function: Callable[[], T]) -> T:
        return await self.hass.loop.run_in_executor(self._executor, function)

    def _open(self, identities: dict[str, SourceIdentity]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._monitor = Assurance.open(self.document, self.path, self._clock, identities=identities)

    async def start(self) -> None:
        identities = {
            key: binding(self._registry, source)[1] for key, source in self._mappings.items()
        }
        await self._job(lambda: self._open(identities))
        self._bind()
        self._subscriptions.extend(
            (
                self.hass.bus.async_listen(
                    er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_changed
                ),
                self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._on_stop),
            )
        )
        await self.connections.restore_session()
        await self._cycle()

    @callback
    def _bind(self) -> None:
        sources: dict[str, list[str]] = defaultdict(list)
        for key, source in self._mappings.items():
            if source.integration_domain in {"calculated", "ede_peer"}:
                continue
            try:
                entity_id, _ = binding(self._registry, source)
            except ConfigurationError:
                continue
            if (
                source.registry_id is not None
                and self._registry.async_get(source.registry_id) is None
            ):
                continue
            sources[entity_id].append(key)
        if sources == self._sources:
            return
        for remove in self._state_subscriptions:
            remove()
        self._sources = sources
        self._state_subscriptions = (
            [
                async_track_state_change_event(self.hass, tuple(sources), self._changed),
                async_track_state_report_event(self.hass, tuple(sources), self._reported),
            ]
            if sources
            else []
        )

    @callback
    def _registry_changed(self, event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        self.connections.clear_mapped_local()
        data = event.data
        entity_id = data["entity_id"]
        old_entity_id = data.get("old_entity_id")
        if data["action"] == "remove" and entity_id in self._sources:
            self._receive(entity_id, None, None)
        if (
            entity_id in self._sources
            or old_entity_id in self._sources
            or any(
                binding_entity is not None and binding_entity.entity_id == entity_id
                for source in self._mappings.values()
                if (
                    binding_entity := self._registry.async_get(
                        source.registry_id or source.entity_id
                    )
                )
                is not None
            )
        ):
            self._bind()

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        state = event.data["new_state"]
        self._receive(event.data["entity_id"], state, state.last_reported if state else None)

    @callback
    def _reported(self, event: Event[EventStateReportedData]) -> None:
        self._receive(event.data["entity_id"], event.data["new_state"], event.data["last_reported"])

    @callback
    def _receive(self, entity: str, state: State | None, reported: datetime | None) -> None:
        if self._closed or (
            state is not None and (reported is None or state.attributes.get(ATTR_RESTORED))
        ):
            return
        if reported is not None:
            previous = self._watermarks.get(entity)
            if previous is not None and reported <= previous:
                return
            self._watermarks[entity] = reported
        instant = reported or datetime.now(UTC)
        if entity in self._sources:
            self.connections.clear_mapped_local()
        for mapping_id in self._sources.get(entity, ()):
            if POLICY_TAG in self._mappings[mapping_id].consumer_tags:
                self._next_policy_sample = min(self._next_policy_sample, instant)
                continue
            if len(self._reports) >= _MAX_REPORTS:
                self._reports.clear()
                self._gap = True
            direct = capture_source(self._registry, self._mappings[mapping_id], entity)
            self._reports.append((mapping_id, state, instant, direct))
        self._wake()

    @callback
    def _wake(self, _now: datetime | None = None) -> None:
        if not self._closed and (self._task is None or self._task.done()):
            self._task = self.entry.async_create_background_task(
                self.hass, self._cycle(), "EDE observation batch"
            )

    @callback
    def _policy_samples(self, at: datetime) -> tuple[tuple[str, SourceReport], ...]:
        if at < self._next_policy_sample:
            return ()
        self._next_policy_sample = at + timedelta(seconds=60)
        result = []
        for key, mapping in self._mappings.items():
            if POLICY_TAG not in mapping.consumer_tags:
                continue
            state = None
            if accepts_policy_binding(self._registry, mapping):
                entity, _ = binding(self._registry, mapping)
                state = self.hass.states.get(entity)
            result.append((key, policy_snapshot(mapping, state, at)))
        return tuple(result)

    def _take_snapshot(
        self,
        reports: Reports,
        at: datetime,
        gap: bool,
        policies: tuple[tuple[str, SourceReport], ...] = (),
    ) -> Snapshot:
        monitor = self._monitor
        assert monitor is not None
        if gap:
            monitor.suspend(self._clock)
            monitor.resume(at)
            self._clock = at
            self._recent.clear()
            self._native_reports.clear()
        for key, state, reported, direct in reports:
            # Preserve actual HA receipt time. A delayed or future receipt cannot
            # be converted into fresh physical evidence by the processing clock.
            if reported < self._clock or reported > at:
                monitor.sources.invalidate(key, self._clock)
                self._recent.pop(key, None)
                self._native_reports.pop(key, None)
                self._report_times[key] = reported
                continue
            self._clock = reported
            report, evidence = state_report(self._mappings[key], state, reported)
            if monitor.report(key, report, evidence=evidence, report_id=reported.isoformat()):
                self._recent[key] = (report, evidence)
                if direct is not None and state is not None and reported == state.last_reported:
                    self._native_reports[key] = AcceptedNativeEvidence(
                        key, report, reported, direct
                    )
                else:
                    self._native_reports.pop(key, None)
            else:
                # A rejected event must not refresh, or silently reuse, export evidence.
                self._native_reports.pop(key, None)
            self._report_times[key] = reported
            if self._trial is not None and self._clock < self._trial.until:
                self._trial.observe(key, report, evidence)
        self._clock = max(self._clock, at)
        for key, report in policies:
            evidence = Evidence.OWNER_POLICY_SNAPSHOT
            if monitor.report(key, report, evidence=evidence):
                self._recent[key] = (report, evidence)
            self._report_times[key] = at
        # Only the trusted peer transport projects virtual input reports. Never subscribe
        # to or read a HA state with the reserved virtual identifier.
        peer_readings = self.connections.accepted
        mapped_readings = self.connections.bound_mapped_reports(self.document, self._clock)
        for key, source in self._mappings.items():
            if source.integration_domain != "ede_peer":
                continue
            accepted = peer_readings.get(source.entity_id)
            mapped = mapped_readings.get(source.entity_id)
            trusted = None
            if (
                accepted is not None
                and accepted.valid_until > self._clock
                and accepted.reading.spec.data_type == source.data_type
                and accepted.reading.spec.unit == source.source_unit
                and mapped is None
            ):
                trusted = accepted.source_report()
            elif (
                accepted is None
                and mapped is not None
                and mapped.valid_until is not None
                and mapped.valid_until > self._clock
                and mapped.unit == source.source_unit
            ):
                trusted = mapped
            if trusted is None:
                if key in self._peer_live:
                    monitor.sources.invalidate(key, self._clock)
                    self._peer_live.discard(key)
                    self._recent.pop(key, None)
                continue
            report = replace(trusted, received_at=self._clock)
            if monitor.report(key, report, evidence=Evidence.PROVIDER):
                self._recent[key] = (report, Evidence.PROVIDER)
                self._report_times[key] = trusted.received_at
                self._peer_live.add(key)
        monitor.advance(self._clock)
        if self._trial is not None:
            if self._clock >= self._trial.until:
                self._finish_trial("expired")
            else:
                self._trial.advance(self._clock)
        if self._clock >= self._next_cleanup:
            monitor.store.prune(self._clock)
            self._next_cleanup = self._clock + timedelta(hours=1)
        outputs = {item.descriptor.unique_id: item for item in self.outputs}
        states = {
            desc.unique_id: project_assurance(
                outputs[desc.unique_id], monitor, self._clock, self.zone
            )
            if desc.unique_id in outputs
            else project_state(desc, monitor.result(desc.logical_input, desc.eligibility_profile))
            for desc in self.descriptors
        }
        deadlines = [monitor.sources.next_expiry(), self._trial.until if self._trial else None]
        expiry = min((instant for instant in deadlines if instant is not None), default=None)
        self._decisions = monitor.shadow_decisions(self._clock)
        native = tuple(
            NativeMappedResult(monitor.result(self._mappings[key].logical_input_id), evidence)
            for key, evidence in self._native_reports.items()
        )
        return states, expiry, monitor.incidents.pending(limit=128), native

    async def _cycle(self) -> None:
        async with self._lock:
            if self._closed:
                return
            self._cancel_timer()
            expiry = None
            try:
                # Process one bounded batch per lock acquisition. Queued status
                # and consumer requests must not starve behind continuous reports.
                reports = tuple(
                    self._reports.popleft() for _ in range(min(len(self._reports), _BATCH))
                )
                at = datetime.now(UTC)
                # If this batch is not the end of the captured queue, advance
                # only through its actual receipt times, not past the remaining
                # reports. Owner policy is sampled when catching up, not backdated.
                policies: tuple[tuple[str, SourceReport], ...] = ()
                if self._reports and reports:
                    at = max(self._clock, min(at, max(item[2] for item in reports)))
                else:
                    policies = self._policy_samples(at)
                gap, self._gap = self._gap, False
                if gap:
                    self._native_snapshot = ()
                self.states, expiry, events, self._native_snapshot = await self._job(
                    partial(self._take_snapshot, reports, at, gap, policies)
                )
                self.error = None
                if self._reports or self._gap:
                    self.connections.clear_mapped_local()
                else:
                    self.connections.refresh_mapped_local()
                for scope, event in events:
                    self.hass.bus.async_fire(INCIDENT_EVENT, event.payload)
                    minimum = self.entry.options.get(CONF_MINIMUM_SEVERITY, Severity.WARNING)
                    local = bool(self.entry.options.get(CONF_LOCAL_NOTIFICATIONS)) and (
                        _SEVERITY[str(event.payload["severity"])] >= _SEVERITY[minimum]
                    )
                    if local:
                        async_create(
                            self.hass,
                            str(event.payload["message"]),
                            title="EDE incident",
                            notification_id=f"ede_{event.payload['incident_id']}",
                        )
                    await self._job(partial(self._confirm_delivery, scope, event.event_id, local))
                self._notify_entities()
            except (HistoryError, OSError) as err:
                if self.error is None:
                    _LOGGER.error("EDE history is unavailable: %s", err)
                self.error = "Monitoring storage is unavailable"
                self._gap = True
                self.states = {}
                self._native_snapshot = ()
                self.connections.clear_mapped_local()
                self._notify_entities()
            if not self._closed and (self._mappings or self._reports):
                delay = 0.001 if self._reports else self._poll_interval.total_seconds()
                if expiry is not None:
                    delay = min(delay, max(0.001, (expiry - datetime.now(UTC)).total_seconds()))
                self._timer = async_call_later(self.hass, delay, self._wake)

    def reviewable_mapped_candidates(
        self, *, identity: UUID, now: datetime
    ) -> tuple[LocalMappedOffer, ...]:
        """Owner can review only exact event-time native output provenance."""
        return self.mapped_candidates(
            {s.result.logical_input_id: s.evidence.source for s in self._native_snapshot},
            identity=identity,
            now=now,
        )

    def mapped_candidates(
        self, enrolments: Mapping[str, DirectSource], *, identity: UUID, now: datetime
    ) -> tuple[LocalMappedOffer, ...]:
        """Project only a reviewed direct source and its exact accepted worker snapshot."""
        if self._closed or self.error or self._gap or self._reports:
            return ()
        result = []
        for snapshot in self._native_snapshot:
            direct = enrolments.get(snapshot.result.logical_input_id)
            if direct is None:
                continue
            offer = project_verified_source(
                self.hass,
                self.document,
                snapshot.result,
                direct,
                snapshot.evidence,
                direct_platforms=frozenset({direct.platform}),
                identity=identity,
                now=now,
            )
            if offer is not None:
                result.append(offer)
        return tuple(result)

    def _confirm_delivery(self, scope: str, event_id: str, local: bool) -> None:
        assert self._monitor is not None
        instant = utc_us(self._clock)
        with self._monitor.store.transaction():
            self._monitor.store.write(
                (
                    HistoryRecord(
                        "delivery_attempt",
                        scope,
                        event_id,
                        instant,
                        instant,
                        {
                            "event_dispatched": True,
                            "persistent_notification_requested": local,
                        },
                    ),
                )
            )
            self._monitor.incidents.confirm_delivery(scope, event_id)

    @callback
    def _notify_entities(self) -> None:
        for listener in tuple(self.listeners):
            listener()

    @callback
    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer()
            self._timer = None

    async def _on_stop(self, _event: Event[Mapping[str, Never]]) -> None:
        await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self.connections.stop()
        self._cancel_timer()
        for remove in (*self._state_subscriptions, *self._subscriptions):
            remove()
        try:
            async with self._lock:
                await self._job(self._close_history)
        finally:
            self._executor.shutdown(wait=False)
            self._reader.shutdown(wait=False, cancel_futures=True)

    def _close_history(self) -> None:
        if self._monitor is not None:
            try:
                self._finish_trial("cancelled_on_unload")
                self._monitor.suspend(max(datetime.now(UTC), self._clock))
            except HistoryError:
                _LOGGER.error("EDE could not record the end of monitoring coverage")
            finally:
                self._monitor.close()
                self._monitor = None

    async def preview_shadow_rule(
        self, rule: ShadowRule, revision: str, rules: tuple[ShadowRule, ...]
    ) -> dict[str, object]:
        """Evaluate a draft without processing reports or changing the live trace."""
        async with self._lock:
            if self._monitor is None or self._closed or self.error:
                raise ValueError("Monitoring is unavailable")
            return await self._job(partial(self._preview_shadow_rule, rule, revision, rules))

    def _preview_shadow_rule(
        self, rule: ShadowRule, revision: str, rules: tuple[ShadowRule, ...]
    ) -> dict[str, object]:
        monitor = self._monitor
        assert monitor is not None
        at = max(datetime.now(UTC), self._clock)
        # Read the last complete observation snapshot. The evaluator independently
        # rejects evidence expired at preview time; do not advance the live monitor.
        peers = tuple(item for item in rules if item.output == rule.output)
        decisions = evaluate_resolved(peers, monitor.result, at, revision)
        selected = next(item.to_dict() for item in decisions if item.rule_id == rule.identifier)
        selected["arbitration"] = arbitrate(decisions)[0].to_dict()
        return selected

    async def consumer_snapshot(
        self, expected_revision: str, logical_inputs: tuple[str, ...]
    ) -> ConsumerSnapshot:
        """Read only the selected complete worker snapshot; pending input is withheld."""
        if (
            not logical_inputs
            or len(logical_inputs) > MAX_CONSUMER_INPUTS
            or len(set(logical_inputs)) != len(logical_inputs)
        ):
            raise ValueError("Invalid consumer input scope")
        async with self._lock:
            if (
                self._closed
                or self.error
                or self._gap
                or self._reports
                or self._monitor is None
                or expected_revision != self.document.revision
            ):
                raise ValueError("EDE snapshot unavailable or configuration changed")
            known = {item.identifier for item in self.document.logical_inputs}
            if not set(logical_inputs) <= known:
                raise ValueError("Unknown consumer input")
            at = max(datetime.now(UTC), self._clock)
            result = await self._job(partial(self._consumer_snapshot, logical_inputs, at))
            if self._closed or self.error or self._gap or self._reports:
                raise ValueError("EDE input changed during snapshot")
            return result

    def _consumer_snapshot(self, logical_inputs: tuple[str, ...], at: datetime) -> ConsumerSnapshot:
        monitor = self._monitor
        assert monitor is not None
        return ConsumerSnapshot(
            CONSUMER_API_VERSION,
            self.entry.entry_id,
            self.document.revision,
            at,
            tuple(project_consumer_reading(monitor.result(key), at) for key in logical_inputs),
        )

    async def status(self, *, include_history: bool = True) -> dict[str, object]:
        async with self._lock:
            if self._closed or self.error:
                return {"error": self.error or "Monitoring is stopping"}
            result, history_scopes = await self._job(self._status_snapshot)
            # All values represent the completed snapshot through its original timestamp.
            result["observation_pending"] = bool(self._reports or self._gap)
        registry = self._registry
        result["entities"] = [
            {
                "logical_input": desc.logical_input,
                "name": desc.name,
                "entity_id": registry.async_get_entity_id(
                    desc.platform.value, DOMAIN, desc.unique_id
                ),
                "suggested_entity_id": desc.suggested_entity_id,
                "owner": desc.owner.value,
                "state": asdict(state) if (state := self.states.get(desc.unique_id)) else None,
            }
            for desc in self.descriptors
        ]
        for source in cast(list[dict[str, object]], result["sources"]):
            mapping = self._mappings[cast(str, source["mapping"])]
            try:
                entity, identity = binding(registry, mapping)
            except ConfigurationError:
                continue
            registered = (
                None
                if mapping.integration_domain == "ede_peer"
                else registry.async_get(mapping.registry_id or entity)
            )
            device = dr.async_get(self.hass).async_get(identity.device) if identity.device else None
            current_state = (
                None if mapping.integration_domain == "ede_peer" else self.hass.states.get(entity)
            )
            source.update(
                {
                    "entity": entity,
                    "registry_id": registered.id if registered else None,
                    "integration_instance": identity.integration_instance,
                    "device": identity.device,
                    "area": (registered.area_id if registered else None)
                    or (device.area_id if device else None),
                    "device_class": current_state.attributes.get("device_class")
                    if current_state
                    else None,
                    "state_class": current_state.attributes.get("state_class")
                    if current_state
                    else None,
                    "unit": current_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
                    if current_state
                    else None,
                    "options": current_state.attributes.get("options") if current_state else None,
                    "last_changed": current_state.last_changed.isoformat()
                    if current_state
                    else None,
                    "last_updated": current_state.last_updated.isoformat()
                    if current_state
                    else None,
                }
            )
        if include_history:
            if self._closed or (self._history_job is not None and not self._history_job.done()):
                return {**result, "history_error": "Historical summary is busy; refresh to retry"}
            at = datetime.fromisoformat(cast(str, result["through"]))
            logical = tuple(
                cast(str, item["logical_input"])
                for item in cast(list[dict[str, object]], result["inputs"])
            )
            self._history_job = self.hass.loop.run_in_executor(
                self._reader, partial(self._historical_status, history_scopes, logical, at)
            )
            try:
                history = await asyncio.shield(self._history_job)
            except HistoryError:
                return {
                    **result,
                    "history_error": "Historical summary unavailable; refresh to retry",
                }
            if self._is_closed():
                return {"error": "Monitoring is stopping"}
            sources = cast(dict[str, object], history["sources"])
            inputs = cast(dict[str, object], history["inputs"])
            for source in cast(list[dict[str, object]], result["sources"]):
                source["reliability"] = sources[cast(str, source["mapping"])]
            for item in cast(list[dict[str, object]], result["inputs"]):
                item["history"] = inputs[cast(str, item["logical_input"])]
            result["history_complete"] = True
        return result

    def _is_closed(self) -> bool:
        return self._closed

    def _status_snapshot(self) -> tuple[dict[str, object], dict[str, str]]:
        monitor = self._monitor
        assert monitor is not None
        return self._status(), {key: monitor.identities[key].history_key for key in self._mappings}

    def _historical_status(
        self, scopes: dict[str, str], logical: tuple[str, ...], at: datetime
    ) -> dict[str, object]:
        """Compute the same metrics from an independent, bounded historical snapshot."""
        deadline = time.monotonic() + 30.0
        with SQLiteHistory.read_snapshot(self.path) as store:
            reliability = ReliabilityMonitor(store)
            health = HealthMonitor(store)
            sources: dict[str, object] = {}
            inputs: dict[str, object] = {}
            for key, scope in scopes.items():
                if time.monotonic() >= deadline:
                    raise HistoryError("Historical summary exceeded its read budget")
                sources[key] = {
                    period.value: asdict(reliability.summary(scope, period, at, self.zone))
                    for period in Period
                }
            for key in logical:
                if time.monotonic() >= deadline:
                    raise HistoryError("Historical summary exceeded its read budget")
                inputs[key] = {
                    period.value: asdict(health.summary(key, "publication", period, at, self.zone))
                    for period in Period
                }
        return {"sources": sources, "inputs": inputs}

    def _status(self) -> dict[str, object]:
        monitor = self._monitor
        assert monitor is not None
        at = self._clock
        sources = []
        for key, mapping in self._mappings.items():
            identity = monitor.identities[key]
            latest = monitor.last_successful_observation(key)
            reported = self._report_times.get(key)
            observation, _ = monitor.sources.report_evidence(key)
            calculation = observation.calculation if observation is not None else None
            if calculation is not None and observation is not None:
                latest = observation.effective_timestamp
                reported = observation.received_at
            sources.append(
                {
                    "mapping": key,
                    "physical_source": mapping.physical_source_id,
                    "integration": identity.integration,
                    "entity": identity.entity,
                    "health": monitor.current_health(key).value,
                    "expected_seconds": mapping.expected_update_interval.total_seconds()
                    if mapping.expected_update_interval
                    else None,
                    "last_observation": latest.isoformat() if latest else None,
                    "last_reported": reported.isoformat() if reported else None,
                    "last_poll_attempt": None,
                    "last_successful_poll": None,
                    "last_error": monitor.sources.calculation_reason(key)
                    if mapping.integration_domain == "calculated"
                    else None,
                    **({"calculation": calculation.to_dict()} if calculation else {}),
                    "evidence": "calculated"
                    if calculation
                    else self._recent[key][1].value
                    if key in self._recent
                    else Evidence.INSUFFICIENT.value,
                }
            )
        return {
            "revision": self.document.revision,
            "through": at.isoformat(),
            "shadow_decisions": [result.to_dict() for result in self._decisions],
            "output_arbitrations": [result.to_dict() for result in arbitrate(self._decisions)],
            # Legacy opaque domain settings are retained for explicit migration.
            # The generic engine does not silently invoke application-specific policy.
            "external_domain_review_required": [
                item.identifier for item in self.document.domains if item.enabled
            ],
            "sources": sources,
            "inputs": [
                {
                    "logical_input": item.identifier,
                    "value": resolved.value,
                    "preferred": resolved.preferred_source_id,
                    "selected": resolved.selected_source_id,
                    "fallback": resolved.fallback_active,
                    "quality": resolved.quality.value,
                    "reason": resolved.reason.value,
                    "sources": [asdict(source) for source in resolved.sources],
                    **(
                        {"calculation": resolved.observation.calculation.to_dict()}
                        if resolved.observation is not None
                        and resolved.observation.calculation is not None
                        else {}
                    ),
                }
                for item in self.document.logical_inputs
                if (resolved := monitor.result(item.identifier)) is not None
            ],
            "incidents": [record.data for record in monitor.incidents.active()][:100],
            "diagnostics": [
                {"id": row.data["diagnostic_id"], "at": from_us(row.end).isoformat()}
                for row in monitor.store.read("diagnostic")[-100:]
            ],
        }

    async def simulation(
        self, operation: str, *, target: str = "", fault: str = "", seconds: int = 0
    ) -> dict[str, object]:
        async with self._lock:
            if self._monitor is None or self._closed or self.error:
                raise ValueError("Monitoring is unavailable")
            response = await self._job(partial(self._simulation, operation, target, fault, seconds))
        self._wake()
        return response

    def _simulation(
        self, operation: str, target: str, fault: str, seconds: int
    ) -> dict[str, object]:
        monitor = self._monitor
        assert monitor is not None
        if operation == "simulate":
            if self._trial is not None:
                raise ValueError("Cancel the active simulation first")
            self._trial = Trial(
                self.document, target, Fault(fault), self._clock, seconds, self._recent
            )
            try:
                self._record_trial("activated")
            except HistoryError:
                self._trial.close()
                self._trial = None
                raise
        elif operation == "cancel_simulation":
            self._finish_trial("cancelled")
        return {
            "active": self._trial.status() if self._trial is not None else None,
            "history": [
                {**row.data, "at": from_us(row.end).isoformat()}
                for row in monitor.store.read("simulation_audit")[-20:]
            ],
        }

    def _finish_trial(self, action: str) -> None:
        if self._trial is not None:
            try:
                self._record_trial(action)
            finally:
                self._trial.close()
                self._trial = None

    def _record_trial(self, action: str) -> None:
        assert self._monitor is not None and self._trial is not None
        instant = utc_us(self._clock)
        self._monitor.store.write(
            (
                HistoryRecord(
                    "simulation_audit",
                    self._trial.target,
                    f"{instant}:{action}",
                    instant,
                    instant,
                    {
                        "action": action,
                        "target": self._trial.target,
                        "fault": self._trial.fault.value,
                    },
                ),
            )
        )

    async def acknowledge(self, incident_id: str) -> bool:
        async with self._lock:
            monitor = self._monitor
            if monitor is None or self._closed:
                return False
            accepted = await self._job(
                lambda: monitor.incidents.acknowledge(incident_id, self._clock)
            )
        self._wake()
        return accepted

    async def pause_source(self, mapping_id: str, paused: bool) -> None:
        async with self._lock:
            monitor = self._monitor
            if monitor is None or self._closed or mapping_id not in self._mappings:
                raise ValueError("Choose an enabled source")
            await self._job(partial(monitor.pause, mapping_id, self._clock, paused=paused))
        self._wake()

    async def diagnostic(self, diagnostic_id: str, *, human: bool = False) -> object:
        async with self._lock:
            monitor = self._monitor
            if monitor is None or self._closed:
                raise KeyError(diagnostic_id)
            export = monitor.diagnostics.export_text if human else monitor.diagnostics.export
            return await self._job(lambda: export(diagnostic_id))

    def preview(self, document: EDEConfiguration, mapping_id: str) -> dict[str, object]:
        mapping = next(item for item in document.source_mappings if item.identifier == mapping_id)
        contract = next(
            item for item in document.logical_inputs if item.identifier == mapping.logical_input_id
        )
        entity, _ = binding(self._registry, mapping)
        if mapping.integration_domain == "calculated":
            return {
                "entity_id": entity,
                "value": None,
                "issue": None,
                "status": "calculated_after_activation",
                "last_reported": None,
                "cached_preview": True,
            }
        instant = datetime.now(UTC)
        state = None if mapping.integration_domain == "ede_peer" else self.hass.states.get(entity)
        try:
            if mapping.integration_domain == "ede_peer":
                accepted = self.connections.accepted.get(entity)
                if (
                    accepted is None
                    or accepted.valid_until <= instant
                    or accepted.reading.spec.data_type != mapping.data_type
                    or accepted.reading.spec.unit != mapping.source_unit
                ):
                    return {
                        "entity_id": entity,
                        "value": None,
                        "issue": None,
                        "status": "peer_withheld",
                        "last_reported": None,
                        "cached_preview": True,
                    }
                report = replace(accepted.source_report(), received_at=instant)
            else:
                report, _ = state_report(mapping, state, instant)
            observation, issue = normalize_report(report, mapping, contract)
        except ContractError:
            return {"issue": "invalid_observation", "entity_id": entity}
        return {
            "entity_id": entity,
            "value": observation.normalized_value,
            "issue": issue.value if issue else None,
            "status": observation.status.value,
            "last_reported": state.last_reported.isoformat()
            if state
            else (report.observed_at.isoformat() if report.observed_at else None),
            "cached_preview": True,
        }


def runtime_for(entry: ConfigEntry) -> Runtime:
    return cast(Runtime, entry.runtime_data)
