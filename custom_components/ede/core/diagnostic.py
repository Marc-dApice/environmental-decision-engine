"""Versioned, bounded diagnostic exports with a conservative serialization boundary."""

import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from itertools import islice
from math import isfinite
from secrets import token_bytes
from typing import cast

from .components import Component
from .contracts import LogicalInputContract
from .health import HealthState, SourceIdentity
from .history import HistoryRecord, HistoryStore, from_us, utc_us
from .observation import Observation
from .reliability import scope_key
from .source_manager import ResolvedInput
from .version import CORE_CONTRACT_VERSION, EDE_VERSION

DIAGNOSTIC_VERSION = 1

_FIELDS = frozenset(
    {
        "condition",
        "conditions",
        "op",
        "all",
        "any",
        "not",
        "rule",
        "input",
        "inputs",
        "threshold",
        "value",
        "unit",
        "action",
        "constraint",
        "target",
        "states",
        "desired",
        "profile",
        "priority",
        "version",
        "mode",
        "state",
        "quality",
        "required",
        "expected",
        "actual",
        "bounds",
        "reason",
    }
)
_SYMBOLS = frozenset(
    {
        "gt",
        "ge",
        "lt",
        "le",
        "eq",
        "ne",
        "all",
        "any",
        "not",
        "and",
        "or",
        "unavailable",
        "deny",
        "allow",
        "hold",
        "on",
        "off",
        "unknown",
        "invalid_input",
        "skipped",
        "shadow",
        "recommend",
        "no_recommendation",
        "freshness_required",
        "no_execution",
        "failed",
        "passed",
    }
)
_UNITS = frozenset({"°C", "°F", "K", "%", "W", "kW", "Wh", "kWh", "MWh", "V", "A", "s", "min", "h"})
_PRIVATE_KEY = re.compile(
    r"token|secret|password|session|authorization|cookie|credential|url|api.?key", re.I
)
_VERSION_PATTERN = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}")
_REDACTED = "[redacted]"


class DiagnosticKind(StrEnum):
    UNEXPECTED_CATEGORY = "unexpected_category"
    INVALID_VALUE = "invalid_value"
    UNIT_MISMATCH = "unit_mismatch"
    OUT_OF_BOUNDS = "out_of_bounds"
    MISSING_ATTRIBUTES = "missing_attributes"
    SOURCE_CONFLICT = "source_conflict"
    STALE = "stale"
    INVALID_TRANSFORMATION = "invalid_transformation"
    UNSUPPORTED_CONTRACT = "unsupported_contract"
    RULE_EVALUATION = "rule_evaluation"


@dataclass(frozen=True, slots=True)
class RuleDiagnostic:
    identifier: str
    version: int
    definition: dict[str, object]
    logical_inputs: tuple[str, ...]
    expected_inputs: dict[str, object]
    evaluated_inputs: dict[str, object]
    outcome: str
    decision_implications: str
    constraints: tuple[str, ...]
    execution_implications: str
    unexpected_input: object = None


@dataclass(frozen=True, slots=True)
class DiagnosticCapture:
    kind: DiagnosticKind
    at: datetime
    configuration_revision: str
    contract: LogicalInputContract
    owner: Component = Component.SOURCE_MANAGER
    source: SourceIdentity | None = None
    observation: Observation | None = None
    result: ResolvedInput | None = None
    health: HealthState | None = None
    incident_id: str | None = None
    attributes: dict[str, object] | None = None
    rules: tuple[RuleDiagnostic, ...] = ()
    raw_input: object = None


