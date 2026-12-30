"""Source health and resolved-input redundancy from explicit observations."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from enum import StrEnum
from typing import cast

from .history import HistoryRecord, HistoryStore, duration_us, utc_us
from .reliability import Confidence, Evidence, Metric, Period, period_start, scope_key
from .source_manager import EligibilityReason, ResolvedInput, SelectionReason


class HealthState(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    STALE = "stale"
    OFFLINE = "offline"
    RECOVERING = "recovering"
    PAUSED = "paused"
    UNKNOWN = "unknown"
    DISABLED = "disabled"


class HealthReason(StrEnum):
    FRESH = "fresh_evidence"
    INVALID = "invalid_evidence"
    EXPIRED = "observation_expired"
    OFFLINE_EVIDENCE = "source_unavailable"
    AUTHENTICATION_FAILURE = "authentication_failure"
    NOT_REACHABLE = "not_reachable"
    INCOMPLETE_RECOVERY = "incomplete_recovery"
    PAUSE = "monitoring_paused"
    NO_EVIDENCE = "no_evidence"
    DISABLED = "source_disabled"
    REQUEST_FAILURES = "request_failure_threshold"


class HealthLevel(StrEnum):
    INTEGRATION_INSTANCE = "integration_instance"
    DEVICE = "device"
    ENTITY = "entity"


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    physical_source_id: str
    integration: str
    entity: str
    provider_identity: str | None = None
    integration_instance: str | None = None
    device: str | None = None
    upstream: str | None = None
    integration_version: str | None = None

    @property
    def history_key(self) -> str:
        # A stable supplied identity allows an entity rename without merging replacement histories.
        return scope_key(
            self.physical_source_id,
            self.integration,
            self.integration_instance or "",
            self.provider_identity or self.entity,
        )


@dataclass(frozen=True, slots=True)
class SourceSignals:
    reachable: bool | None = None
    authenticated: bool | None = None
    available: bool | None = None
    consecutive_failed_requests: int = 0
    paused: bool = False
    availability_evidence: Evidence = Evidence.INSUFFICIENT


@dataclass(frozen=True, slots=True)
class SourceHealth:
    state: HealthState
    reason: HealthReason
    signals: SourceSignals


_NO_SIGNALS = SourceSignals()


def classify_source(
    reason: EligibilityReason,
    signals: SourceSignals = _NO_SIGNALS,
    *,
    enabled: bool = True,
    failure_threshold: int = 3,
) -> SourceHealth:
    """Classify the mapped source. Parent reachability requires its own evidence."""
    if not enabled:
        status = HealthState.DISABLED, HealthReason.DISABLED
    elif signals.paused:
        status = HealthState.PAUSED, HealthReason.PAUSE
    elif signals.authenticated is False:
        status = HealthState.OFFLINE, HealthReason.AUTHENTICATION_FAILURE
    elif signals.reachable is False:
        status = HealthState.OFFLINE, HealthReason.NOT_REACHABLE
    elif signals.available is False or reason is EligibilityReason.UNAVAILABLE:
        status = HealthState.OFFLINE, HealthReason.OFFLINE_EVIDENCE
    elif reason is EligibilityReason.STALE:
        status = HealthState.STALE, HealthReason.EXPIRED
    elif reason is EligibilityReason.RECOVERING:
        status = HealthState.RECOVERING, HealthReason.INCOMPLETE_RECOVERY
    elif signals.consecutive_failed_requests >= failure_threshold:
        status = HealthState.DEGRADED, HealthReason.REQUEST_FAILURES
    elif reason in (EligibilityReason.QUALITY, EligibilityReason.CONFIDENCE):
        status = HealthState.DEGRADED, HealthReason.INVALID
    elif reason in (
        EligibilityReason.ELIGIBLE,
        EligibilityReason.FAILOVER_DISABLED,
        EligibilityReason.SHARED_UPSTREAM,
        EligibilityReason.UPSTREAM_UNVERIFIED,
    ):
        status = HealthState.HEALTHY, HealthReason.FRESH
    else:
        status = HealthState.UNKNOWN, HealthReason.NO_EVIDENCE
    return SourceHealth(*status, signals)


@dataclass(frozen=True, slots=True)
class RedundancySummary:
    availability: Metric
    primary_utilisation: Metric
    fallback_utilisation: Metric
    redundancy_coverage: Metric
    monitored_seconds: float
    seconds_without_backup: float
    seconds_without_source: float
    failovers: int
    recoveries: int
    switches: tuple[HistoryRecord, ...]


@dataclass(slots=True)
class _Span:
    since: int
    through: int
    state: dict[str, object]


class HealthMonitor:
    """Persist bounded state durations and source switches without extrapolating across gaps."""

    def __init__(
        self, store: HistoryStore, *, maximum_gap: timedelta = timedelta(minutes=5)
    ) -> None:
        self.store = store
        self._gap = duration_us(maximum_gap)
        if self._gap < 1:
            raise ValueError("maximum monitoring gap must be positive")
        self._active: dict[tuple[str, str], _Span] = {}

    def mark_gap(self) -> None:
        self._active.clear()

    def _write(self, key: tuple[str, str], at: int, state: dict[str, object]) -> None:
        kind, scope = key
        last = self._active.get(key)
        rows = []
        if last is None:
            previous = self.store.read(kind, scope)
            if previous and at < previous[-1].end:
                raise ValueError("historical samples cannot overlap")
        else:
            delta = at - last.through
            if delta < 0:
                raise ValueError("health monitoring clock cannot go backwards")
            if delta <= self._gap:
                last.through = at
                rows.append(HistoryRecord(kind, scope, str(last.since), last.since, at, last.state))
                if state == last.state:
                    self.store.write(rows)
                    return
                if kind == "resolved" and state["selected"] != last.state["selected"]:
                    # Identical values can still change the selected source.
                    rows.append(
                        HistoryRecord(
                            "switch",
                            scope,
                            str(at),
                            at,
                            at,
                            {
                                "from": last.state["selected"],
                                "to": state["selected"],
                                "failover": state["fallback"],
                                "recovery": state["restored"],
                            },
                        )
                    )
        self._active[key] = _Span(at, at, state)
        rows.append(HistoryRecord(kind, scope, str(at), at, at, state))
        self.store.write(rows)

    def track(self, result: ResolvedInput, at: datetime) -> None:
        """Record profile availability and the distinction between known and possible redundancy."""
        eligible = [item for item in result.sources if item.reason is EligibilityReason.ELIGIBLE]
        selected = next(
            (item for item in eligible if item.physical_source_id == result.selected_source_id),
            None,
        )
        backup = result.available and len(eligible) > 1
        independent = (
            backup
            and selected is not None
            and selected.upstream_dependency_id is not None
            and any(
                other.upstream_dependency_id is not None
                and other.upstream_dependency_id != selected.upstream_dependency_id
                for other in eligible
            )
        )
        self._write(
            ("resolved", scope_key(result.logical_input_id, result.eligibility_profile.name)),
            utc_us(at),
            {
                "available": result.available,
                "selected": result.selected_source_id,
                "fallback": result.fallback_active,
                "backup": backup,
                "independent": independent,
                "restored": result.reason is SelectionReason.PREFERRED_RESTORED,
            },
        )

    def track_source(self, source: SourceIdentity, health: SourceHealth, at: datetime) -> None:
        self._write(
            ("source_health", source.history_key),
            utc_us(at),
            {
                "state": health.state.value,
                "reason": health.reason.value,
                "available": health.signals.available,
                "availability_evidence": health.signals.availability_evidence.value,
                "reachable": health.signals.reachable,
                "authenticated": health.signals.authenticated,
            },
        )

    def track_group(
        self,
        level: HealthLevel,
        identity: str,
        signals: SourceSignals,
        at: datetime,
    ) -> SourceHealth:
        """Record independently supplied parent evidence. Source faults never populate it."""
        reason = (
            EligibilityReason.ELIGIBLE
            if signals.available is True
            else EligibilityReason.AWAITING_REPORT
        )
        health = classify_source(reason, signals)
        self._write(
            ("group_health", scope_key(level.value, identity)),
            utc_us(at),
            {
                "level": level.value,
                "state": health.state.value,
                "reason": health.reason.value,
                "available": signals.available,
                "reachable": signals.reachable,
                "authenticated": signals.authenticated,
            },
        )
        return health

    def source_availability(
        self,
        source: SourceIdentity,
        period: Period,
        at: datetime,
        local_zone: tzinfo = UTC,
    ) -> Metric:
        start, end = self._window(period, at, local_zone)
        known = online = 0
        estimated = False
        for row in self.store.read("source_health", source.history_key, since=start, until=end):
            availability = row.data["available"]
            if availability is None or row.data["state"] in (
                HealthState.PAUSED,
                HealthState.DISABLED,
            ):
                continue
            elapsed = max(0, min(end, row.end) - max(start, row.start))
            known += elapsed
            estimated |= elapsed > 0 and row.data.get("availability_evidence") in (
                None,
                Evidence.INSUFFICIENT,
                Evidence.ENTITY_REPORT,
                Evidence.OWNER_POLICY_SNAPSHOT,
            )
            if availability is True:
                online += elapsed
        label = Confidence.ESTIMATED if estimated else Confidence.MEASURED
        return Metric(online, known, label if known else Confidence.UNAVAILABLE)

    def _window(self, period: Period, at: datetime, local_zone: tzinfo) -> tuple[int, int]:
        start = period_start(period, at, local_zone)
        if (floor := self.store.floor) is not None:
            start = max(start, floor)
        return start, utc_us(at)

    def summary(
        self,
        logical_id: str,
        profile: str,
        period: Period,
        at: datetime,
        local_zone: tzinfo = UTC,
    ) -> RedundancySummary:
        start, end = self._window(period, at, local_zone)
        key = scope_key(logical_id, profile)
        monitored = available = fallback = backup = independent = 0
        for row in self.store.read("resolved", key, since=start, until=end):
            elapsed = max(0, min(end, row.end) - max(start, row.start))
            monitored += elapsed
            available += elapsed if row.data["available"] else 0
            fallback += elapsed if row.data["fallback"] else 0
            backup += elapsed if row.data["backup"] else 0
            independent += elapsed if row.data["independent"] else 0
        switches = self.store.read("switch", key, since=start, until=end)
        return RedundancySummary(
            _measured(available, monitored),
            _measured(available - fallback, available),
            _measured(fallback, available),
            _measured(independent, monitored),
            monitored / 1_000_000,
            (monitored - backup) / 1_000_000,
            (monitored - available) / 1_000_000,
            sum(cast(bool, row.data["failover"]) for row in switches),
            sum(cast(bool, row.data["recovery"]) for row in switches),
            switches,
        )


def _measured(value: int, total: int) -> Metric:
    return Metric(value, total, Confidence.MEASURED if total else Confidence.UNAVAILABLE)
