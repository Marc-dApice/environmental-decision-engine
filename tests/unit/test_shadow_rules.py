"""Portable EDE configuration, source resolution and fail-closed rule tests."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from custom_components.ede.core.assurance import Assurance
from custom_components.ede.core.configuration import load_configuration, shadow_rule_document
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.history import SQLiteHistory
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.observation import QualityClassification
from custom_components.ede.core.reliability import Evidence
from custom_components.ede.core.rules import Outcome, eligible_value, evaluate

ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 1, 1, tzinfo=UTC)
INPUT = "energy.solar.power"


def document() -> dict[str, Any]:
    with (ROOT / "examples/configuration.synthetic.json").open(encoding="utf-8") as handle:
        raw = json.load(handle)
    return {
        **raw,
        "rules": [
            {
                "id": "demo_review",
                "mode": "shadow",
                "output": INPUT,
                "required_inputs": [INPUT, "energy.guard"],
                "clauses": [
                    {
                        "id": "block",
                        "when": [{"input": "energy.guard", "op": "eq", "value": True}],
                        "outcome": "decline",
                    },
                    {
                        "id": "power",
                        "when": [{"input": INPUT, "op": "gt", "value": 500}],
                        "outcome": "recommend",
                    },
                ],
            }
        ],
        "logical_inputs": [
            *raw["logical_inputs"],
            {
                "identifier": "energy.guard",
                "domain": "energy",
                "display_name": "Synthetic guard",
                "data_type": "boolean",
                "measurement_semantics": "Synthetic guard",
            },
        ],
        "source_mappings": [
            *raw["source_mappings"],
            {
                "identifier": "source.synthetic.demo_guard",
                "logical_input_id": "energy.guard",
                "physical_source_id": "synthetic.demo_guard",
                "integration_domain": "synthetic",
                "entity_id": "binary_sensor.synthetic_guard",
                "measurement_boundary": "Synthetic guard",
                "data_type": "boolean",
                "priority": 10,
                "semantically_verified": True,
            },
        ],
    }


def test_actual_config_import_and_schema_roundtrip() -> None:
    doc = load_configuration(document())
    schema = json.loads(
        (ROOT / "custom_components/ede/schemas/config-v1.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(doc.to_dict())
    assert load_configuration(doc.to_dict()) == doc
    assert len(doc.rules) == 1


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda r: r.update(output="unknown"), "unknown logical input"),
        (lambda r: r.update(mode="live"), "only explicit shadow"),
        (lambda r: r.update(service="anything"), "unknown field"),
        (lambda r: r.update(id="not a slug"), "lower-case slug"),
        (lambda r: r.update(required_inputs=[INPUT, INPUT]), "duplicate required input"),
        (lambda r: r.update(required_inputs=["energy.nonexistent"]), "unknown logical input"),
        (lambda r: r.update(clauses=[]), "must contain between"),
        (lambda r: r.update(clauses=r["clauses"] * 2), "duplicate clause"),
        (lambda r: r["clauses"][0].update(outcome="execute"), "unsupported shadow outcome"),
        (lambda r: r["clauses"][0]["when"][0].update(op="lt"), "ordered comparison"),
        (lambda r: r["clauses"][0]["when"][0].update(op="python"), "unsupported comparison"),
        (lambda r: r["clauses"][0]["when"][0].update(value=1), "finite boolean"),
        (lambda r: r["clauses"][1]["when"][0].update(value=True), "finite number"),
        (lambda r: r["clauses"][1]["when"][0].update(value=1e999), "finite number"),
        (lambda r: r["clauses"][1]["when"][0].update(value=10**1000), "finite number"),
    ],
)
def test_rule_contract_rejects_non_declarative_or_unsafe_values(
    mutation: Callable[[dict[str, Any]], None], message: str
) -> None:
    payload = document()
    mutation(payload["rules"][0])
    with pytest.raises(ConfigurationError, match=message):
        load_configuration(payload)


def test_decision_priority_unknown_no_match_and_guard() -> None:
    (rule,) = load_configuration(document()).rules
    assert evaluate(rule, {"energy.guard": True}).outcome is Outcome.DECLINE
    unresolved = evaluate(rule, {INPUT: 900})
    assert unresolved.outcome is Outcome.WITHHOLD
    assert unresolved.unavailable_inputs == ("energy.guard",)
    assert evaluate(rule, {"energy.guard": False, INPUT: 500}).reason == "no_matching_clause"
    assert evaluate(rule, {"energy.guard": False, INPUT: 900}).outcome is Outcome.RECOMMEND
    assert evaluate(rule, {"energy.guard": False, INPUT: 900}).to_dict()["action_sent"] is False
    modified = replace(rule, required_inputs=(INPUT, "energy.guard", "energy.extra"))
    assert (
        evaluate(modified, {"energy.guard": False, INPUT: 900}).reason == "missing_required_inputs"
    )


def test_actual_assurance_source_and_rule_path_fails_closed_on_expiry() -> None:
    cfg = load_configuration(document())
    store = SQLiteHistory(":memory:")
    assurance = Assurance(cfg, store, AT)
    assert assurance.shadow_decisions(AT)[0].outcome == Outcome.WITHHOLD
    assert assurance.report(
        "source.synthetic.demo_guard", SourceReport(True, None, AT, AT), evidence=Evidence.PROVIDER
    )
    assert assurance.shadow_decisions(AT)[0].outcome == Outcome.DECLINE
    t2 = AT + timedelta(seconds=1)
    assert assurance.report(
        "source.synthetic.demo_guard", SourceReport(False, None, t2, t2), evidence=Evidence.PROVIDER
    )
    assert assurance.report(
        "source.synthetic.solar_primary", SourceReport(900, "W", t2, t2), evidence=Evidence.PROVIDER
    )
    resolved = assurance.result(INPUT)
    assert eligible_value(resolved, t2) == 900
    assert eligible_value(replace(resolved, quality=QualityClassification.DEGRADED), t2) is None
    assert eligible_value(resolved, AT) is None
    assert assurance.shadow_decisions(t2)[0].outcome == Outcome.RECOMMEND
    assert assurance.shadow_decisions(t2 + timedelta(seconds=91))[0].outcome == Outcome.WITHHOLD


def test_duplicate_rule_and_rule_budget() -> None:
    payload = document()
    payload["rules"] *= 2
    with pytest.raises(ConfigurationError, match="duplicate rule"):
        load_configuration(payload)
    payload["rules"] *= 9
    with pytest.raises(ConfigurationError, match="at most 16"):
        load_configuration(payload)


def test_monitoring_without_rules_still_resolves_normally() -> None:
    data = document()
    data["rules"] = []
    store = SQLiteHistory(":memory:")
    try:
        assurance = Assurance(load_configuration(data), store, AT)
        assert assurance.report(
            "source.synthetic.solar_primary",
            SourceReport(900, "W", AT, AT),
            evidence=Evidence.PROVIDER,
        )
        assert assurance.result(INPUT).value == 900
        assert assurance.shadow_decisions(AT) == ()
    finally:
        store.close()


def test_admin_runtime_status_returns_shadow_only_snapshot() -> None:
    from types import SimpleNamespace
    from typing import cast
    from zoneinfo import ZoneInfo

    from custom_components.ede.runtime import Runtime

    cfg = load_configuration(document())
    now = datetime.now(UTC)
    storage = SQLiteHistory(":memory:")
    try:
        monitor = Assurance(cfg, storage, now)
        assert monitor.report(
            "source.synthetic.demo_guard",
            SourceReport(True, None, now, now),
            evidence=Evidence.PROVIDER,
        )
        runtime = cast(
            Runtime,
            SimpleNamespace(
                document=cfg,
                _monitor=monitor,
                _clock=now,
                _mappings={},
                zone=ZoneInfo("UTC"),
                _decisions=monitor.shadow_decisions(now),
            ),
        )
        status = Runtime._status(runtime)
        decisions = cast(list[dict[str, object]], status["shadow_decisions"])
        assert len(decisions) == 1
        assert decisions[0]["action_sent"] is False
        assert decisions[0]["output"] == INPUT
        assert decisions[0]["outcome"] == "decline"
        assert decisions[0]["evaluated_at"] == now.isoformat()
        assert decisions[0]["clauses_evaluated"] == [
            {
                "id": "block",
                "checks": [
                    {
                        "input_id": "energy.guard",
                        "operator": "eq",
                        "expected": True,
                        "result": "passed",
                    }
                ],
            }
        ]
        evidence = cast(list[dict[str, object]], decisions[0]["evidence"])
        assert [item["input_id"] for item in evidence] == ["energy.guard"]
        assert evidence[0]["value"] is True
        assert evidence[0]["mapping_id"] == "source.synthetic.demo_guard"
        assert decisions[0]["revision"] == cfg.revision
        assert evidence[0]["observation_id"]
        later = now + timedelta(seconds=1)
        assert monitor.report(
            "source.synthetic.demo_guard",
            SourceReport(False, None, later, later),
            evidence=Evidence.PROVIDER,
        )
        assert Runtime._status(runtime)["shadow_decisions"] == decisions
        newer = monitor.shadow_decisions(later)[0]
        assert newer.evidence[0].observation_id != evidence[0]["observation_id"]
        assert newer.outcome is Outcome.WITHHOLD
    finally:
        storage.close()


def test_explicit_replacement_preserves_other_rules_inputs_and_clause_identity() -> None:
    raw = document()
    raw["rules"] += [{**raw["rules"][0], "id": "another_rule"}]
    current = load_configuration(raw)
    before = current.to_dict()
    rule = current.rules[0].to_dict()
    clauses = list(reversed(cast(list[dict[str, object]], rule["clauses"])))
    replacement = {**rule, "clauses": clauses}
    candidate = load_configuration(
        shadow_rule_document(current, replacement, edit_rule_id="demo_review")
    )
    assert current.to_dict() == before
    assert candidate.rules[1] == current.rules[1]
    assert candidate.rules[0].identifier == current.rules[0].identifier
    assert candidate.rules[0].clauses == tuple(reversed(current.rules[0].clauses))
    assert {k: v for k, v in candidate.to_dict().items() if k != "rules"} == {
        k: v for k, v in before.items() if k != "rules"
    }


def test_explicit_edit_cannot_append_or_rename_a_rule() -> None:
    current = load_configuration(document())
    rule = current.rules[0].to_dict()
    with pytest.raises(ConfigurationError, match="cannot be changed"):
        shadow_rule_document(current, {**rule, "id": "renamed"}, edit_rule_id="demo_review")
    with pytest.raises(ConfigurationError, match="no longer exists"):
        shadow_rule_document(current, {**rule, "id": "missing"}, edit_rule_id="missing")
    with pytest.raises(ConfigurationError, match="duplicate rule"):
        load_configuration(shadow_rule_document(current, rule))


def test_edit_at_rule_limit_and_reject_invalid_replacement() -> None:
    raw = document()
    raw["rules"] *= 16
    raw["rules"] = [{**rule, "id": f"rule_{index}"} for index, rule in enumerate(raw["rules"])]
    current = load_configuration(raw)
    rule = current.rules[8].to_dict()
    edited = load_configuration(shadow_rule_document(current, rule, edit_rule_id="rule_8"))
    assert edited.rules == current.rules
    with pytest.raises(ConfigurationError, match="at most 16"):
        load_configuration(shadow_rule_document(current, {**rule, "id": "extra"}))
    with pytest.raises(ConfigurationError, match="only explicit shadow"):
        load_configuration(
            shadow_rule_document(current, {**rule, "mode": "active"}, edit_rule_id="rule_8")
        )
