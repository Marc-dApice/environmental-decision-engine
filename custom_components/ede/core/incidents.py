"""Persistent incident lifecycle and local notification outbox."""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol, cast

from .health import HealthState
from .history import HistoryRecord, HistoryStore, duration_us, from_us, utc_us
from .reliability import scope_key

INCIDENT_EVENT = "ede_incident"
NOTIFICATION_VERSION = 1


class Category(StrEnum):
    SOURCE_DEGRADED = "source_degraded"
    SOURCE_STALE = "source_stale"
    SOURCE_OFFLINE = "source_offline"
    AUTHENTICATION = "authentication_failure"
    SOURCE_CONFLICT = "source_conflict"
    INPUT_UNAVAILABLE = "logical_input_unavailable"
    NO_FALLBACK = "no_eligible_fallback"
    REDUNDANCY_LOST = "redundancy_lost"
    FAILOVER = "failover_initiated"
    SOURCE_RECOVERED = "source_recovered"
    PREFERRED_RESTORED = "preferred_source_restored"
    UNEXPECTED = "unexpected_input"
    INVALID_MEASUREMENT = "invalid_measurement"
    SHARED_FAILURE = "shared_dependency_failure"
    RULE_FAILURE = "rule_evaluation_failure"
    EXECUTION_FAILURE = "execution_failure"
    UNCONFIRMED = "execution_unconfirmed"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class Correlation(StrEnum):
    CONFIRMED = "confirmed_shared_failure"
    PROBABLE = "probable_shared_failure"
    INDEPENDENT = "independent_failure"
    UNKNOWN = "unknown_relationship"


class EventType(StrEnum):
    OPENED = "opened"
    UPDATED = "updated"
    ESCALATED = "escalated"
    ACKNOWLEDGED = "acknowledged"
    REMINDER = "reminder"
    RESOLVED = "resolved"
    OBSERVED = "observed"


@dataclass(frozen=True, slots=True)
class IncidentContext:
    integration: str | None = None
    integration_instance: str | None = None
    physical_source: str | None = None
    entity: str | None = None
    last_poll_attempt: str | None = None
    last_successful_observation: str | None = None
    error_code: str | None = None
    health_state: HealthState | None = None
    reliability: float | None = None
    logical_inputs: tuple[str, ...] = ()
    affected_rules: tuple[str, ...] = ()
    affected_sources: tuple[str, ...] = ()
    backup_available: bool | None = None
    active_fallback: str | None = None
    operational_impact: str | None = None
    reliability_evidence: str | None = None
    request_success: float | None = None
    monitoring_coverage: float | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    category: Category
    subject: str
    severity: Severity
    context: IncidentContext = IncidentContext()
    dependency: str | None = None
    correlation: Correlation = Correlation.UNKNOWN

    @property
    def key(self) -> str:
        return scope_key(self.category.value, self.subject)


@dataclass(frozen=True, slots=True)
class NotificationPolicy:
    escalation_after: timedelta | None = timedelta(hours=2)
    reminder_after: timedelta | None = timedelta(hours=4)
    notify_recovery: bool = True
    destinations: tuple[str, ...] = ()
    severity_overrides: tuple[tuple[Category, Severity], ...] = ()

    def __post_init__(self) -> None:
        if any(
            item is not None and item <= timedelta(0)
            for item in (
                self.escalation_after,
                self.reminder_after,
            )
        ):
            raise ValueError("incident intervals must be positive")


@dataclass(frozen=True, slots=True)
class NotificationEvent:
    event_id: str
    payload: dict[str, object]
    destinations: tuple[str, ...]


class NotificationSink(Protocol):
    def publish(self, event: NotificationEvent) -> None: ...


DEFAULT_NOTIFICATION_POLICY = NotificationPolicy()


class SimulatedNotificationSink:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def publish(self, event: NotificationEvent) -> None:
        self.events.append(event)


def _severity(value: str) -> int:
    return (Severity.INFO, Severity.WARNING, Severity.CRITICAL).index(Severity(value))


def _message(category: Category) -> str:
    """Fixed local text. Provider-supplied exception strings never enter notifications."""
    return category.value.replace("_", " ").capitalize()


def _aggregate(dependency: str, members: list[Finding]) -> Finding:
    impacts = [member.context for member in members]
    confirmed = any(member.correlation is Correlation.CONFIRMED for member in members)
    return Finding(
        Category.SHARED_FAILURE,
        dependency,
        max((member.severity for member in members), key=_severity),
        IncidentContext(
            logical_inputs=tuple(
                sorted({item for impact in impacts for item in impact.logical_inputs})
            ),
            affected_rules=tuple(
                sorted({item for impact in impacts for item in impact.affected_rules})
            ),
            affected_sources=tuple(sorted({member.subject for member in members})),
            operational_impact="multiple_sources_affected",
        ),
        correlation=Correlation.CONFIRMED if confirmed else Correlation.PROBABLE,
    )


