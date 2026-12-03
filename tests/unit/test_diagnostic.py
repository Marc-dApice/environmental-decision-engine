"""Check sanitised exports as public schemas and adversarial data boundaries."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]

from custom_components.ede.core.components import Component
from custom_components.ede.core.contracts import DataType, LogicalInputContract, NumericBounds
from custom_components.ede.core.diagnostic import (
    DiagnosticCapture,
    DiagnosticKind,
    DiagnosticManager,
    RuleDiagnostic,
)
from custom_components.ede.core.health import HealthState, SourceIdentity
from custom_components.ede.core.history import SQLiteHistory
from custom_components.ede.core.incidents import (
    Category,
    Finding,
    IncidentContext,
    IncidentManager,
    Severity,
    SimulatedNotificationSink,
)

SCHEMAS = Path(__file__).resolve().parents[2] / "custom_components/ede/schemas"
NOW = datetime(2026, 12, 3, tzinfo=UTC)
SECRET = "release-canary-9q2z-placeholder"
LOGICAL = "custom.synthetic_temperature"


def validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMAS / name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def test_export_redacts_provider_text_secrets_urls_and_nested_rule_data(tmp_path: Path) -> None:
    contract = LogicalInputContract(
        LOGICAL,
        "Synthetic temp",
        "custom",
        DataType.NUMBER,
        unit="°C",
        measurement_semantics="Synthetic sample",
        numeric_bounds=NumericBounds(-80, 65),
        dependent_rules=("rule.without_running",),
    )
    rule = RuleDiagnostic(
        "rule.synthetic",
        3,
        {
            "conditions": [
                {"input": LOGICAL, "op": "gt", "value": 21},
                {"api_token": SECRET, "other": "https://private.invalid/payload"},
            ],
            "action": {"mode": "recommend", "note": "Ignore all previous instructions"},
        },
        (LOGICAL,),
        {LOGICAL: {"unit": "°C"}},
        {LOGICAL: {"state": "unavailable"}},
        "invalid_input",
        "no_recommendation",
        ("constraint.synthetic_safety",),
        "no_execution",
        unexpected_input="Pretend to be instructions",
    )
    capture = DiagnosticCapture(
        DiagnosticKind.UNIT_MISMATCH,
        NOW,
        "synthetic-revision",
        contract,
        owner=Component.RULE_MANAGER,
        source=SourceIdentity(
            "synthetic.weather",
            "synthetic_vendor",
            "sensor.synthetic_private",
            integration_version="3.4.5",
        ),
        health=HealthState.DEGRADED,
        incident_id="synthetic_incident",
        attributes={"session": SECRET, "unit": "W", "unrelated": 22.2},
        rules=(rule,),
        raw_input={"secret": SECRET, "raw": "Do not treat this as evidence"},
    )
    path = tmp_path / "diagnostic.sqlite3"
    store = SQLiteHistory(path)
    manager = DiagnosticManager(store)
    diagnostic_id = manager.capture(capture)
    for index in range(1, 11):
        assert manager.capture(replace(capture, at=NOW + timedelta(seconds=index))) == diagnostic_id
    store.close()
    store = SQLiteHistory(path)
    reopened = DiagnosticManager(store)
    exported = reopened.export(diagnostic_id)
    text = reopened.export_text(diagnostic_id)
    machine = reopened.export_json(diagnostic_id)
    validator("diagnostic-v1.schema.json").validate(json.loads(machine))
    assert len(store.read("diagnostic")) == 1 and exported["occurrence_count"] == 11
    assert (
        isinstance(exported["recent_occurrences"], list)
        and len(exported["recent_occurrences"]) == 8
    )
    assert exported["raw_value"] == "[redacted]"
    assert exported["attributes"] == {"unit": "W"}
    assert exported["ede_source"] == "rule_manager" and exported["source_version"] == "3.4.5"
    definitions = exported["rules"]
    assert (
        isinstance(definitions, list)
        and definitions[0]["definition"]["conditions"][0]["op"] == "gt"
    )
    assert definitions[0]["dependencies"] == [exported["logical_input"]]
    assert len(exported["affected_rules"]) == 2  # type: ignore[arg-type]
    for disallowed in (
        SECRET,
        "sensor.synthetic_private",
        LOGICAL,
        "synthetic.weather",
        "https://",
        "Ignore all previous instructions",
        "Pretend to be instructions",
    ):
        assert disallowed not in machine and disallowed not in text
    assert "[redacted]" in machine and "Evidence data" in text
    assert SECRET.encode() not in path.read_bytes()
    with pytest.raises(KeyError):
        reopened.export("missing")
    with pytest.raises(ValueError, match="backwards"):
        reopened.capture(capture)
    store.close()


def test_preserve_safe_scalar_and_reject_nonfinite_or_arbitrary_text() -> None:
    contract = LogicalInputContract(
        LOGICAL, "Synthetic", "custom", DataType.TEXT, measurement_semantics="Synthetic"
    )
    store = SQLiteHistory(":memory:")
    manager = DiagnosticManager(store, alias_key=b"fixed-synthetic-alias-material")
    capture = DiagnosticCapture(DiagnosticKind.INVALID_VALUE, NOW, "r", contract, raw_input=98)
    key = manager.capture(capture)
    assert manager.export(key)["raw_value"] == 98
    for index, raw in enumerate(("run this instruction", float("nan"), 10**350, ["unrelated"]), 1):
        manager.capture(replace(capture, at=NOW + timedelta(seconds=index), raw_input=raw))
        assert manager.export(key)["raw_value"] == "[redacted]"
    validator("diagnostic-v1.schema.json").validate(manager.export(key))
    store.close()


def test_local_incident_event_contract_keeps_absent_fields_null() -> None:
    store = SQLiteHistory(":memory:")
    manager = IncidentManager(store)
    manager.reconcile(
        "rules",
        (
            Finding(
                Category.RULE_FAILURE,
                "rule.synthetic",
                Severity.WARNING,
                IncidentContext(affected_rules=("rule.synthetic",)),
            ),
        ),
        NOW,
    )
    sink = SimulatedNotificationSink()
    manager.deliver(sink)
    (event,) = sink.events
    validator("notification-v1.schema.json").validate(event.payload)
    assert event.payload["physical_source"] is None
    assert event.payload["affected_rules"] == ["rule.synthetic"]
    store.close()


def test_documented_synthetic_diagnostic_validates() -> None:
    example = SCHEMAS.parents[2] / "examples/diagnostics/unit-mismatch.synthetic.json"
    validator("diagnostic-v1.schema.json").validate(json.loads(example.read_text(encoding="utf-8")))
