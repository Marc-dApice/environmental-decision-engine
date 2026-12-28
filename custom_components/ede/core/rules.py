"""Bounded deterministic recommendations; no execution surface."""

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from json import dumps
from math import isfinite
from operator import ge, gt, le, lt
from typing import TYPE_CHECKING, cast

from .contracts import DataType, ScalarValue
from .observation import ObservationStatus, QualityClassification

if TYPE_CHECKING:
    from .source_manager import ResolvedInput


class Outcome(StrEnum):
    RECOMMEND = "recommend"
    DECLINE = "decline"
    WITHHOLD = "withhold"


class Comparison(StrEnum):
    EQ = "eq"
    NE = "ne"
    LT = "lt"
    LE = "le"
    GT = "gt"
    GE = "ge"


_NUMERIC = {Comparison.LT: lt, Comparison.LE: le, Comparison.GT: gt, Comparison.GE: ge}
_VALID_QUALITY = (QualityClassification.VERIFIED, QualityClassification.VALID)


def scalar_matches(value: object, kind: DataType) -> bool:
    if kind == DataType.NUMBER:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        try:
            return isfinite(value)
        except OverflowError:
            return False
    if kind == DataType.BOOLEAN:
        return isinstance(value, bool)
    return isinstance(value, str)


@dataclass(frozen=True, slots=True)
class Condition:
    input_id: str
    comparison: Comparison
    value: ScalarValue
    data_type: DataType

    def to_dict(self) -> dict[str, object]:
        return {"input": self.input_id, "op": self.comparison.value, "value": self.value}

    def matches(self, state: ScalarValue | None) -> bool | None:
        if not scalar_matches(state, self.data_type):
            return None
        if self.comparison == Comparison.EQ:
            return state == self.value
        if self.comparison == Comparison.NE:
            return state != self.value
        return bool(_NUMERIC[self.comparison](cast(float, state), cast(float, self.value)))


@dataclass(frozen=True, slots=True)
class Clause:
    identifier: str
    outcome: Outcome
    when: tuple[Condition, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.identifier,
            "outcome": self.outcome.value,
            "when": [condition.to_dict() for condition in self.when],
        }


@dataclass(frozen=True, slots=True)
class ShadowRule:
    identifier: str
    output: str
    required_inputs: tuple[str, ...]
    clauses: tuple[Clause, ...]
    priority: int = 100

    @property
    def input_ids(self) -> frozenset[str]:
        return frozenset(self.required_inputs) | {
            check.input_id for clause in self.clauses for check in clause.when
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.identifier,
            "mode": "shadow",
            "output": self.output,
            "required_inputs": list(self.required_inputs),
            "clauses": [clause.to_dict() for clause in self.clauses],
            **({"priority": self.priority} if self.priority != 100 else {}),
        }


@dataclass(frozen=True, slots=True)
class CheckEvidence:
    input_id: str
    operator: str
    expected: ScalarValue
    result: str


@dataclass(frozen=True, slots=True)
class ClauseEvidence:
    identifier: str
    checks: tuple[CheckEvidence, ...]


@dataclass(frozen=True, slots=True)
class InputEvidence:
    input_id: str
    value: ScalarValue | None
    unit: str | None
    mapping_id: str | None
    source: str | None
    source_entity: str | None
    observed_at: str | None
    received_at: str | None
    valid_until: str | None
    quality: str
    selection_reason: str
    observation_id: str | None
    calculation: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class ShadowDecision:
    rule_id: str
    outcome: Outcome
    reason: str
    clause_id: str | None = None
    unavailable_inputs: tuple[str, ...] = ()
    output: str = ""
    evaluated_at: str | None = None
    revision: str | None = None
    checks: tuple[ClauseEvidence, ...] = ()
    required_checked: tuple[str, ...] = ()
    evidence: tuple[InputEvidence, ...] = ()
    priority: int = 100

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "id": self.rule_id,
            "output": self.output,
            "priority": self.priority,
            "evaluated_at": self.evaluated_at,
            "revision": self.revision,
            "mode": "shadow",
            "outcome": self.outcome.value,
            "reason": self.reason,
            "clause": self.clause_id,
            "unavailable_inputs": list(self.unavailable_inputs),
            "clauses_evaluated": [
                {"id": clause.identifier, "checks": [asdict(check) for check in clause.checks]}
                for clause in self.checks
            ],
            "required_checked": list(self.required_checked),
            "evidence": [asdict(item) for item in self.evidence],
            "action_sent": False,
        }


