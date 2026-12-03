"""Synthetic acceptance scenarios for source evidence, failover and recovery."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.ede.core.configuration import EDEConfiguration, load_configuration
from custom_components.ede.core.contracts import EligibilityProfile, ScalarValue
from custom_components.ede.core.errors import ConfigurationError, ContractError
from custom_components.ede.core.normalization import ReportIssue, SourceReport
from custom_components.ede.core.observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)
from custom_components.ede.core.source_manager import (
    EligibilityReason,
    SelectionReason,
    SourceManager,
)

START = datetime(2026, 12, 3, tzinfo=UTC)
INPUT = "custom.outdoor.temperature"
PRIMARY = "mapping.synthetic.local"
FALLBACK = "mapping.synthetic.remote"


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def temperature_config(
    *,
    include_fallback: bool = True,
    input_options: dict[str, object] | None = None,
    primary_options: dict[str, object] | None = None,
    fallback_options: Mapping[str, object] | None = None,
) -> EDEConfiguration:
    def source(name: str, unit: str, priority: int, age: int) -> dict[str, object]:
        return {
            "identifier": f"mapping.synthetic.{name}",
            "logical_input_id": INPUT,
            "physical_source_id": f"synthetic.{name}",
            "integration_domain": "synthetic",
            "entity_id": f"sensor.synthetic_{name}",
            "data_type": "number",
            "source_unit": unit,
            "measurement_boundary": "synthetic outdoor air",
            "semantically_verified": True,
            "priority": priority,
            "freshness_seconds": age,
            "recovery_observations": 2,
        }

    mappings = [source("local", "°C", 1, 10) | (primary_options or {})]
    if include_fallback:
        mappings.append(source("remote", "°F", 2, 40) | dict(fallback_options or {}))
    return load_configuration(
        {
            "schema_version": 1,
            "revision": "synthetic",
            "logical_inputs": [
                {
                    "identifier": INPUT,
                    "domain": "custom",
                    "display_name": "Outdoor temperature",
                    "data_type": "number",
                    "unit": "°C",
                    "measurement_semantics": "Outdoor air temperature",
                    "freshness_seconds": 60,
                    "numeric_bounds": {"minimum": -80, "maximum": 70},
                }
                | (input_options or {})
            ],
            "source_mappings": mappings,
        }
    )


def report(
    value: ScalarValue | None,
    second: float,
    unit: str | None = "°C",
    *,
    observed_at: datetime | None = None,
) -> SourceReport:
    return SourceReport(
        value, unit, at(second), observed_at, provenance=ObservationProvenance.MEASURED
    )


def test_one_source_silent_expiry_preserves_evidence_and_zero() -> None:
    config = temperature_config(include_fallback=False)
    assert not config.domains and not config.rules
    manager = SourceManager(config)
    assert manager.next_expiry() is None
    assert manager.resolve(INPUT, at(0)).sources[0].reason is EligibilityReason.AWAITING_REPORT
    assert manager.ingest(PRIMARY, report(0, 0))
    resolved = manager.resolve(INPUT, at(10))
    assert resolved.available and resolved.value == 0
    assert resolved.preferred_source_id == resolved.selected_source_id == "synthetic.local"
    assert resolved.measurement_scope == "synthetic outdoor air"
    assert resolved.valid_until == at(10)
    assert resolved.observation is not None
    assert resolved.observation.provenance is ObservationProvenance.MEASURED
    assert resolved.provenance is ObservationProvenance.MEASURED
    assert resolved.observed_at is None and resolved.received_at == at(0)
    assert resolved.observation.received_at == at(0)
    assert resolved.observation.source_entity_id == "sensor.synthetic_local"
    expiry = manager.next_expiry()
    assert expiry == at(10.000001)
    resolved = manager.resolve(INPUT, expiry)
    assert not resolved.available and resolved.value is None
    assert resolved.provenance is None and resolved.received_at is None
    assert resolved.observed_at is None
    assert resolved.reason is SelectionReason.NO_ELIGIBLE_SOURCE
    assert resolved.sources[0].reason is EligibilityReason.STALE
    assert manager.next_expiry() is None


def test_failover_identical_value_and_recovery_require_distinct_fresh_reports() -> None:
    manager = SourceManager(temperature_config())
    manager.ingest(PRIMARY, report(20, 0, observed_at=at(0)))
    manager.ingest(FALLBACK, report("68", 1, "°F"))
    first = manager.resolve(INPUT, at(1))
    assert first.reason is SelectionReason.PREFERRED and first.value == 20
    fallback = manager.resolve(INPUT, at(11))
    assert fallback.value == first.value and fallback.fallback_active
    assert fallback.selected_source_id == "synthetic.remote"
    assert fallback.observation is not None and fallback.observation.raw_value == "68"
    assert fallback.sources[0].reason is EligibilityReason.STALE
    assert fallback.valid_until == at(41)
    manager.ingest(PRIMARY, report(20, 12, observed_at=at(12)))
    assert manager.resolve(INPUT, at(12)).sources[0].recovery_count == 1
    assert not manager.ingest(PRIMARY, report(20, 13, observed_at=at(12)))
    assert manager.resolve(INPUT, at(13)).sources[0].reason is EligibilityReason.RECOVERING
    manager.ingest(PRIMARY, report(20, 14, observed_at=at(14)))
    restored = manager.resolve(INPUT, at(15))
    assert restored.reason is SelectionReason.PREFERRED_RESTORED
    assert restored.selected_source_id == "synthetic.local"
    assert restored.observed_at == at(14)
    assert restored.value == 20 and restored.source_priority == 1


def test_intermittent_failure_resets_recovery_and_all_sources_can_become_unavailable() -> None:
    manager = SourceManager(temperature_config())
    manager.ingest(FALLBACK, report(68, 0, "°F"))
    manager.ingest(PRIMARY, report(20, 1))
    assert manager.resolve(INPUT, at(1)).sources[0].recovery_count == 1
    manager.ingest(PRIMARY, replace(report(None, 2), status=ObservationStatus.UNKNOWN))
    assert manager.resolve(INPUT, at(2)).sources[0].reason is EligibilityReason.UNKNOWN
    manager.ingest(PRIMARY, report(20, 3))
    assert manager.resolve(INPUT, at(3)).fallback_active
    manager.ingest(FALLBACK, replace(report(None, 4, "°F"), status=ObservationStatus.UNAVAILABLE))
    result = manager.resolve(INPUT, at(4))
    assert not result.available
    assert [source.reason for source in result.sources] == [
        EligibilityReason.RECOVERING,
        EligibilityReason.UNAVAILABLE,
    ]
    manager.ingest(PRIMARY, report(20, 5))
    assert manager.resolve(INPUT, at(5)).available


def test_expiry_between_recovery_reports_resets_the_streak() -> None:
    manager = SourceManager(temperature_config())
    manager.ingest(FALLBACK, report(68, 0, "°F"))
    manager.ingest(PRIMARY, report(20, 5))
    manager.ingest(PRIMARY, report(20, 16))
    result = manager.resolve(INPUT, at(16))
    assert result.fallback_active
    assert result.sources[0].recovery_count == 1


def test_profiles_can_differ_in_age_tag_quality_and_confidence() -> None:
    config = temperature_config(
        input_options={
            "publication": {"profile": {"maximum_age_seconds": 8, "allow_degraded": True}}
        },
        primary_options={"consumer_tags": ["rule"], "confidence": 0.9},
        fallback_options={"consumer_tags": ["dashboard"]},
    )
    rule = EligibilityProfile("rule", timedelta(seconds=2), "rule", minimum_confidence=0.8)
    manager = SourceManager(config, [rule])
    manager.ingest(PRIMARY, report(20, 0))
    manager.ingest(FALLBACK, report(68, 1, "°F"))
    assert manager.resolve(INPUT, at(2), "rule").available
    assert not manager.resolve(INPUT, at(3), "rule").available
    assert manager.resolve(INPUT, at(3), "publication").available
    manager.ingest(PRIMARY, replace(report(20, 4), confidence=0.7))
    assert manager.resolve(INPUT, at(4), "rule").sources[0].reason is EligibilityReason.CONFIDENCE
    manager.ingest(PRIMARY, replace(report(20, 5), quality=QualityClassification.DEGRADED))
    assert manager.resolve(INPUT, at(5), "publication").quality is QualityClassification.DEGRADED
    assert manager.resolve(INPUT, at(5), "rule").sources[0].reason is EligibilityReason.QUALITY


@pytest.mark.parametrize("policy", ["prefer_priority", "withhold"])
def test_conflict_policy_and_shared_upstream(policy: str) -> None:
    options: dict[str, object] = {"upstream_dependency_id": "synthetic.gateway"}
    manager = SourceManager(
        temperature_config(
            input_options={"conflict_policy": policy, "conflict_tolerance": 0.5},
            primary_options=options,
            fallback_options=options,
        ),
        [EligibilityProfile("independent", require_independent_fallback=True)],
    )
    manager.ingest(PRIMARY, report(20, 0))
    manager.ingest(FALLBACK, report(69.8, 1, "°F"))
    result = manager.resolve(INPUT, at(1))
    assert result.quality is QualityClassification.CONFLICT
    assert result.conflicts[0].shared_upstream_id == "synthetic.gateway"
    assert result.available is (policy == "prefer_priority")
    assert result.reason.value == ("preferred" if result.available else "conflict_withheld")
    strict = manager.resolve(INPUT, at(11), "independent")
    assert not strict.available
    assert strict.sources[1].reason is EligibilityReason.SHARED_UPSTREAM
    assert manager.resolve(INPUT, at(11)).fallback_active


def test_failover_disabled_and_equal_priority_tie_break_by_mapping_id() -> None:
    config = temperature_config(
        primary_options={"priority": 5},
        fallback_options={"priority": 5, "failover_eligible": False},
    )
    manager = SourceManager(
        replace(config, source_mappings=tuple(reversed(config.source_mappings)))
    )
    manager.ingest(FALLBACK, report(68, 0, "°F"))
    result = manager.resolve(INPUT, at(0))
    assert result.preferred_source_id == "synthetic.local"
    assert result.sources[1].reason is EligibilityReason.FAILOVER_DISABLED
    assert not result.available
    manager.ingest(PRIMARY, report(20, 1))
    assert manager.resolve(INPUT, at(1)).available


def test_restart_declines_cached_state_and_validity_can_expire_before_freshness() -> None:
    manager = SourceManager(temperature_config(include_fallback=False))
    cached = replace(report(20, 10), cached=True)
    assert not manager.ingest(PRIMARY, cached)
    result = manager.resolve(INPUT, at(10))
    assert not result.available and result.sources[0].report_issue is ReportIssue.CACHED
    assert manager.ingest(PRIMARY, replace(report(20, 11), valid_until=at(12)))
    assert not manager.ingest(PRIMARY, replace(report(99, 12), cached=True))
    assert manager.resolve(INPUT, at(12)).value == 20
    assert not manager.resolve(INPUT, at(12.1)).available
    assert not manager.ingest(PRIMARY, report(20, 11))
    with pytest.raises(ContractError, match="backwards"):
        manager.advance(at(11))


def test_unchanged_new_reports_refresh_without_re_evaluation_extending_life() -> None:
    manager = SourceManager(temperature_config(include_fallback=False))
    manager.ingest(PRIMARY, report(20, 0))
    manager.ingest(PRIMARY, report(20, 5))
    assert manager.resolve(INPUT, at(11)).valid_until == at(15)
    assert manager.ingest(PRIMARY, report(20, 11, observed_at=at(11)))
    assert not manager.ingest(PRIMARY, report(21, 11))
    assert manager.resolve(INPUT, at(12)).valid_until == at(21)


@pytest.mark.parametrize(
    ("value", "unit", "issue"),
    [
        ("no reading", "°C", ReportIssue.INVALID_VALUE),
        (True, "°C", ReportIssue.INVALID_VALUE),
        (10, "W", ReportIssue.UNIT_MISMATCH),
        (999, "°C", ReportIssue.OUT_OF_BOUNDS),
        (float("inf"), "°C", ReportIssue.INVALID_VALUE),
        (10**400, "°C", ReportIssue.INVALID_VALUE),
    ],
)
def test_invalid_provider_reports_are_diagnostic_only(
    value: ScalarValue, unit: str, issue: ReportIssue
) -> None:
    manager = SourceManager(temperature_config())
    manager.ingest(PRIMARY, report(value, 1, unit))
    resolved = manager.resolve(INPUT, at(1))
    assert resolved.value is None
    assert resolved.sources[0].report_issue is issue
    assert resolved.sources[0].reason is EligibilityReason.QUALITY


def test_incompatible_units_boundaries_and_duplicate_sources_are_rejected() -> None:
    for field, message in (
        ({"source_unit": "kWh"}, "canonical unit"),
        ({"measurement_boundary": "synthetic indoor air"}, "measurement boundary"),
        ({"physical_source_id": "synthetic.local"}, "duplicate source"),
        ({"entity_id": "sensor.synthetic_local"}, "duplicate source"),
    ):
        with pytest.raises(ConfigurationError, match=message):
            temperature_config(fallback_options=field)


def test_reverse_conversion_calibration_and_utc_offset() -> None:
    manager = SourceManager(
        temperature_config(
            include_fallback=False,
            input_options={"unit": "°F", "numeric_bounds": None},
        )
    )
    offset = timezone(timedelta(hours=11))
    manager.ingest(PRIMARY, replace(report(20, 1), observed_at=at(0).astimezone(offset)))
    assert manager.resolve(INPUT, at(1)).value == pytest.approx(68)


def test_explicit_legacy_conversion_is_not_applied_twice() -> None:
    manager = SourceManager(
        temperature_config(
            include_fallback=False,
            input_options={"unit": "°F", "numeric_bounds": None},
            primary_options={"conversion_multiplier": 1.8, "conversion_offset": 32},
        )
    )
    manager.ingest(PRIMARY, report(20, 0))
    assert manager.resolve(INPUT, at(0)).value == pytest.approx(68)


def test_report_validation_and_profile_constraints() -> None:
    with pytest.raises(ContractError, match="cannot follow"):
        report(20, 1, observed_at=at(2))
    with pytest.raises(ContractError, match="cannot precede"):
        replace(report(20, 1), valid_until=at(0))
    with pytest.raises(ContractError, match="confidence"):
        replace(report(20, 1), confidence=1.1)
    with pytest.raises(ContractError, match="maximum_age"):
        EligibilityProfile("zero", timedelta(0))
    with pytest.raises(ContractError, match="minimum_confidence"):
        EligibilityProfile("default", minimum_confidence=-1)
    with pytest.raises(ContractError, match="reserved"):
        SourceManager(temperature_config(), [EligibilityProfile("publication")])


@pytest.mark.parametrize(("upstream", "allowed"), [(None, False), ("synthetic.other", True)])
def test_independent_profile_requires_distinct_declared_upstreams(
    upstream: str | None, allowed: bool
) -> None:
    configuration = temperature_config(
        primary_options={"upstream_dependency_id": "synthetic.preferred"},
        fallback_options={"upstream_dependency_id": upstream},
    )
    manager = SourceManager(
        configuration, [EligibilityProfile("strict", require_independent_fallback=True)]
    )
    manager.ingest(PRIMARY, report(20, 0))
    manager.ingest(FALLBACK, report(68, 1, "°F"))
    result = manager.resolve(INPUT, at(11), "strict")
    assert result.available is allowed
    if not allowed:
        assert result.sources[1].reason is EligibilityReason.UPSTREAM_UNVERIFIED


def test_replacement_validation_when_publication_is_disabled() -> None:
    input_options: dict[str, object] = {"publication": {"enabled": False}}
    previous = temperature_config(include_fallback=False, input_options=input_options)
    compatible = temperature_config(
        include_fallback=False,
        input_options=input_options,
        primary_options={
            "entity_id": "sensor.synthetic_replacement_temperature",
            "source_unit": "°F",
        },
    )
    assert load_configuration(compatible.to_dict(), previous=previous) == compatible
    incompatible = temperature_config(
        include_fallback=False,
        input_options=input_options,
        primary_options={"measurement_boundary": "synthetic indoor air"},
    )
    with pytest.raises(ConfigurationError, match="measurement boundary requires migration"):
        load_configuration(incompatible.to_dict(), previous=previous)


def test_structured_report_is_invalid_and_not_retained_as_a_scalar() -> None:
    manager = SourceManager(temperature_config())
    manager.ingest(PRIMARY, SourceReport({"value": 20}, "°C", at(0)))
    result = manager.resolve(INPUT, at(0))
    assert not result.available and result.sources[0].report_issue is ReportIssue.INVALID_VALUE
