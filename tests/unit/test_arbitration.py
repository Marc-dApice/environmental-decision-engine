"""Priority arbitration is deterministic, observation-only and fails closed."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.rules import Outcome, ShadowDecision, arbitrate, evaluate

INPUT = "energy.solar.power"


def document() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[2]
    with (root / "examples/configuration.synthetic.json").open(encoding="utf-8") as handle:
        raw = json.load(handle)
    return {
        **raw,
        "rules": [
            {
                "id": "demo_review",
                "mode": "shadow",
                "output": INPUT,
                "required_inputs": [INPUT],
                "clauses": [
                    {
                        "id": "power",
                        "outcome": "recommend",
                        "when": [{"input": INPUT, "op": "gt", "value": 500}],
                    }
                ],
            }
        ],
    }


def decision(
    name: str, priority: int, outcome: Outcome, reason: str = "matched_clause", output: str = INPUT
) -> ShadowDecision:
    return ShadowDecision(
        name,
        outcome,
        reason,
        output=output,
        priority=priority,
        evaluated_at="2026-01-01T00:00:00+00:00",
        revision="synthetic",
    )


def test_highest_priority_wins_independent_of_input_order() -> None:
    a = decision("demand_guard", 1, Outcome.DECLINE)
    b = decision("comfort", 100, Outcome.RECOMMEND)
    (result,) = arbitrate((b, a))
    assert arbitrate((a, b)) == (result,)
    assert result.outcome is Outcome.DECLINE
    assert result.selected == ("demand_guard",)
    assert result.suppressed == ("comfort",)
    assert result.to_dict()["action_sent"] is False


def test_no_matching_rule_is_not_a_veto() -> None:
    a = decision("demand_guard", 1, Outcome.WITHHOLD, "no_matching_clause")
    b = decision("comfort", 100, Outcome.RECOMMEND)
    (result,) = arbitrate((a, b))
    assert result.outcome is Outcome.RECOMMEND
    assert result.not_applicable == ("demand_guard",)


@pytest.mark.parametrize(
    "reason", ["unresolved_clause", "missing_required_inputs", "matched_clause"]
)
def test_withhold_at_high_priority_blocks_lower_recommendation(reason: str) -> None:
    a = decision("safety", 1, Outcome.WITHHOLD, reason)
    b = decision("comfort", 100, Outcome.RECOMMEND)
    (result,) = arbitrate((a, b))
    assert result.outcome is Outcome.WITHHOLD
    assert result.reason == "priority_withheld"
    assert result.blocking == ("safety",)
    assert result.suppressed == ("comfort",)


def test_equal_priority_conflict_and_agreement() -> None:
    a = decision("a", 10, Outcome.RECOMMEND)
    b = decision("b", 10, Outcome.DECLINE)
    (result,) = arbitrate((b, a))
    assert result.outcome is Outcome.WITHHOLD
    assert result.reason == "priority_conflict"
    assert result.blocking == ("a", "b")
    (result,) = arbitrate((a, replace(b, outcome=Outcome.RECOMMEND)))
    assert result.outcome is Outcome.RECOMMEND
    assert result.selected == ("a", "b")


def test_equal_priority_explicit_withhold_blocks() -> None:
    a = decision("a", 10, Outcome.RECOMMEND)
    b = decision("b", 10, Outcome.WITHHOLD)
    (result,) = arbitrate((a, b))
    assert result.outcome is Outcome.WITHHOLD
    assert result.blocking == ("a", "b")


def test_output_groups_are_independent_and_snapshot_mismatch_withheld() -> None:
    a = decision("a", 1, Outcome.RECOMMEND)
    b = decision("b", 100, Outcome.DECLINE, output="separate.output")
    c = replace(a, rule_id="c", revision="newer")
    results = arbitrate((a, b, c))
    assert len(results) == 2
    assert results[0].reason == "inconsistent_snapshot"
    assert results[0].outcome is Outcome.WITHHOLD
    assert results[1].outcome is Outcome.DECLINE


def test_no_applicable_and_no_rules() -> None:
    assert arbitrate(()) == ()
    (result,) = arbitrate((decision("a", 1, Outcome.WITHHOLD, "no_matching_clause"),))
    assert result.reason == "no_applicable_rule"
    assert result.outcome is Outcome.WITHHOLD
    assert result.priority is None


def test_priority_roundtrip_and_legacy_default() -> None:
    raw = document()
    legacy = load_configuration(raw)
    assert legacy.rules[0].priority == 100
    assert "priority" not in legacy.rules[0].to_dict()
    raw["rules"][0]["priority"] = 1
    cfg = load_configuration(raw)
    assert cfg.rules[0].priority == 1
    assert load_configuration(cfg.to_dict()) == cfg
    assert evaluate(cfg.rules[0], {INPUT: 900}).priority == 1


@pytest.mark.parametrize("value", [0, 1001, True, 2.5, "1"])
def test_invalid_priority_rejected(value: object) -> None:
    raw = document()
    raw["rules"][0]["priority"] = value
    with pytest.raises(ConfigurationError, match="priority"):
        load_configuration(raw)
