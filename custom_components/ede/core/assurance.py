"""Wire source evidence, reliability, health and incidents without a host runtime."""

from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from .configuration import EDEConfiguration, load_configuration
from .contracts import Criticality, EligibilityProfile, ExpectedUpdateBehavior, LogicalInputContract
from .diagnostic import DiagnosticCapture, DiagnosticKind, DiagnosticManager
from .health import (
    HealthMonitor,
    HealthReason,
    HealthState,
    SourceIdentity,
    SourceSignals,
    classify_source,
)
from .history import HistoryRecord, HistoryStore, SQLiteHistory, duration_us, from_us, utc_us
from .incidents import (
    DEFAULT_NOTIFICATION_POLICY,
    Category,
    Correlation,
    Finding,
    IncidentContext,
    IncidentManager,
    NotificationPolicy,
    Severity,
)
from .normalization import ReportIssue, SourceReport
from .observation import ObservationStatus, QualityClassification
from .reliability import (
    Cadence,
    DeliveryReport,
    Evidence,
    Period,
    PollScope,
    ReliabilityMonitor,
    ReliabilitySummary,
    scope_key,
)
from .rules import ShadowDecision, evaluate_resolved
from .source_manager import EligibilityReason, ResolvedInput, SelectionReason, SourceManager


class Assurance:
    """Portable, single-writer coordinator. Host supplies arrival and heartbeat times."""

    def __init__(
        self,
        configuration: EDEConfiguration,
        store: HistoryStore,
        at: datetime,
        *,
        identities: Mapping[str, SourceIdentity] | None = None,
        notification_policy: NotificationPolicy = DEFAULT_NOTIFICATION_POLICY,
        profiles: Iterable[EligibilityProfile] = (),
    ) -> None:
        self.configuration = configuration
        self.store = store
        self._owns_store = False
        self.incidents = IncidentManager(store, notification_policy)
        self.diagnostics = DiagnosticManager(store)
        utc_us(at)
        self._clock = at.astimezone(UTC)
        self._identities = dict(identities or {})
        self._profiles = tuple(profiles)
        self._gap = configuration.assurance.maximum_gap
        self.reliability = ReliabilityMonitor(store, maximum_gap=self._gap)
        self.health = HealthMonitor(store, maximum_gap=self._gap)
        self._maintenance: frozenset[str] = frozenset()
        self._suspended = False
        self._retired: frozenset[str] = frozenset()
        self._dependency: dict[str, Correlation] = {}
        self._previous: dict[tuple[str, str], ResolvedInput] = {}
        self._last_source_health: dict[str, HealthState] = {}
        self._reliability_cache: dict[str, tuple[datetime, ReliabilitySummary]] = {}
        self._reported: set[str] = set()
        self._signals: dict[str, SourceSignals] = {}
        self._configure(configuration)
        self._sample(self._clock)

    @classmethod
    def open(
        cls,
        configuration: EDEConfiguration,
        path: Path | str,
        at: datetime,
        *,
        identities: Mapping[str, SourceIdentity] | None = None,
        notification_policy: NotificationPolicy = DEFAULT_NOTIFICATION_POLICY,
    ) -> Assurance:
        options = configuration.assurance
        store = SQLiteHistory(
            path, retention=timedelta(days=options.retention_days), max_records=options.max_records
        )
        try:
            result = cls(
                configuration,
                store,
                at,
                identities=identities,
                notification_policy=notification_policy,
            )
            result._owns_store = True
            return result
        except Exception:
            store.close()
            raise

    def _configure(self, configuration: EDEConfiguration) -> None:
        self.configuration = configuration
        self.sources = SourceManager(configuration, self._profiles)
        self._contracts = {item.identifier: item for item in configuration.logical_inputs}
        self._mappings = {item.identifier: item for item in configuration.source_mappings}
        self.identities = {
            item.identifier: self._identities.get(
                item.identifier,
                SourceIdentity(
                    item.physical_source_id,
                    item.integration_domain,
                    item.entity_id,
                    upstream=item.upstream_dependency_id,
                ),
            )
            for item in configuration.source_mappings
        }
        self._reported.clear()
        self._signals.clear()
        for mapping_id, mapping in self._mappings.items():
            if not mapping.enabled:
                continue
            scope = self.identities[mapping_id].history_key
            if (previous := self.store.get("monitoring_pause", scope, "pause")) and previous.data[
                "paused"
            ]:
                self._signals[mapping_id] = SourceSignals(paused=True)
                self.sources.set_calculation_paused(mapping_id, True, self._clock)
                continue
            self._start_epoch(mapping_id, self._clock)

    def _start_epoch(self, mapping_id: str, at: datetime) -> None:
        self.reliability.start(
            self.identities[mapping_id].history_key,
            at,
            self._cadence(mapping_id),
            self.configuration.revision,
        )

    def __enter__(self) -> Assurance:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_store and isinstance(self.store, SQLiteHistory):
            self.store.close()

    def suspend(self, at: datetime) -> None:
        """End observation coverage immediately on a known interruption."""
        self.advance(at)
        for identity in self.identities.values():
            self.reliability.pause(identity.history_key, at)
        self.health.mark_gap()
        self._previous.clear()
        self._reported.clear()
        self.sources = SourceManager(self.configuration, self._profiles)
        self._suspended = True

    def resume(self, at: datetime) -> None:
        utc_us(at)
        if not self._suspended or at < self._clock:
            raise ValueError("resume requires a suspended monitor and a forward clock")
        self._clock = at.astimezone(UTC)
        self._suspended = False
        for key, mapping in self._mappings.items():
            signals = self._signals.get(key, SourceSignals())
            self._signals[key] = SourceSignals(paused=signals.paused)
            if signals.paused and mapping.enabled:
                self.sources.set_calculation_paused(key, True, at)
            if mapping.enabled and not signals.paused:
                self._start_epoch(key, at)
        self._sample(self._clock)

    def current_health(self, mapping_id: str) -> HealthState:
        return self._last_source_health.get(mapping_id, HealthState.UNKNOWN)

    def last_successful_observation(self, mapping_id: str) -> datetime | None:
        row = self.store.get("source_last", self.identities[mapping_id].history_key, "observation")
        return from_us(row.end) if row else None

    def _cadence(self, mapping_id: str) -> Cadence:
        mapping = self._mappings[mapping_id]
        retained = self.store.get(
            "cadence_override", self.identities[mapping_id].history_key, "nominal"
        )
        if retained is not None and retained.data["revision"] == self.configuration.revision:
            interval_us = cast(int | None, retained.data["interval"])
            return Cadence(
                timedelta(microseconds=interval_us) if interval_us is not None else None,
                timedelta(microseconds=cast(int, retained.data["jitter"])),
                Evidence(cast(str, retained.data["evidence"])),
            )
        behavior = self._contracts[mapping.logical_input_id].expected_update_behavior
        if behavior is ExpectedUpdateBehavior.ON_DEMAND:
            return Cadence(None)
        interval = mapping.expected_update_interval
        # A configured interval is an explicit expectation even when the domain has a generic
        # event-driven default. A push source without an interval has no expected slots.
        return Cadence(
            interval, interval / 10 if interval else timedelta(0), Evidence.ENTITY_REPORT
        )

    def set_cadence(self, mapping_id: str, cadence: Cadence, at: datetime) -> None:
        """Authorise a new service expectation. Poll backoff uses scheduled_poll instead."""
        self.advance(at)
        if (
            not self._mappings[mapping_id].enabled
            or self._signals.get(mapping_id, SourceSignals()).paused
        ):
            raise ValueError("enable monitoring before changing its cadence")
        scope = self.identities[mapping_id].history_key
        instant = utc_us(at)
        with self.store.transaction():
            self.reliability.start(scope, at, cadence, self.configuration.revision)
            self.store.write(
                (
                    HistoryRecord(
                        "cadence_override",
                        scope,
                        "nominal",
                        instant,
                        instant,
                        {
                            "interval": duration_us(cadence.interval)
                            if cadence.interval is not None
                            else None,
                            "jitter": duration_us(cadence.jitter),
                            "evidence": cadence.evidence.value,
                            "revision": self.configuration.revision,
                        },
                    ),
                )
            )

    def reconfigure(
        self,
        configuration: EDEConfiguration,
        at: datetime,
        *,
        identities: Mapping[str, SourceIdentity] | None = None,
    ) -> None:
        """Activate a validated revision, starting with fresh source evidence."""
        configuration = load_configuration(configuration.to_dict(), previous=self.configuration)
        self.advance(at)
        for identity in self.identities.values():
            self.reliability.pause(identity.history_key, at)
        self._retired = frozenset(self._mappings) - {
            item.identifier for item in configuration.source_mappings if item.enabled
        }
        self._identities = dict(identities or {})
        self._previous.clear()
        self._last_source_health.clear()
        self._dependency.clear()
        options = configuration.assurance
        if options.maximum_gap != self._gap:
            self._gap = options.maximum_gap
            self.reliability = ReliabilityMonitor(self.store, maximum_gap=self._gap)
            self.health = HealthMonitor(self.store, maximum_gap=self._gap)
        if self._owns_store and isinstance(self.store, SQLiteHistory):
            self.store.retention = timedelta(days=options.retention_days)
            self.store.max_records = options.max_records
        self._configure(configuration)
        self._sample(self._clock)
        self._retired = frozenset()

    def advance(self, at: datetime) -> None:
        """Confirm continuous monitoring up to a tick, expiring evidence at its actual deadline."""
        utc_us(at)
        if self._suspended:
            raise ValueError("resume monitoring before advancing assurance")
        at = at.astimezone(UTC)
        if at < self._clock:
            raise ValueError("assurance clock cannot go backwards")
        if at == self._clock:
            return
        if at - self._clock > self._gap:
            self.health.mark_gap()
            self.sources = SourceManager(self.configuration, self._profiles)
            self._reported.clear()
            self._previous.clear()
            self._last_source_health.clear()
            self._dependency.clear()
            self._signals = {
                key: SourceSignals(paused=value.paused) for key, value in self._signals.items()
            }
        else:
            while (expiry := self.sources.next_expiry()) is not None and expiry < at:
                self._sample(expiry)
        self._clock = at
        self._sample(at)

    def pause(self, mapping_id: str, at: datetime, *, paused: bool = True) -> None:
        self.advance(at)
        identity = self.identities[mapping_id]
        # One physical source may feed several logical mappings. Pause its whole evidence stream.
        for key, mapped in self.identities.items():
            if mapped.history_key != identity.history_key:
                continue
            self._signals[key] = replace(self._signals.get(key, SourceSignals()), paused=paused)
            self.sources.set_calculation_paused(key, paused, at)
            if paused and self._mappings[key].enabled:
                self.sources.invalidate(key, at)
        now = utc_us(at)
        self.store.write(
            (
                HistoryRecord(
                    "monitoring_pause",
                    identity.history_key,
                    "pause",
                    now,
                    now,
                    {
                        "paused": paused,
                    },
                ),
            )
        )
        if paused:
            self.reliability.pause(identity.history_key, at)
        elif self._mappings[mapping_id].enabled:
            self._start_epoch(mapping_id, at)
        self._sample(self._clock)

    def set_maintenance(self, subjects: frozenset[str], at: datetime) -> None:
        self._maintenance = subjects
        self.advance(at)
        self._sample(self._clock)

    def set_dependency_failure(
        self, upstream: str, at: datetime, relation: Correlation | None
    ) -> None:
        self.advance(at)
        if relation is None:
            self._dependency.pop(upstream, None)
        else:
            self._dependency[upstream] = relation
        self._sample(self._clock)

    def source_signals(self, mapping_id: str, at: datetime, signals: SourceSignals) -> None:
        self.advance(at)
        previous = self._signals.get(mapping_id, SourceSignals())
        self._signals[mapping_id] = replace(signals, paused=previous.paused)
        if self._mappings[mapping_id].enabled and False in (
            signals.available,
            signals.authenticated,
            signals.reachable,
        ):
            self.sources.invalidate(mapping_id, at)
        self._reported.add(mapping_id)
        self._sample(self._clock)

    def poll(
        self,
        mapping_id: str,
        at: datetime,
        request_id: str,
        *,
        success: bool,
        channel: PollScope = PollScope.TELEMETRY,
    ) -> bool:
        self.advance(at)
        identity = self.identities[mapping_id]
        accepted = self.reliability.poll(
            identity.history_key, at, request_id, success=success, channel=channel
        )
        if accepted and channel is PollScope.TELEMETRY:
            state = self._signals.get(mapping_id, SourceSignals())
            self._signals[mapping_id] = replace(
                state,
                consecutive_failed_requests=0 if success else state.consecutive_failed_requests + 1,
            )
            self._remember(identity.history_key, "poll", at)
            self._sample(self._clock)
        return accepted

    def report(
        self,
        mapping_id: str,
        report: SourceReport,
        *,
        evidence: Evidence,
        report_id: str | None = None,
    ) -> bool:
        self.advance(report.received_at)
        mapping = self._mappings[mapping_id]
        if not mapping.enabled:
            return False
        signals = self._signals.get(mapping_id, SourceSignals())
        if signals.paused:
            return False
        identity = self.identities[mapping_id]
        scope = identity.history_key
        # A known offline/authentication failure remains authoritative until separately cleared.
        if not report.cached and False in (signals.reachable, signals.authenticated):
            return False
        saved_scope = scope_key(scope, mapping_id)
        if (
            not report.cached
            and report.status is ObservationStatus.AVAILABLE
            and report.observed_at is not None
            and (saved := self.store.get("source_last", saved_scope, "provider_watermark"))
            is not None
            and utc_us(report.observed_at) <= saved.end
        ):
            return False
        accepted = self.sources.ingest(mapping_id, report)
        observation, issue = self.sources.report_evidence(mapping_id)
        if not accepted and not report.cached:
            return False
        usable = (
            accepted
            and observation is not None
            and observation.status is ObservationStatus.AVAILABLE
        )
        usable = usable and report.quality in (
            QualityClassification.VALID,
            QualityClassification.VERIFIED,
        )
        self.reliability.observe(
            scope,
            DeliveryReport(
                report.received_at,
                evidence,
                usable,
                report.observed_at,
                report.cached,
                report_id,
            ),
        )
        if not accepted:
            return False
        if usable:
            self._remember(scope, "observation", report.observed_at or report.received_at)
            if report.observed_at is not None:
                self._remember(saved_scope, "provider_watermark", report.observed_at)
        self._reported.add(mapping_id)
        self._signals[mapping_id] = replace(
            signals,
            available={
                ObservationStatus.AVAILABLE: True,
                ObservationStatus.UNAVAILABLE: False,
                ObservationStatus.UNKNOWN: None,
            }[report.status],
            availability_evidence=evidence,
        )
        self._sample(self._clock)
        if issue is not None and issue is not ReportIssue.CACHED:
            self._diagnose(
                mapping_id, DiagnosticKind(issue.value), self._clock, report.value, report.unit
            )
        return True

    def _remember(self, scope: str, kind: str, at: datetime) -> None:
        now = utc_us(at)
        old = self.store.get("source_last", scope, kind)
        if old is None or now >= old.end:
            self.store.write((HistoryRecord("source_last", scope, kind, now, now, {}),))

    def _last(self, scope: str, kind: str) -> str | None:
        observation = self.store.get("source_last", scope, kind)
        return from_us(observation.end).isoformat() if observation else None

    def result(self, logical_id: str, profile: str = "publication") -> ResolvedInput:
        return self.sources.resolve(logical_id, self._clock, profile)

    def shadow_decisions(self, at: datetime) -> tuple[ShadowDecision, ...]:
        """Evaluate loaded rules on retained observations without publishing or acting."""
        return evaluate_resolved(
            self.configuration.rules,
            lambda key: self.sources.resolve(key, at, "publication"),
            at,
            self.configuration.revision,
        )

    def _sample(self, at: datetime) -> None:
        snapshots = self.sources.snapshots(at)
        findings: list[Finding] = []
        updates: list[tuple[str, DiagnosticKind]] = []
        old_alerts = {
            cast(str, row.data["subject"])
            for row in self.incidents.active("assurance")
            if row.data["notified"] is not None
        }
        with self.store.transaction():
            for key, mapping in self._mappings.items():
                if mapping.integration_domain == "calculated":
                    observation, _ = self.sources.report_evidence(key)
                    if observation is not None and observation.calculation is not None:
                        self._reported.add(key)
            for result in snapshots:
                self.health.track(result, at)
                if result.eligibility_profile.name == "publication":
                    self._input_findings(result, at, findings)
            default = {
                candidate.mapping_id: candidate
                for result in snapshots
                if result.eligibility_profile.name == "default"
                for candidate in result.sources
            }
            for mapping_id, mapping in self._mappings.items():
                identity = self.identities[mapping_id]
                signals = self._signals.get(mapping_id, SourceSignals())
                if mapping.enabled and not signals.paused:
                    self.reliability.advance(identity.history_key, at)
                candidate = default.get(mapping_id)
                reason = candidate.reason if candidate else EligibilityReason.AWAITING_REPORT
                health = classify_source(
                    reason,
                    signals,
                    enabled=mapping.enabled,
                    failure_threshold=self.configuration.assurance.failure_threshold,
                )
                self.health.track_source(identity, health, at)
                earlier = self._last_source_health.get(mapping_id)
                self._last_source_health[mapping_id] = health.state
                if health.state is HealthState.STALE and earlier is not HealthState.STALE:
                    updates.append((mapping_id, DiagnosticKind.STALE))
                prior_bad = earlier in (
                    HealthState.DEGRADED,
                    HealthState.OFFLINE,
                    HealthState.STALE,
                    HealthState.RECOVERING,
                )
                if (
                    (prior_bad or mapping_id in old_alerts)
                    and health.state is HealthState.HEALTHY
                    and identity.physical_source_id not in self._maintenance
                    and identity.upstream not in self._maintenance
                ):
                    self.incidents.observe(
                        "assurance",
                        Finding(
                            Category.SOURCE_RECOVERED,
                            mapping_id,
                            Severity.INFO,
                            IncidentContext(
                                physical_source=identity.physical_source_id,
                                health_state=health.state,
                            ),
                        ),
                        at,
                        notify=mapping_id not in old_alerts,
                    )
                category = {
                    HealthState.DEGRADED: Category.SOURCE_DEGRADED,
                    HealthState.STALE: Category.SOURCE_STALE,
                    HealthState.OFFLINE: Category.SOURCE_OFFLINE,
                }.get(health.state)
                if health.reason is HealthReason.AUTHENTICATION_FAILURE:
                    category = Category.AUTHENTICATION
                issue = candidate.report_issue if candidate else None
                if category is Category.SOURCE_DEGRADED and issue is not None:
                    category = (
                        Category.UNEXPECTED
                        if issue is ReportIssue.UNEXPECTED_CATEGORY
                        else Category.INVALID_MEASUREMENT
                    )
                if category is not None:
                    findings.append(
                        self._source_finding(
                            mapping_id, category, health.state, health.reason, at, issue
                        )
                    )
            self._preserve_unobserved_findings(findings)
            self.incidents.reconcile(
                "assurance",
                tuple(findings),
                at,
                maintenance=self._maintenance
                | {
                    key
                    for key, identity in self.identities.items()
                    if identity.physical_source_id in self._maintenance
                },
                quiet_resolution=self._retired
                | {key for key, signal in self._signals.items() if signal.paused},
            )
            for mapping_id, kind in updates:
                self._diagnose(mapping_id, kind, at)
            self.store.prune(at)

    def _preserve_unobserved_findings(self, findings: list[Finding]) -> None:
        """Do not manufacture a recovery when prior source evidence is missing on restart."""
        known = {item.key for item in findings}
        for row in self.incidents.active("assurance"):
            subject = cast(str, row.data["subject"])
            category = Category(cast(str, row.data["category"]))
            if category is Category.SHARED_FAILURE or row.key in known:
                continue
            mapping = self._mappings.get(subject)
            recovering = self._last_source_health.get(subject) is HealthState.RECOVERING
            unobserved = (
                mapping is not None
                and mapping.enabled
                and (recovering or subject not in self._reported)
            )
            if self._signals.get(subject, SourceSignals()).paused:
                unobserved = False
            if subject in self._contracts:
                related = [
                    key
                    for key, item in self._mappings.items()
                    if item.enabled and item.logical_input_id == subject
                ]
                unobserved = bool(related) and not any(key in self._reported for key in related)
            if not unobserved:
                continue
            context = _restore_context(cast(dict[str, object], row.data["context"]))
            identity = self.identities.get(subject)
            findings.append(
                Finding(
                    category,
                    subject,
                    Severity(cast(str, row.data["severity"])),
                    replace(context, health_state=HealthState.RECOVERING)
                    if recovering
                    else context,
                    identity.upstream if identity else None,
                    Correlation(cast(str, row.data["correlation"])),
                )
            )

    def _source_finding(
        self,
        mapping_id: str,
        category: Category,
        health: HealthState,
        reason: HealthReason,
        at: datetime,
        issue: ReportIssue | None,
    ) -> Finding:
        identity, mapping = self.identities[mapping_id], self._mappings[mapping_id]
        result = self.sources.resolve(mapping.logical_input_id, at, "publication")
        contract = self._contracts[mapping.logical_input_id]
        metrics = self._reliability_summary(identity.history_key, at)
        return Finding(
            category,
            mapping_id,
            Severity.CRITICAL
            if not result.available and contract.criticality is Criticality.CRITICAL
            else Severity.WARNING,
            IncidentContext(
                identity.integration,
                identity.integration_instance,
                identity.physical_source_id,
                identity.entity,
                self._last(identity.history_key, "poll"),
                self._last(identity.history_key, "observation"),
                issue.value if issue is not None else reason.value,
                health,
                metrics.delivery.percent,
                (result.logical_input_id,),
                contract.dependent_rules,
                backup_available=_backup(result),
                active_fallback=result.selected_source_id if result.fallback_active else None,
                operational_impact="resolved_input_available"
                if result.available
                else "resolved_input_unavailable",
                reliability_evidence=metrics.delivery.confidence.value,
                request_success=metrics.request_success.percent,
                monitoring_coverage=metrics.coverage.percent,
            ),
            identity.upstream,
            self._dependency.get(identity.upstream or "", Correlation.UNKNOWN),
        )

    def _reliability_summary(self, scope: str, at: datetime) -> ReliabilitySummary:
        old = self._reliability_cache.get(scope)
        if old and at - old[0] < timedelta(minutes=5):
            return old[1]
        summary = self.reliability.summary(scope, Period.DAYS_30, at)
        self._reliability_cache[scope] = (at, summary)
        return summary

    def _input_findings(self, result: ResolvedInput, at: datetime, findings: list[Finding]) -> None:
        logical_id = result.logical_input_id
        key = logical_id, result.eligibility_profile.name
        previous = self._previous.get(key)
        self._previous[key] = result
        if not any(item.mapping_id in self._reported for item in result.sources):
            return
        contract = self._contracts[logical_id]
        severity = (
            Severity.CRITICAL if contract.criticality is Criticality.CRITICAL else Severity.WARNING
        )
        backup = _backup(result)
        context = IncidentContext(
            logical_inputs=(logical_id,),
            affected_rules=contract.dependent_rules,
            backup_available=backup,
            active_fallback=result.selected_source_id if result.fallback_active else None,
            operational_impact="resolved_input_available"
            if result.available
            else "resolved_input_unavailable",
        )
        if not result.available:
            findings.append(Finding(Category.INPUT_UNAVAILABLE, logical_id, severity, context))
            if len(result.sources) > 1:
                findings.append(Finding(Category.NO_FALLBACK, logical_id, severity, context))
        elif len(result.sources) > 1 and not backup:
            findings.append(
                Finding(Category.REDUNDANCY_LOST, logical_id, Severity.WARNING, context)
            )
        if result.conflicts:
            findings.append(Finding(Category.SOURCE_CONFLICT, logical_id, severity, context))
            if previous is None or result.conflicts != previous.conflicts:
                self.diagnostics.capture(
                    DiagnosticCapture(
                        DiagnosticKind.SOURCE_CONFLICT,
                        at,
                        self.configuration.revision,
                        contract,
                        result=result,
                        observation=result.observation,
                    )
                )
        if logical_id in self._maintenance:
            return
        if result.fallback_active and (previous is None or not previous.fallback_active):
            self.incidents.observe(
                "assurance", Finding(Category.FAILOVER, logical_id, Severity.INFO, context), at
            )
        if result.reason is SelectionReason.PREFERRED_RESTORED and (
            previous is None or previous.reason is not SelectionReason.PREFERRED_RESTORED
        ):
            self.incidents.observe(
                "assurance",
                Finding(Category.PREFERRED_RESTORED, logical_id, Severity.INFO, context),
                at,
            )

    def _diagnose(
        self,
        mapping_id: str,
        kind: DiagnosticKind,
        at: datetime,
        raw: object = None,
        reported_unit: str | None = None,
    ) -> None:
        identity = self.identities[mapping_id]
        contract: LogicalInputContract = self._contracts[
            self._mappings[mapping_id].logical_input_id
        ]
        observation, _ = self.sources.report_evidence(mapping_id)
        incident = next(
            (
                row
                for row in self.incidents.active("assurance")
                if row.data["subject"] == mapping_id
            ),
            None,
        )
        self.diagnostics.capture(
            DiagnosticCapture(
                kind,
                at,
                self.configuration.revision,
                contract,
                source=identity,
                observation=observation,
                result=self.sources.resolve(contract.identifier, at, "publication"),
                health=self._last_source_health.get(mapping_id),
                incident_id=cast(str, incident.data["incident_id"]) if incident else None,
                raw_input=raw,
                attributes={"unit": reported_unit} if reported_unit is not None else None,
            )
        )


def _backup(result: ResolvedInput) -> bool:
    return (
        result.available
        and sum(candidate.reason is EligibilityReason.ELIGIBLE for candidate in result.sources) > 1
    )


def _restore_context(data: dict[str, object]) -> IncidentContext:
    fields = dict(data)
    for key in ("logical_inputs", "affected_rules", "affected_sources"):
        fields[key] = tuple(cast(list[str], data[key]))
    health = cast(str | None, data["health_state"])
    fields["health_state"] = HealthState(health) if health else None
    # The local store belongs to this versioned dataclass and contains its field names.
    return IncidentContext(**fields)  # type: ignore[arg-type]
