"""Explicit categorical-to-boolean sources, fail closed and preserve original evidence."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.normalization import ReportIssue, SourceReport, normalize_report
from custom_components.ede.core.observation import ObservationStatus
from custom_components.ede.core.registered_inputs import register_legacy_inputs

NOW = datetime(2026, 12, 30, tzinfo=UTC)
TRANSFORM = {"cooling": "true", "idle": "false", "off": "false", "heating": "false", "fan": "false"}


def document(transform: dict[str, str]) -> dict[str, object]:
    return register_legacy_inputs(
        {
            "schema_version": 1,
            "revision": "synthetic",
            "logical_inputs": [
                {
                    "identifier": "custom.synthetic.cooling",
                    "display_name": "Cooling",
                    "domain": "custom",
                    "data_type": "boolean",
                    "measurement_semantics": "cooling",
                }
            ],
            "source_mappings": [
                {
                    "identifier": "source.synthetic.climate_action",
                    "logical_input_id": "custom.synthetic.cooling",
                    "physical_source_id": "synthetic.climate_action",
                    "integration_domain": "synthetic",
                    "entity_id": "climate.synthetic",
                    "entity_attribute": "hvac_action",
                    "data_type": "boolean",
                    "measurement_boundary": "synthetic",
                    "semantically_verified": True,
                    "freshness_seconds": 60,
                    "categorical_mapping": transform,
                }
            ],
        }
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("cooling", True), ("idle", False), ("off", False), ("heating", False), ("fan", False)],
)
def test_explicit_valid_tokens_keep_native_binding_and_evidence(raw: str, expected: bool) -> None:
    config = load_configuration(document(TRANSFORM))
    assert load_configuration(config.to_dict()) == config
    mapping = config.source_mappings[0]
    assert mapping.entity_id == "climate.synthetic" and mapping.entity_attribute == "hvac_action"
    report = SourceReport(
        raw,
        None,
        NOW + timedelta(seconds=2),
        observed_at=NOW,
        valid_until=NOW + timedelta(seconds=30),
        reported_entity_id="climate.synthetic",
    )
    observation, issue = normalize_report(report, mapping, config.logical_inputs[0])
    assert (
        issue is None and observation.normalized_value is expected and observation.raw_value == raw
    )
    assert (
        observation.observed_at == NOW
        and observation.received_at == report.received_at
        and observation.valid_until == report.valid_until
    )
    assert observation.is_fresh(NOW + timedelta(seconds=29), timedelta(seconds=60))
    assert not observation.is_fresh(NOW + timedelta(seconds=31), timedelta(seconds=60))


@pytest.mark.parametrize(
    "raw", ["unknown", "unavailable", "future_mode", "true", "false", "off ", True, False, None, 1]
)
def test_unmapped_or_invalid_tokens_never_coerce(raw: object) -> None:
    config = load_configuration(document(TRANSFORM))
    observation, issue = normalize_report(
        SourceReport(raw, None, NOW), config.source_mappings[0], config.logical_inputs[0]
    )
    assert observation.normalized_value is None and issue is ReportIssue.INVALID_TRANSFORMATION


@pytest.mark.parametrize("raw", ["unknown", "unavailable", "none", "null", ""])
def test_invalid_token_not_configurable(raw: str) -> None:
    with pytest.raises(ConfigurationError):
        load_configuration(document({raw: "false"}))


def test_only_true_false_transform_outputs_and_no_bypass() -> None:
    with pytest.raises(ConfigurationError):
        load_configuration(document({"cooling": "maybe"}))
    d = document(TRANSFORM)
    cast(list[dict[str, object]], d["source_mappings"])[0]["entity_id"] = "climate.another"
    with pytest.raises(ConfigurationError, match="bypasses the input registry"):
        load_configuration(d)


def test_backward_compatibility_and_cached_unavailable() -> None:
    config = load_configuration(document({}))
    mapping = config.source_mappings[0]
    logical = config.logical_inputs[0]
    for raw, expected in [("off", False), ("on", True), (True, True)]:
        obs, issue = normalize_report(SourceReport(raw, None, NOW), mapping, logical)
        assert issue is None and obs.normalized_value is expected
    config = load_configuration(document(TRANSFORM))
    mapping = config.source_mappings[0]
    logical = config.logical_inputs[0]
    raw = SourceReport("cooling", None, NOW)
    for report in (replace(raw, cached=True), replace(raw, status=ObservationStatus.UNKNOWN)):
        obs, issue = normalize_report(report, mapping, logical)
        assert obs.normalized_value is None