def evaluate(rule: ShadowRule, values: Mapping[str, ScalarValue | None]) -> ShadowDecision:
    """Use the first matched clause; never bypass unresolved higher priority."""
    checks: list[ClauseEvidence] = []

    def decision(
        outcome: Outcome,
        reason: str,
        clause: str | None = None,
        missing: tuple[str, ...] = (),
        required_checked: tuple[str, ...] = (),
    ) -> ShadowDecision:
        return ShadowDecision(
            rule.identifier,
            outcome,
            reason,
            clause,
            missing,
            output=rule.output,
            checks=tuple(checks),
            required_checked=required_checked,
            priority=rule.priority,
        )

    for clause in rule.clauses:
        results = [(check, check.matches(values.get(check.input_id))) for check in clause.when]
        checks.append(
            ClauseEvidence(
                clause.identifier,
                tuple(
                    CheckEvidence(
                        check.input_id,
                        check.comparison.value,
                        check.value,
                        "unavailable" if result is None else "passed" if result else "failed",
                    )
                    for check, result in results
                ),
            )
        )
        if any(result is False for _, result in results):
            continue
        unknown = {check.input_id for check, result in results if result is None}
        if unknown:
            return decision(
                Outcome.WITHHOLD, "unresolved_clause", clause.identifier, tuple(sorted(unknown))
            )
        if clause.outcome == Outcome.RECOMMEND:
            missing = tuple(key for key in rule.required_inputs if values.get(key) is None)
            if missing:
                return decision(
                    Outcome.WITHHOLD,
                    "missing_required_inputs",
                    clause.identifier,
                    missing,
                    rule.required_inputs,
                )
            return decision(
                clause.outcome,
                "matched_clause",
                clause.identifier,
                required_checked=rule.required_inputs,
            )
        return decision(clause.outcome, "matched_clause", clause.identifier)
    return decision(Outcome.WITHHOLD, "no_matching_clause")


def eligible_value(resolved: ResolvedInput, at: datetime) -> ScalarValue | None:
    """Do not pass stale, conflicting, unavailable, or unfit evidence through."""
    observation = resolved.observation
    if (
        observation is None
        or observation.status != ObservationStatus.AVAILABLE
        or resolved.quality not in _VALID_QUALITY
        or resolved.conflicts
        or resolved.valid_until is None
        or not observation.effective_timestamp <= at < resolved.valid_until
        or observation.received_at > at
        or not scalar_matches(resolved.value, resolved.data_type)
    ):
        return None
    return resolved.value


def _evidence(state: ResolvedInput, value: ScalarValue | None) -> InputEvidence:
    observation = state.observation
    fingerprint = None
    if observation is not None:
        source_snapshot = asdict(observation)
        fingerprint = sha256(
            dumps(source_snapshot, sort_keys=True, default=str).encode()
        ).hexdigest()
    mapping = next(
        (
            item.mapping_id
            for item in state.sources
            if item.physical_source_id == state.selected_source_id
        ),
        None,
    )
    return InputEvidence(
        state.logical_input_id,
        value,
        state.unit,
        mapping,
        state.selected_source_id,
        observation.source_entity_id if observation else None,
        observation.effective_timestamp.isoformat() if observation else None,
        observation.received_at.isoformat() if observation else None,
        state.valid_until.isoformat() if state.valid_until else None,
        state.quality.value,
        state.reason.value,
        fingerprint,
        observation.calculation.to_dict() if observation and observation.calculation else None,
    )