class IncidentManager:
    """Reconcile active findings and queue deduplicated portable notifications."""

    def __init__(
        self, store: HistoryStore, policy: NotificationPolicy = DEFAULT_NOTIFICATION_POLICY
    ) -> None:
        self.store, self.policy = store, policy

    def active(self, scope: str | None = None) -> tuple[HistoryRecord, ...]:
        return self.store.read("incident_active", scope)

    def reconcile(
        self,
        scope: str,
        findings: tuple[Finding, ...],
        at: datetime,
        *,
        maintenance: frozenset[str] = frozenset(),
        quiet_resolution: frozenset[str] = frozenset(),
    ) -> None:
        """Reconcile one independently owned finding set (e.g. all source findings)."""
        instant = utc_us(at)
        current = {item.key: item for item in findings}
        if len(current) != len(findings):
            raise ValueError("duplicate incident finding")
        active = {item.key: item for item in self.active(scope)}
        if any(record.end > instant for record in active.values()):
            raise ValueError("incident clock cannot go backwards")
        groups: dict[str, list[Finding]] = {}
        for item in findings:
            if item.dependency is not None and item.correlation in (
                Correlation.CONFIRMED,
                Correlation.PROBABLE,
            ):
                groups.setdefault(item.dependency, []).append(item)
        parents: dict[str, str] = {}
        for dependency, members in groups.items():
            if len({member.subject for member in members}) < 2:
                continue
            parent = _aggregate(dependency, members)
            current[parent.key] = parent
            parent_start = active[parent.key].start if parent.key in active else instant
            group_id = scope_key(scope, parent.key, str(parent_start))
            parents.update((member.key, group_id) for member in members)
        overrides = dict(self.policy.severity_overrides)
        with self.store.transaction():
            for key, item in current.items():
                old = active.get(key)
                first = old.start if old else instant
                notified = cast(int | None, old.data["notified"]) if old else None
                ack = bool(old and old.data["ack"])
                severity = overrides.get(item.category, item.severity)
                if (
                    severity is Severity.WARNING
                    and self.policy.escalation_after is not None
                    and instant - first >= duration_us(self.policy.escalation_after)
                ):
                    severity = Severity.CRITICAL
                parent_id = parents.get(key)
                context = asdict(item.context)
                # Errors in this interface are identifiers from EDE, not free-form provider strings.
                context["error_code"] = _safe_code(item.context.error_code)
                data: dict[str, object] = {
                    "incident_id": scope_key(scope, key, str(first)),
                    "category": item.category.value,
                    "subject": item.subject,
                    "severity": severity.value,
                    "context": context,
                    "parent_id": parent_id,
                    "correlation": item.correlation.value,
                    "ack": ack,
                    "notified": notified,
                }
                impact = (
                    "logical_inputs",
                    "affected_sources",
                    "operational_impact",
                    "active_fallback",
                )
                signature = [
                    severity.value,
                    parent_id,
                    item.correlation.value,
                    *(
                        list(context[name]) if isinstance(context[name], tuple) else context[name]
                        for name in impact
                    ),
                ]
                last_signature = old.data.get("notified_signature") if old else None
                data["notified_signature"] = last_signature
                event = None
                if notified is None:
                    event = EventType.OPENED
                elif last_signature != signature and not ack and old is not None:
                    last_severity = (
                        last_signature[0]
                        if isinstance(last_signature, list)
                        else old.data["severity"]
                    )
                    event = (
                        EventType.ESCALATED
                        if _severity(severity) > _severity(cast(str, last_severity))
                        else EventType.UPDATED
                    )
                elif (
                    not ack
                    and self.policy.reminder_after is not None
                    and instant - notified >= duration_us(self.policy.reminder_after)
                ):
                    event = EventType.REMINDER
                record = HistoryRecord("incident_active", scope, key, first, instant, data)
                if (
                    event is not None
                    and not ack
                    and parent_id is None
                    and item.subject not in maintenance
                    and item.dependency not in maintenance
                ):
                    self._emit(record, event, instant)
                    data["notified"] = instant
                    data["notified_signature"] = signature
                self.store.write((record,))
            for key in active.keys() - current.keys():
                old = active[key]
                self.store.write(
                    (
                        HistoryRecord(
                            "incident_closed",
                            scope,
                            cast(str, old.data["incident_id"]),
                            old.start,
                            instant,
                            old.data,
                        ),
                    )
                )
                if (
                    self.policy.notify_recovery
                    and old.data["notified"] is not None
                    and old.data["subject"] not in maintenance
                    and old.data["subject"] not in quiet_resolution
                ):
                    self._emit(old, EventType.RESOLVED, instant)
                self.store.delete(old.kind, scope, key)

    def acknowledge(self, incident_id: str, at: datetime) -> bool:
        instant = utc_us(at)
        for active in self.active():
            if active.data["incident_id"] != incident_id or active.data["ack"]:
                continue
            if instant < active.end:
                raise ValueError("incident acknowledgement precedes the recorded state")
            self.store.write(
                (
                    HistoryRecord(
                        active.kind,
                        active.scope,
                        active.key,
                        active.start,
                        instant,
                        active.data | {"ack": True},
                    ),
                    HistoryRecord(
                        "incident_ack",
                        active.scope,
                        incident_id,
                        instant,
                        instant,
                        {
                            "incident_id": incident_id,
                            "event_type": EventType.ACKNOWLEDGED.value,
                        },
                    ),
                )
            )
            return True
        return False

    def observe(self, scope: str, finding: Finding, at: datetime, *, notify: bool = True) -> None:
        """Queue a deduplicated point transition such as preferred-source recovery."""
        instant = utc_us(at)
        key = scope_key(scope, finding.key, str(instant))
        if self.store.get("incident_transition", scope, key) is not None:
            return
        record = HistoryRecord(
            "incident_transition",
            scope,
            key,
            instant,
            instant,
            {
                "incident_id": key,
                "category": finding.category.value,
                "severity": finding.severity.value,
                "correlation": finding.correlation.value,
                "parent_id": None,
                "context": asdict(finding.context),
            },
        )
        with self.store.transaction():
            self.store.write((record,))
            if notify:
                self._emit(record, EventType.OBSERVED, instant)

    def _emit(self, record: HistoryRecord, event: EventType, at: int) -> None:
        category = Category(cast(str, record.data["category"]))
        key = scope_key(cast(str, record.data["incident_id"]), event.value, str(at))
        payload: dict[str, object] = dict(cast(dict[str, object], record.data["context"]))
        payload["error_code"] = _safe_code(cast(str | None, payload.get("error_code")))
        payload.update(
            {
                "event": INCIDENT_EVENT,
                "version": NOTIFICATION_VERSION,
                "event_id": key,
                "incident_id": record.data["incident_id"],
                "event_type": event.value,
                "category": category.value,
                "severity": record.data["severity"],
                "correlation": record.data["correlation"],
                "parent_id": record.data["parent_id"],
                "message": _message(category),
                "sanitised_error_message": _message(category) if payload["error_code"] else None,
                "recovered": event is EventType.RESOLVED
                or category
                in (
                    Category.SOURCE_RECOVERED,
                    Category.PREFERRED_RESTORED,
                ),
                "opened_at": from_us(record.start).isoformat(),
                "occurred_at": from_us(at).isoformat(),
            }
        )
        self.store.write(
            (
                HistoryRecord(
                    "notification",
                    record.scope,
                    key,
                    at,
                    at,
                    {
                        "payload": payload,
                        "destinations": self.policy.destinations,
                    },
                ),
            )
        )

    def deliver(self, sink: NotificationSink) -> int:
        """Deliver queued events. Failed transport leaves the event queued for retry."""
        count = 0
        for scope, event in self.pending():
            sink.publish(event)
            self.confirm_delivery(scope, event.event_id)
            count += 1
        return count

    def pending(self, *, limit: int | None = None) -> tuple[tuple[str, NotificationEvent], ...]:
        """Read pending events without acknowledging host delivery."""
        return tuple(
            (
                row.scope,
                NotificationEvent(
                    row.key,
                    cast(dict[str, object], row.data["payload"]),
                    tuple(cast(list[str], row.data["destinations"])),
                ),
            )
            for row in self.store.read("notification", limit=limit)
        )

    def confirm_delivery(self, scope: str, event_id: str) -> None:
        """Remove an event after its sink accepts it."""
        self.store.delete("notification", scope, event_id)


def _safe_code(code: str | None) -> str | None:
    # Treat external codes as private unless mapped to a fixed vocabulary.
    return (
        code
        if code
        in {
            "authentication_failure",
            "not_reachable",
            "source_unavailable",
            "invalid_value",
            "unit_mismatch",
            "unexpected_category",
            "out_of_bounds",
            "missing_attributes",
            "invalid_transformation",
            "unsupported_contract",
            "source_conflict",
        }
        else None
    )