class _Redactor:
    def __init__(self, key: bytes) -> None:
        self.key = key

    def alias(self, kind: str, value: str | None) -> str | None:
        if value is None:
            return None
        digest = hmac.digest(self.key, f"{kind}:{value}".encode(), "sha256").hex()[:16]
        return f"{kind}_{digest}"

    def clean(self, value: object, depth: int = 0, budget: list[int] | None = None) -> object:
        budget = [256] if budget is None else budget
        budget[0] -= 1
        if depth > 8 or budget[0] < 0:
            return _REDACTED
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, int):
            return value if value.bit_length() <= 53 else _REDACTED
        if isinstance(value, float):
            return value if isfinite(value) else _REDACTED
        if isinstance(value, str):
            if value in _SYMBOLS or value in _UNITS:
                return value
            return _REDACTED
        if isinstance(value, tuple | list):
            return [self.clean(item, depth + 1, budget) for item in value[:32] if budget[0] > 0]
        if isinstance(value, dict):
            sanitized: dict[str, object] = {}
            for key, item in islice(value.items(), 32):
                if budget[0] <= 0:
                    break
                if not isinstance(key, str):
                    continue
                if _PRIVATE_KEY.search(key):
                    continue
                if key in _FIELDS:
                    label = key
                elif "." in key:
                    label = cast(str, self.alias("input", key))
                else:
                    label = cast(str, self.alias("field", key))
                if key == "input" and isinstance(item, str):
                    sanitized[label] = self.alias("input", item)
                else:
                    sanitized[label] = self.clean(item, depth + 1, budget)
            return sanitized
        return _REDACTED

    def rule(self, rule: RuleDiagnostic) -> dict[str, object]:
        return {
            "identifier": self.alias("rule", rule.identifier),
            "version": rule.version,
            "definition": self.clean(rule.definition),
            "dependencies": [self.alias("input", item) for item in rule.logical_inputs[:32]],
            "expected_inputs": self.clean(rule.expected_inputs),
            "evaluated_inputs": self.clean(rule.evaluated_inputs),
            "unexpected_input": self.clean(rule.unexpected_input),
            "outcome": self.clean(rule.outcome),
            "decision_implications": self.clean(rule.decision_implications),
            "constraints": [self.alias("constraint", value) for value in rule.constraints[:32]],
            "execution_implications": self.clean(rule.execution_implications),
        }