def evaluate_resolved(
    rules: tuple[ShadowRule, ...],
    resolve: Callable[[str], ResolvedInput],
    at: datetime,
    revision: str,
) -> tuple[ShadowDecision, ...]:
    """Freeze only consulted evidence from one evaluation cycle; never dispatch."""
    keys = sorted({key for rule in rules for key in rule.input_ids})
    inputs = {key: resolve(key) for key in keys}
    values = {key: eligible_value(state, at) for key, state in inputs.items()}
    decisions = []
    for rule in rules:
        result = evaluate(rule, values)
        used = set(result.required_checked) | {
            check.input_id for clause in result.checks for check in clause.checks
        }
        decisions.append(
            replace(
                result,
                evaluated_at=at.isoformat(),
                revision=revision,
                evidence=tuple(_evidence(inputs[key], values[key]) for key in sorted(used)),
            )
        )
    return tuple(decisions)


@dataclass(frozen=True, slots=True)
class Arbitration:
    """One output recommendation from a single immutable evaluation snapshot."""

    output: str
    outcome: Outcome
    reason: str
    priority: int | None
    selected: tuple[str, ...]
    blocking: tuple[str, ...]
    suppressed: tuple[str, ...]
    not_applicable: tuple[str, ...]
    evaluated_at: str | None
    revision: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "mode": "shadow",
            "output": self.output,
            "outcome": self.outcome.value,
            "reason": self.reason,
            "priority": self.priority,
            "selected_rules": list(self.selected),
            "blocking_rules": list(self.blocking),
            "suppressed_rules": list(self.suppressed),
            "not_applicable_rules": list(self.not_applicable),
            "evaluated_at": self.evaluated_at,
            "revision": self.revision,
            "action_sent": False,
        }


def arbitrate(decisions: tuple[ShadowDecision, ...]) -> tuple[Arbitration, ...]:
    """Lower priority number wins; unknown and equal-rank conflicts fail closed.

    A rule with no matching clause is not applicable, not a veto. An explicit
    or unresolved withhold remains a veto at its priority. A lower-priority
    recommendation can never bypass a higher-priority unresolved rule.
    """
    outputs: dict[str, list[ShadowDecision]] = {}
    for decision in decisions:
        outputs.setdefault(decision.output, []).append(decision)
    results: list[Arbitration] = []
    for output, group in sorted(outputs.items()):
        ordered = sorted(group, key=lambda item: (item.priority, item.rule_id))
        snapshot = {(item.evaluated_at, item.revision) for item in ordered}
        if len(snapshot) != 1:
            results.append(
                Arbitration(
                    output,
                    Outcome.WITHHOLD,
                    "inconsistent_snapshot",
                    None,
                    (),
                    tuple(item.rule_id for item in ordered),
                    (),
                    (),
                    None,
                    None,
                )
            )
            continue
        at, revision = next(iter(snapshot))
        active = [item for item in ordered if item.reason != "no_matching_clause"]
        skipped = tuple(item.rule_id for item in ordered if item.reason == "no_matching_clause")
        if not active:
            results.append(
                Arbitration(
                    output,
                    Outcome.WITHHOLD,
                    "no_applicable_rule",
                    None,
                    (),
                    (),
                    (),
                    skipped,
                    at,
                    revision,
                )
            )
            continue
        rank = active[0].priority
        top = [item for item in active if item.priority == rank]
        suppressed = tuple(item.rule_id for item in active if item.priority != rank)
        outcomes = {item.outcome for item in top}
        top_ids = tuple(item.rule_id for item in top)
        selected: tuple[str, ...]
        blocking: tuple[str, ...]
        if Outcome.WITHHOLD in outcomes:
            outcome, reason = Outcome.WITHHOLD, "priority_withheld"
            selected, blocking = (), top_ids
        elif len(outcomes) > 1:
            outcome, reason = Outcome.WITHHOLD, "priority_conflict"
            selected, blocking = (), top_ids
        else:
            outcome, reason = top[0].outcome, "priority_selected"
            selected, blocking = top_ids, ()
        results.append(
            Arbitration(
                output,
                outcome,
                reason,
                rank,
                selected,
                blocking,
                suppressed,
                skipped,
                at,
                revision,
            )
        )
    return tuple(results)
