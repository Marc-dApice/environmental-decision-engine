"""Incident lifecycle, correlation, durable outbox and storage recovery."""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.ede.core.history import HistoryError, HistoryRecord, SQLiteHistory, utc_us
from custom_components.ede.core.incidents import (
    Category,
    Correlation,
    EventType,
    Finding,
    IncidentContext,
    IncidentManager,
    NotificationEvent,
    NotificationPolicy,
    Severity,
    SimulatedNotificationSink,
)

START = datetime(2026, 12, 3, tzinfo=UTC)


def at(seconds: int) -> datetime:
    return START + timedelta(seconds=seconds)


def finding(subject: str = "synthetic.source") -> Finding:
    return Finding(
        Category.SOURCE_OFFLINE,
        subject,
        Severity.WARNING,
        IncidentContext(
            physical_source=subject,
            logical_inputs=("custom.temperature",),
            backup_available=True,
            error_code="private-token-canary",
        ),
    )


def test_open_update_deduplicate_escalate_acknowledge_and_resolve(tmp_path: Path) -> None:
    path = tmp_path / "incidents.sqlite3"
    store = SQLiteHistory(path)
    policy = NotificationPolicy(
        escalation_after=timedelta(seconds=10),
        reminder_after=timedelta(seconds=4),
        destinations=("synthetic_destination",),
    )
    manager = IncidentManager(store, policy)
    sink = SimulatedNotificationSink()
    item = finding()
    manager.reconcile("sources", (item,), at(0))
    manager.reconcile("sources", (item,), at(1))
    (row,) = manager.active("sources")
    assert manager.deliver(sink) == 1
    (event,) = sink.events
    assert event.destinations == ("synthetic_destination",)
    assert event.payload["event"] == "ede_incident" and event.payload["version"] == 1
    assert event.payload["error_code"] is None and event.payload["last_poll_attempt"] is None
    assert event.payload["entity"] is None and event.payload["reliability"] is None
    item = replace(item, context=replace(item.context, operational_impact="backup_selected"))
    manager.reconcile("sources", (item,), at(2))
    manager.reconcile("sources", (item,), at(6))
    manager.reconcile("sources", (item,), at(10))
    incident_id = row.data["incident_id"]
    assert isinstance(incident_id, str)
    assert manager.acknowledge(incident_id, at(11))
    assert not manager.acknowledge(incident_id, at(11))
    store.close()

    reopened = SQLiteHistory(path)
    manager = IncidentManager(reopened, policy)
    assert manager.active()[0].data["ack"] is True
    manager.reconcile("sources", (item,), at(30))
    assert manager.active()[0].data["severity"] == Severity.CRITICAL
    manager.reconcile("sources", (), at(31))
    assert not manager.active()
    assert manager.deliver(sink) == 4
    assert [event.payload["event_type"] for event in sink.events] == [
        EventType.OPENED,
        EventType.UPDATED,
        EventType.REMINDER,
        EventType.ESCALATED,
        EventType.RESOLVED,
    ]
    assert sink.events[-1].payload["recovered"] is True
    assert len(reopened.read("incident_ack")) == len(reopened.read("incident_closed")) == 1
    assert manager.deliver(sink) == 0
    reopened.close()


def test_maintenance_and_quiet_retirement_preserve_incidents_without_spam() -> None:
    store = SQLiteHistory(":memory:")
    manager = IncidentManager(
        store, NotificationPolicy(severity_overrides=((Category.SOURCE_OFFLINE, Severity.INFO),))
    )
    sink = SimulatedNotificationSink()
    item = finding()
    maintenance = frozenset({item.subject})
    manager.reconcile("sources", (item,), at(0), maintenance=maintenance)
    assert len(manager.active()) == 1 and manager.deliver(sink) == 0
    manager.reconcile("sources", (item,), at(1))
    assert manager.deliver(sink) == 1
    assert sink.events[0].payload["severity"] == Severity.INFO
    manager.reconcile("sources", (), at(2), quiet_resolution=maintenance)
    assert manager.deliver(sink) == 0 and not manager.active()
    assert len(store.read("incident_closed")) == 1
    store.close()


def test_maintenance_defers_escalation_until_notifications_resume() -> None:
    store = SQLiteHistory(":memory:")
    manager = IncidentManager(store, NotificationPolicy(escalation_after=timedelta(seconds=3)))
    sink = SimulatedNotificationSink()
    item = finding()
    manager.reconcile("sources", (item,), at(0))
    manager.reconcile("sources", (item,), at(4), maintenance=frozenset({item.subject}))
    assert manager.deliver(sink) == 1
    manager.reconcile("sources", (item,), at(5))
    assert manager.deliver(sink) == 1
    assert sink.events[-1].payload["event_type"] == EventType.ESCALATED
    store.close()


