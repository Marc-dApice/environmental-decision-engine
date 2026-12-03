"""End-to-end portable integration scenarios driven by a synthetic clock."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.ede.assurance_publication import (
    AssuranceMetric,
    describe_assurance,
    project_assurance,
)
from custom_components.ede.core.assurance import Assurance
from custom_components.ede.core.components import Component
from custom_components.ede.core.configuration import EDEConfiguration, load_configuration
from custom_components.ede.core.contracts import DataType, LogicalInputContract
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.health import (
    HealthLevel,
    HealthReason,
    HealthState,
    SourceSignals,
    classify_source,
)
from custom_components.ede.core.history import SQLiteHistory
from custom_components.ede.core.incidents import Category, Correlation, SimulatedNotificationSink
from custom_components.ede.core.normalization import ReportIssue, SourceReport
from custom_components.ede.core.observation import ObservationStatus
from custom_components.ede.core.reliability import Cadence, Evidence, Period, PollScope
from custom_components.ede.core.source_manager import EligibilityReason, SelectionReason
from custom_components.ede.publication import describe_input, prepare_publication, project_state

START = datetime(2026, 12, 3, 9, tzinfo=UTC)
LOGICAL = "custom.outdoor.temperature"
PRIMARY = "map.synthetic.primary"
SECONDARY = "map.synthetic.secondary"


def at(second: int) -> datetime:
    return START + timedelta(seconds=second)


def configuration(*, shared: bool = False, enabled: bool = True) -> EDEConfiguration:
    sources = []
    for name, priority, freshness, unit in (("primary", 1, 31, "°C"), ("secondary", 2, 100, "°F")):
        sources.append(
            {
                "identifier": f"map.synthetic.{name}",
                "logical_input_id": LOGICAL,
                "physical_source_id": f"synthetic.{name}",
                "integration_domain": "synthetic",
                "entity_id": f"sensor.synthetic_{name}",
                "data_type": "number",
                "source_unit": unit,
                "measurement_boundary": "synthetic outdoor air",
                "semantically_verified": True,
                "priority": priority,
                "expected_update_interval_seconds": 30,
                "freshness_seconds": freshness,
                "recovery_observations": 2,
                "enabled": enabled or name == "secondary",
                "upstream_dependency_id": "synthetic.gateway" if shared else f"synthetic.{name}",
            }
        )
    return load_configuration(
        {
            "schema_version": 1,
            "revision": "test-a",
            "logical_inputs": [
                {
                    "identifier": LOGICAL,
                    "domain": "custom",
                    "display_name": "Outdoor temperature",
                    "data_type": "number",
                    "unit": "°C",
                    "measurement_semantics": "Outdoor air",
                    "freshness_seconds": 120,
                    "criticality": "critical",
                    "dependent_rules": ["rule.synthetic"],
                }
            ],
            "source_mappings": sources,
            "assurance": {
                "published_inputs": [LOGICAL],
                "published_sources": ["synthetic.primary"],
            },
        }
    )


def sample(
    assurance: Assurance,
    source: str,
    second: int,
    value: object | None = None,
    *,
    status: ObservationStatus = ObservationStatus.AVAILABLE,
    issue: ReportIssue | None = None,
) -> bool:
    unit, default = ("°C", 20) if source == PRIMARY else ("°F", 68)
    return assurance.report(
        source,
        SourceReport(
            default if value is None else value,
            unit,
            at(second),
            at(second),
            status=status,
            boundary_issue=issue,
        ),
        evidence=Evidence.PROVIDER,
    )


def test_unreliable_primary_stable_value_and_100_percent_logical_availability() -> None:
    store = SQLiteHistory(":memory:")
    cfg = configuration()
    service = Assurance(cfg, store, START)
    service.set_cadence(PRIMARY, Cadence(timedelta(seconds=30)), START)
    sample(service, PRIMARY, 0)
    sample(service, SECONDARY, 0)
    (plan,) = prepare_publication(cfg, "synthetic-instance")
    before = project_state(plan, service.result(LOGICAL))
    service.advance(at(32))
    switched = service.result(LOGICAL)
    assert switched.reason is SelectionReason.FALLBACK
    during = project_state(plan, switched)
    assert before.value == during.value == 20
    assert (
        dict(before.attributes)["ede_source"]
        == dict(during.attributes)["ede_source"]
        == "source_manager"
    )
    assert dict(during.attributes)["active_source"] == "synthetic.secondary"
    sample(service, SECONDARY, 60)
    sample(service, PRIMARY, 90)
    assert service.current_health(PRIMARY) is HealthState.RECOVERING
    sample(service, PRIMARY, 91)
    assert service.result(LOGICAL).reason is SelectionReason.PREFERRED_RESTORED
    sample(service, SECONDARY, 120)
    sample(service, PRIMARY, 180)
    sample(service, SECONDARY, 180)
    sample(service, SECONDARY, 240)
    sample(service, PRIMARY, 270)
    assert service.result(LOGICAL).available
    result = service.reliability.summary(
        service.identities[PRIMARY].history_key, Period.TODAY, at(270)
    )
    assert result.delivery.percent == pytest.approx(100 / 3)
    redundancy = service.health.summary(LOGICAL, "publication", Period.TODAY, at(270))
    assert redundancy.availability.percent == 100 and redundancy.seconds_without_source == 0
    assert redundancy.failovers == 2 and redundancy.recoveries == 1
    assert redundancy.primary_utilisation.percent != redundancy.fallback_utilisation.percent
    assert redundancy.redundancy_coverage.percent is not None
    assert 0 < redundancy.redundancy_coverage.percent < 100
    assert redundancy.seconds_without_backup > 0
    assert any(row.data["to"] == "synthetic.secondary" for row in redundancy.switches)
    sink = SimulatedNotificationSink()
    service.incidents.deliver(sink)
    categories = {item.payload["category"] for item in sink.events}
    assert {
        Category.SOURCE_STALE,
        Category.FAILOVER,
        Category.PREFERRED_RESTORED,
        Category.REDUNDANCY_LOST,
    } <= categories
    assert store.read("diagnostic")
    store.close()


def test_shared_upstream_is_distinct_from_backups_and_incident_correlation() -> None:
    store = SQLiteHistory(":memory:")
    service = Assurance(configuration(shared=True), store, START)
    sample(service, PRIMARY, 0)
    sample(service, SECONDARY, 0)
    service.advance(at(5))
    summary = service.health.summary(LOGICAL, "publication", Period.TODAY, at(5))
    assert summary.seconds_without_backup == 0 and summary.redundancy_coverage.percent == 0
    service.set_dependency_failure("synthetic.gateway", at(6), Correlation.CONFIRMED)
    service.source_signals(PRIMARY, at(7), SourceSignals(reachable=False, available=False))
    service.source_signals(SECONDARY, at(8), SourceSignals(reachable=False, available=False))
    service.advance(at(10))
    categories = {item.data["category"] for item in service.incidents.active()}
    assert {Category.SHARED_FAILURE, Category.NO_FALLBACK, Category.INPUT_UNAVAILABLE} <= categories
    summary = service.health.summary(LOGICAL, "publication", Period.TODAY, at(10))
    assert summary.seconds_without_source == 2
    group = service.health.track_group(
        HealthLevel.INTEGRATION_INSTANCE,
        "synthetic.gateway",
        SourceSignals(authenticated=False),
        at(10),
    )
    assert group.reason is HealthReason.AUTHENTICATION_FAILURE
    assert len(store.read("group_health")) == 1
    service.set_dependency_failure("synthetic.gateway", at(11), None)
    assert not any(
        item.data["category"] == Category.SHARED_FAILURE for item in service.incidents.active()
    )
    store.close()


def test_replacement_separates_physical_history_and_retains_logical_history() -> None:
    store = SQLiteHistory(":memory:")
    cfg = configuration()
    service = Assurance(cfg, store, START)
    sample(service, PRIMARY, 0)
    sample(service, SECONDARY, 30)
    old = service.identities[PRIMARY]
    updated = replace(
        cfg,
        revision="test-b",
        source_mappings=(
            replace(cfg.source_mappings[0], entity_id="sensor.synthetic_new_provider"),
            cfg.source_mappings[1],
        ),
    )
    service.reconfigure(updated, at(40))
    new = service.identities[PRIMARY]
    assert new.history_key != old.history_key
    assert (
        service.reliability.summary(new.history_key, Period.TODAY, at(40)).delivery.percent is None
    )
    assert store.read("delivery", old.history_key)
    assert not store.read("delivery", new.history_key)
    sample(service, PRIMARY, 41)
    service.advance(at(45))
    history = service.health.summary(LOGICAL, "publication", Period.TODAY, at(45))
    assert history.monitored_seconds == 45 and history.seconds_without_source > 0
    (first,), (second,) = (
        prepare_publication(cfg, "instance"),
        prepare_publication(updated, "instance"),
    )
    assert first.unique_id == second.unique_id
    store.close()


def test_pause_and_explicit_outage_do_not_replay_cached_evidence() -> None:
    store = SQLiteHistory(":memory:")
    service = Assurance(configuration(), store, START)
    sample(service, PRIMARY, 0)
    sample(service, SECONDARY, 0)
    service.pause(PRIMARY, at(5))
    assert service.current_health(PRIMARY) is HealthState.PAUSED
    assert not sample(service, PRIMARY, 6)
    service.pause(PRIMARY, at(10), paused=False)
    sample(service, PRIMARY, 11)
    assert service.current_health(PRIMARY) is HealthState.RECOVERING
    service.suspend(at(12))
    with pytest.raises(ValueError, match="resume"):
        service.advance(at(13))
    service.resume(at(20))
    assert not service.report(
        PRIMARY, SourceReport(20, "°C", at(20), cached=True), evidence=Evidence.ENTITY_REPORT
    )
    assert (
        not service.result(LOGICAL).available
        and service.current_health(PRIMARY) is HealthState.UNKNOWN
    )
    sample(service, PRIMARY, 21)
    assert service.result(LOGICAL).available
    service.advance(at(400))
    assert not service.result(LOGICAL).available  # Unexpected gap exceeded the lease.
    store.close()


def test_restart_preserves_incident_id_and_nominal_cadence_without_accepting_replay(
    tmp_path: Path,
) -> None:
    cfg = configuration()
    path = tmp_path / "restart.sqlite3"
    with Assurance.open(cfg, path, START) as first:
        first.set_cadence(
            PRIMARY, Cadence(timedelta(seconds=15), evidence=Evidence.PROVIDER), START
        )
        sample(first, PRIMARY, 0)
        first.source_signals(PRIMARY, at(5), SourceSignals(authenticated=False))
        (previous,) = [
            item
            for item in first.incidents.active()
            if item.data["category"] == Category.AUTHENTICATION
        ]
    with Assurance.open(cfg, path, at(10)) as restarted:
        assert any(
            item.data["incident_id"] == previous.data["incident_id"]
            for item in restarted.incidents.active()
        )
        assert not restarted.report(
            PRIMARY, SourceReport(20, "°C", at(10), START), evidence=Evidence.PROVIDER
        )
        assert not restarted.result(LOGICAL).available
        assert sample(restarted, PRIMARY, 25)
        evidence = restarted.reliability.summary(
            restarted.identities[PRIMARY].history_key, Period.TODAY, at(25)
        )
        assert (evidence.delivery.numerator, evidence.delivery.denominator) == (1, 1)
        assert restarted.current_health(PRIMARY) is HealthState.HEALTHY
        assert not any(
            item.data["category"] == Category.AUTHENTICATION
            for item in restarted.incidents.active()
        )


def test_request_failures_auth_boundary_diagnostics_and_recovery() -> None:
    with Assurance.open(configuration(), ":memory:", START) as service:
        sample(service, PRIMARY, 0)
        for i in range(1, 4):
            assert service.poll(PRIMARY, at(i), f"request_{i}", success=False)
        assert service.current_health(PRIMARY) is HealthState.DEGRADED
        assert not service.poll(PRIMARY, at(3), "request_3", success=False)
        service.poll(PRIMARY, at(3), "mixed", success=True, channel=PollScope.MIXED)
        assert service.current_health(PRIMARY) is HealthState.DEGRADED
        service.poll(PRIMARY, at(4), "recovered", success=True)
        assert service.current_health(PRIMARY) is HealthState.HEALTHY
        service.source_signals(PRIMARY, at(5), SourceSignals(authenticated=False))
        assert not sample(service, PRIMARY, 6)
        service.source_signals(PRIMARY, at(6), SourceSignals(authenticated=True))
        sample(
            service, PRIMARY, 7, {"credential": "synthetic"}, issue=ReportIssue.MISSING_ATTRIBUTES
        )
        (diagnostic,) = service.store.read("diagnostic")
        assert diagnostic.data["category"] == ReportIssue.MISSING_ATTRIBUTES
        assert diagnostic.data["incident_id"] is not None
        assert "credential" not in json.dumps(diagnostic.data)
        (incident,) = [
            row
            for row in service.incidents.active()
            if row.data["category"] == Category.INVALID_MEASUREMENT
        ]
        assert incident.data["severity"] == "critical"
        service.set_maintenance(frozenset({"synthetic.primary"}), at(8))
        assert service.current_health(PRIMARY) is HealthState.DEGRADED


def test_unit_diagnostic_retains_reported_unit_and_indirect_availability_is_estimated() -> None:
    with Assurance.open(configuration(), ":memory:", START) as service:
        service.report(PRIMARY, SourceReport(19, "°C", START), evidence=Evidence.ENTITY_REPORT)
        service.advance(at(2))
        identity = service.identities[PRIMARY]
        stat = service.health.source_availability(identity, Period.TODAY, at(2))
        assert stat.percent == 100 and stat.confidence.value == "estimated"
        service.report(PRIMARY, SourceReport(99, "W", at(3)), evidence=Evidence.ENTITY_REPORT)
        (diagnostic,) = service.store.read("diagnostic")
        assert diagnostic.data["category"] == "unit_mismatch"
        assert diagnostic.data["attributes"] == {"unit": "W"}
        assert diagnostic.data["expected_input"] == {
            "type": "number",
            "unit": "°C",
            "options": [],
            "minimum": None,
            "maximum": None,
        }


def test_namespace_outputs_and_registry_collision() -> None:
    cfg = configuration()
    store = SQLiteHistory(":memory:")
    service = Assurance(cfg, store, START)
    sample(service, PRIMARY, 0)
    sample(service, SECONDARY, 0)
    service.advance(at(5))
    generated = describe_assurance(cfg, "instance")
    descriptors = [output.descriptor for output in generated]
    assert len({item.unique_id for item in descriptors}) == len(descriptors)
    assert all(f".{item.owner.entity_prefix}" in item.suggested_entity_id for item in descriptors)
    names = {item.owner for item in descriptors}
    assert names == {Component.HEALTH_MONITOR, Component.INCIDENT_MANAGER}
    for item in generated:
        projected = project_assurance(item, service, at(5), UTC)
        assert projected.attributes == (("ede_source", item.descriptor.owner.value),)
        assert item.descriptor.signature.state_class is None
        if item.metric is AssuranceMetric.LAST_OBSERVATION:
            assert (
                item.descriptor.signature.device_class == "timestamp" and projected.value == START
            )
        if item.metric is AssuranceMetric.SOURCE_HEALTH:
            assert {"unknown", "unavailable"}.isdisjoint(item.descriptor.signature.options)
    common = LogicalInputContract(
        LOGICAL, "Temperature", "custom", DataType.TEXT, measurement_semantics="value"
    )
    resolved = describe_input(common, "instance")
    rule = describe_input(common, "instance", owner=Component.RULE_MANAGER)
    assert resolved is not None and rule is not None
    assert resolved.unique_id == f"8:instance:{LOGICAL}"
    assert rule.unique_id != resolved.unique_id and rule.name.startswith("EDE RM")
    for component in Component:
        descriptor = describe_input(common, "instance", owner=component)
        assert descriptor is not None and component.entity_prefix in descriptor.suggested_entity_id
    assert describe_input(common, "different", owner=Component.RULE_MANAGER) != rule
    assert prepare_publication(cfg, "instance", other_outputs=descriptors)
    with pytest.raises(ConfigurationError, match="duplicate publication"):
        prepare_publication(cfg, "instance", other_outputs=[descriptors[0]] * 2)
    assert (
        describe_assurance(load_configuration({"schema_version": 1, "revision": "none"}), "one")
        == ()
    )
    store.close()


@pytest.mark.parametrize(
    ("signals", "reason", "expected"),
    [
        (SourceSignals(), EligibilityReason.AWAITING_REPORT, HealthState.UNKNOWN),
        (SourceSignals(available=False), EligibilityReason.ELIGIBLE, HealthState.OFFLINE),
        (
            SourceSignals(consecutive_failed_requests=3),
            EligibilityReason.ELIGIBLE,
            HealthState.DEGRADED,
        ),
        (SourceSignals(paused=True), EligibilityReason.STALE, HealthState.PAUSED),
        (SourceSignals(), EligibilityReason.STALE, HealthState.STALE),
        (SourceSignals(), EligibilityReason.RECOVERING, HealthState.RECOVERING),
    ],
)
def test_health_contract_distinguishes_observation_and_provider_status(
    signals: SourceSignals, reason: EligibilityReason, expected: HealthState
) -> None:
    assert classify_source(reason, signals).state is expected
    assert classify_source(reason, signals, enabled=False).state is HealthState.DISABLED