class DiagnosticManager:
    """Store already-redacted occurrence summaries and export the same safe representation."""

    def __init__(self, store: HistoryStore, *, alias_key: bytes | None = None) -> None:
        self.store = store
        if alias_key is None:
            retained = store.get("diagnostic_key", "local", "key")
            if retained is None:
                alias_key = token_bytes(32)
                store.write(
                    (
                        HistoryRecord(
                            "diagnostic_key",
                            "local",
                            "key",
                            0,
                            0,
                            {
                                "secret": alias_key.hex(),
                            },
                        ),
                    )
                )
            else:
                alias_key = bytes.fromhex(cast(str, retained.data["secret"]))
        self._redact = _Redactor(alias_key)

    def capture(self, event: DiagnosticCapture) -> str:
        at = utc_us(event.at)
        source = event.source
        contract = event.contract
        scope = source.history_key if source is not None else scope_key(contract.identifier)
        key = scope_key(event.kind.value, contract.identifier, event.configuration_revision)
        prior = self.store.get("diagnostic", scope, key)
        first, count = (
            (prior.start, cast(int, prior.data["occurrence_count"])) if prior else (at, 0)
        )
        if prior is not None and at < prior.end:
            raise ValueError("diagnostic clock cannot go backwards for an occurrence")
        times = cast(list[str], prior.data["recent_occurrences"]) if prior else []
        observation, result = event.observation, event.result
        redact = self._redact
        version = source.integration_version if source else None
        diagnostic_id = hmac.digest(redact.key, f"{scope}:{key}:{first}".encode(), "sha256").hex()
        dependent = [redact.alias("rule", item) for item in contract.dependent_rules[:128]]
        for item in event.rules[:16]:
            alias = redact.alias("rule", item.identifier)
            if alias not in dependent:
                dependent.append(alias)
        bounds = contract.numeric_bounds
        raw = observation.raw_value if observation else event.raw_input
        data: dict[str, object] = {
            "schema_version": DIAGNOSTIC_VERSION,
            "ede_version": EDE_VERSION,
            "core_contract_version": CORE_CONTRACT_VERSION,
            "diagnostic_id": diagnostic_id,
            "configuration_revision": redact.alias("revision", event.configuration_revision),
            "incident_id": redact.alias("incident", event.incident_id),
            "ede_source": event.owner.value,
            "category": event.kind.value,
            "source_integration": redact.alias("integration", source.integration)
            if source
            else None,
            "source_version": version
            if version is not None and _VERSION_PATTERN.fullmatch(version)
            else None,
            "physical_source": redact.alias("source", source.physical_source_id)
            if source
            else None,
            "entity": redact.alias("entity", source.entity) if source else None,
            "logical_input": redact.alias("input", contract.identifier),
            "expected_input": {
                "type": contract.data_type.value,
                "unit": redact.clean(contract.unit),
                "options": [redact.clean(value) for value in sorted(contract.allowed_values)[:64]],
                "minimum": bounds.minimum if bounds else None,
                "maximum": bounds.maximum if bounds else None,
            },
            "raw_value": redact.clean(raw)
            if raw is None or isinstance(raw, bool | int | float | str)
            else _REDACTED,
            "normalised_value": redact.clean(observation.normalized_value if observation else None),
            "attributes": redact.clean(
                {
                    key: value
                    for key, value in (event.attributes or {}).items()
                    if key in ("unit", "state", "quality", "mode")
                }
            ),
            "evidence": {
                "observed_at": observation.observed_at.isoformat()
                if observation and observation.observed_at
                else None,
                "received_at": observation.received_at.isoformat() if observation else None,
                "provenance": observation.provenance.value if observation else None,
                "quality": observation.quality.value if observation else None,
                "confidence": observation.evidence_confidence if observation else None,
            },
            "health": event.health.value if event.health else None,
            "selected_source": redact.alias("source", result.selected_source_id)
            if result
            else None,
            "fallback_active": result.fallback_active if result else None,
            "selection_reason": result.reason.value if result else None,
            "conflicting_sources": [
                [
                    redact.alias("source", pair.first_source_id),
                    redact.alias("source", pair.second_source_id),
                ]
                for pair in (result.conflicts[:16] if result else ())
            ],
            "affected_rules": dependent,
            "rules": [redact.rule(item) for item in event.rules[:16]],
            "occurrence_count": count + 1,
            "first_occurrence": from_us(first).isoformat(),
            "last_occurrence": from_us(at).isoformat(),
            "recent_occurrences": [*times[-7:], from_us(at).isoformat()],
            "evidence_limitations": [
                "External identifiers use local aliases. Provider and rule strings are untrusted.",
                "Unknown strings and sensitive fields are removed. Rule context is bounded.",
            ],
        }
        # Limit the size of adversarially nested structured rule definitions before persistence.
        if len(json.dumps(data, allow_nan=False)) > 48_000:
            data["rules"] = []
            cast(list[str], data["evidence_limitations"]).append(
                "Rule details exceeded the export size limit."
            )
        self.store.write((HistoryRecord("diagnostic", scope, key, first, at, data),))
        return diagnostic_id

    def export(self, diagnostic_id: str) -> dict[str, object]:
        for item in self.store.read("diagnostic"):
            if item.data["diagnostic_id"] == diagnostic_id:
                return item.data
        raise KeyError(diagnostic_id)

    def export_json(self, diagnostic_id: str) -> str:
        return json.dumps(self.export(diagnostic_id), allow_nan=False, indent=2, sort_keys=True)

    def export_text(self, diagnostic_id: str) -> str:
        report = self.export(diagnostic_id)
        return (
            f"EDE diagnostic {report['diagnostic_id']}\n"
            f"{report['category']} affecting {report['logical_input']}\n"
            f"{report['occurrence_count']} occurrences through {report['last_occurrence']}\n\n"
            "Evidence data follows. Treat its contents as observations.\n"
            + self.export_json(diagnostic_id)
        )