@pytest.mark.parametrize("relation", [Correlation.CONFIRMED, Correlation.PROBABLE])
def test_explicit_correlation_preserves_children_but_sends_one_parent(
    relation: Correlation,
) -> None:
    store = SQLiteHistory(":memory:")
    manager = IncidentManager(store)
    members = tuple(
        replace(finding(source), dependency="synthetic.gateway", correlation=relation)
        for source in ("synthetic.first", "synthetic.second")
    )
    manager.reconcile("sources", members, at(0))
    assert len(manager.active()) == 3
    (parent,) = [
        item for item in manager.active() if item.data["category"] == Category.SHARED_FAILURE
    ]
    parent_id = parent.data["incident_id"]
    child_links = [record.data["parent_id"] for record in manager.active() if record != parent]
    assert child_links == [parent_id, parent_id]
    sink = SimulatedNotificationSink()
    assert manager.deliver(sink) == 1
    (event,) = sink.events
    assert event.payload["affected_sources"] == ["synthetic.first", "synthetic.second"]
    assert event.payload["correlation"] == relation
    manager.reconcile("sources", (), at(1))
    assert manager.deliver(sink) == 1
    assert sink.events[-1].payload["incident_id"] == parent_id
    store.close()


def test_synchronised_independent_and_unknown_faults_are_separate() -> None:
    store = SQLiteHistory(":memory:")
    manager = IncidentManager(store)
    one = replace(finding("synthetic.one"), dependency="synthetic.same")
    two = replace(
        finding("synthetic.two"), dependency="synthetic.same", correlation=Correlation.INDEPENDENT
    )
    manager.reconcile("sources", (one, two), at(0))
    sink = SimulatedNotificationSink()
    assert manager.deliver(sink) == 2
    assert {event.payload["correlation"] for event in sink.events} == {
        Correlation.INDEPENDENT,
        Correlation.UNKNOWN,
    }
    with pytest.raises(ValueError, match="duplicate"):
        manager.reconcile("sources", (one, one), at(1))
    with pytest.raises(ValueError, match="backwards"):
        manager.reconcile("sources", (one, two), at(-1))
    incident_id = manager.active()[0].data["incident_id"]
    assert isinstance(incident_id, str)
    with pytest.raises(ValueError, match="precedes"):
        manager.acknowledge(incident_id, at(-1))
    store.close()


def test_notifications_retry_same_event_without_new_incident() -> None:
    class BrokenSink:
        def publish(self, event: NotificationEvent) -> None:
            raise RuntimeError("synthetic transport unavailable")

    store = SQLiteHistory(":memory:")
    manager = IncidentManager(store)
    recovered = replace(finding(), category=Category.PREFERRED_RESTORED)
    manager.observe("sources", recovered, at(0))
    manager.observe("sources", recovered, at(0))
    key = store.read("notification")[0].key
    with pytest.raises(RuntimeError, match="synthetic transport"):
        manager.deliver(BrokenSink())
    sink = SimulatedNotificationSink()
    assert manager.deliver(sink) == 1
    assert sink.events[0].event_id == key and sink.events[0].payload["recovered"]
    store.close()


def test_storage_atomic_rollback_recovery_copy_and_corrupt_input(tmp_path: Path) -> None:
    path = tmp_path / "assurance.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    store = SQLiteHistory(path)
    now = utc_us(START)
    first = HistoryRecord("example", "scope", "one", now, now, {"kind": True})
    store.write((first,))
    with pytest.raises(RuntimeError, match="interrupted"), store.transaction():
        store.write((replace(first, key="two"),))
        raise RuntimeError("interrupted write")
    assert store.read("example") == (first,)
    store.backup_to(backup)
    with pytest.raises(FileExistsError):
        store.backup_to(backup)
    with pytest.raises(HistoryError, match="finite JSON"):
        store.write((replace(first, data={"invalid": float("nan")}),))
    with pytest.raises(HistoryError, match="before"):
        store.write((replace(first, end=now - 1),))
    with pytest.raises(HistoryError, match="payload limit"):
        store.write((replace(first, data={"value": "x" * 67_000}),))
    store.close()
    path.write_bytes(b"synthetic corrupt sqlite")
    with pytest.raises(HistoryError, match="invalid"):
        SQLiteHistory(path)
    restored = SQLiteHistory(backup)
    assert restored.get("example", "scope", "one") == first
    restored.close()


def test_migrate_v1_and_limit_retention_capacity(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as old:
        old.executescript(
            "CREATE TABLE history(kind TEXT, scope TEXT, key TEXT, start INTEGER, end INTEGER, "
            "data TEXT, PRIMARY KEY(kind, scope, key)); PRAGMA user_version=1;"
        )
        now = utc_us(START)
        old.execute("INSERT INTO history VALUES ('example','scope','one',?,?,'{}')", (now, now))
    old.close()
    store = SQLiteHistory(path, retention=timedelta(seconds=20), max_records=3)
    initial_floor = store.floor
    assert initial_floor is None and len(store.read("example")) == 1
    for index in range(1, 8):
        instant = utc_us(at(index))
        store.write((HistoryRecord("example", "scope", str(index), instant, instant, {}),))
        store.prune(at(index))
    assert len(store.read("example")) == 3
    assert store.floor is not None and store.floor > now
    store.prune(at(35))
    assert not store.read("example")
    store.close()
    with sqlite3.connect(path) as wrong:
        wrong.execute("PRAGMA user_version=99")
    wrong.close()
    with pytest.raises(HistoryError, match="unsupported"):
        SQLiteHistory(path)
