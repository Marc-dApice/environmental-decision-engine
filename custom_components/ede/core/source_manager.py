"""Deterministic source resolution for independently configured consumers."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from itertools import combinations

from .calculations import Calculation, CalculationEvidence, ComponentEvidence, calculation_order
from .configuration import EDEConfiguration, measurement_scopes
from .contracts import (
    ConflictPolicy,
    DataType,
    EligibilityProfile,
    LogicalInputContract,
    MissingDataPolicy,
    ScalarValue,
    SourceMapping,
)
from .errors import ContractError
from .normalization import ReportIssue, SourceReport, normalize_report
from .observation import (
    Observation,
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
    require_aware,
)


class EligibilityReason(StrEnum):
    ELIGIBLE = "eligible"
    AWAITING_REPORT = "awaiting_report"
    UNKNOWN = "unknown"
    UNAVAILABLE = "unavailable"
    STALE = "stale"
    QUALITY = "quality"
    CONFIDENCE = "confidence"
    RECOVERING = "recovering"
    FAILOVER_DISABLED = "failover_disabled"
    SHARED_UPSTREAM = "shared_upstream"
    UPSTREAM_UNVERIFIED = "upstream_unverified"


class SelectionReason(StrEnum):
    NO_ELIGIBLE_SOURCE = "no_eligible_source"
    CONFLICT_WITHHELD = "conflict_withheld"
    PREFERRED = "preferred"
    PREFERRED_RESTORED = "preferred_restored"
    FALLBACK = "fallback"


@dataclass(frozen=True, slots=True)
class SourceEligibility:
    mapping_id: str
    physical_source_id: str
    priority: int
    reason: EligibilityReason
    upstream_dependency_id: str | None
    report_issue: ReportIssue | None
    recovery_count: int


@dataclass(frozen=True, slots=True)
class SourceConflict:
    first_source_id: str
    second_source_id: str
    shared_upstream_id: str | None


@dataclass(frozen=True, slots=True)
class ResolvedInput:
    """Shared result with full selected evidence retained for internal consumers."""

    logical_input_id: str
    data_type: DataType
    unit: str | None
    measurement_semantics: str
    measurement_scope: str | None
    eligibility_profile: EligibilityProfile
    missing_data_policy: MissingDataPolicy
    value: ScalarValue | None
    quality: QualityClassification
    selected_source_id: str | None
    preferred_source_id: str | None
    source_priority: int | None
    fallback_active: bool
    reason: SelectionReason
    observation: Observation | None
    valid_until: datetime | None
    conflicts: tuple[SourceConflict, ...]
    sources: tuple[SourceEligibility, ...]

    @property
    def available(self) -> bool:
        return self.observation is not None

    @property
    def observed_at(self) -> datetime | None:
        return self.observation.observed_at if self.observation is not None else None

    @property
    def received_at(self) -> datetime | None:
        return self.observation.received_at if self.observation is not None else None

    @property
    def provenance(self) -> ObservationProvenance | None:
        return self.observation.provenance if self.observation is not None else None


@dataclass(slots=True)
class _Recovery:
    pending: bool = False
    count: int = 0
    last_counted_receipt: datetime | None = None

    def fail(self) -> None:
        self.pending = True
        self.count = 0

    def accepts(self, observation: Observation, threshold: int) -> bool:
        if not self.pending:
            return True
        if self.last_counted_receipt != observation.received_at:
            self.last_counted_receipt = observation.received_at
            self.count += 1
        if self.count >= threshold:
            self.pending = False
            return True
        return False


@dataclass(frozen=True, slots=True)
class _Candidate:
    mapping: SourceMapping
    observation: Observation
    expires_at: datetime


def _deadline(start: datetime, duration: timedelta) -> datetime:
    start = start.astimezone(UTC)
    latest = datetime.max.replace(tzinfo=UTC)
    return start + min(duration, latest - start)


def _eligibility(
    observation: Observation | None,
    expiry: datetime | None,
    at: datetime,
    profile: EligibilityProfile,
) -> EligibilityReason:
    if observation is None:
        return EligibilityReason.AWAITING_REPORT
    if observation.status is ObservationStatus.UNKNOWN:
        return EligibilityReason.UNKNOWN
    if observation.quality is QualityClassification.STALE:
        return EligibilityReason.STALE
    if observation.status is not ObservationStatus.AVAILABLE:
        if observation.quality is QualityClassification.INVALID:
            return EligibilityReason.QUALITY
        return EligibilityReason.UNAVAILABLE
    assert expiry is not None
    if at > expiry:
        return EligibilityReason.STALE
    if observation.quality not in (
        QualityClassification.VALID,
        QualityClassification.VERIFIED,
    ) and not (observation.quality is QualityClassification.DEGRADED and profile.allow_degraded):
        return EligibilityReason.QUALITY
    if observation.evidence_confidence < profile.minimum_confidence:
        return EligibilityReason.CONFIDENCE
    return EligibilityReason.ELIGIBLE


def _conflicts(
    candidates: list[_Candidate],
    tolerance: float,
) -> tuple[SourceConflict, ...]:
    conflicts = []
    for first, second in combinations(candidates, 2):
        left, right = first.observation.normalized_value, second.observation.normalized_value
        if isinstance(left, float) and isinstance(right, float):
            differs = abs(left - right) > tolerance
        else:
            differs = left != right
        if differs:
            upstream = first.mapping.upstream_dependency_id
            conflicts.append(
                SourceConflict(
                    first.mapping.physical_source_id,
                    second.mapping.physical_source_id,
                    upstream if upstream == second.mapping.upstream_dependency_id else None,
                )
            )
    return tuple(conflicts)


def _fallback_restriction(
    mapping: SourceMapping,
    preferred: SourceMapping | None,
    profile: EligibilityProfile,
) -> EligibilityReason | None:
    if mapping is preferred:
        return None
    if not mapping.failover_eligible:
        return EligibilityReason.FAILOVER_DISABLED
    if not profile.require_independent_fallback:
        return None
    assert preferred is not None  # A ranked candidate always has a preferred source.
    if "calculated" in (mapping.integration_domain, preferred.integration_domain):
        return EligibilityReason.UPSTREAM_UNVERIFIED
    if mapping.upstream_dependency_id is None or preferred.upstream_dependency_id is None:
        return EligibilityReason.UPSTREAM_UNVERIFIED
    if mapping.upstream_dependency_id == preferred.upstream_dependency_id:
        return EligibilityReason.SHARED_UPSTREAM
    return None


class SourceManager:
    """Evaluate source reports against a caller-supplied clock without I/O."""

    def __init__(
        self,
        configuration: EDEConfiguration,
        profiles: Iterable[EligibilityProfile] = (),
    ) -> None:
        self._inputs = {item.identifier: item for item in configuration.logical_inputs}
        self._mappings = {
            item.identifier: item for item in configuration.source_mappings if item.enabled
        }
        by_input: dict[str, list[SourceMapping]] = defaultdict(list)
        for mapping in sorted(
            self._mappings.values(), key=lambda item: (item.priority, item.identifier)
        ):
            by_input[mapping.logical_input_id].append(mapping)
        self._scopes = measurement_scopes(configuration)
        self._revision = configuration.revision
        self._calculations = {item.identifier: item for item in configuration.calculated_inputs}
        self._order = calculation_order(
            configuration.logical_inputs,
            configuration.source_mappings,
            configuration.calculated_inputs,
        )
        self._internal = {
            key: source
            for key, source in self._mappings.items()
            if source.integration_domain == "calculated"
        }
        self._calculation_paused: set[str] = set()
        self._calculation_resume_after: dict[str, datetime] = {}
        self._calculation_reasons: dict[str, str] = {}
        profile_by_name = {"default": EligibilityProfile("default")}
        for profile in profiles:
            if profile.name in profile_by_name or profile.name == "publication":
                raise ContractError("duplicate or reserved eligibility profile name")
            profile_by_name[profile.name] = profile
        self._profiles: dict[tuple[str, str], EligibilityProfile] = {}
        self._ranked: dict[tuple[str, str], tuple[SourceMapping, ...]] = {}
        for key, contract in self._inputs.items():
            for profile in (*profile_by_name.values(), contract.publication.profile):
                self._profiles[key, profile.name] = profile
                self._ranked[key, profile.name] = tuple(
                    mapping
                    for mapping in by_input[key]
                    if profile.required_tag is None or profile.required_tag in mapping.consumer_tags
                )
        self._reports: dict[str, Observation] = {}
        self._issues: dict[str, ReportIssue | None] = {}
        self._provider_times: dict[str, datetime] = {}
        self._receipts: dict[str, datetime] = {}
        self._recovery: dict[tuple[str, str], _Recovery] = defaultdict(_Recovery)
        self._resolved: dict[tuple[str, str], ResolvedInput] = {}
        self._clock: datetime | None = None

    def ingest(self, mapping_id: str, report: SourceReport) -> bool:
        """Accept fresh evidence. Return false for a replay, late delivery or cache read."""
        mapping = self._mappings[mapping_id]
        if mapping_id in self._internal:
            return False  # A HA event cannot impersonate a calculated result.
        receipt = report.received_at.astimezone(UTC)
        if self._clock is not None and receipt < self._clock:
            return False
        self.advance(receipt)
        if report.cached:
            if mapping_id not in self._reports:
                self._issues[mapping_id] = ReportIssue.CACHED
                self._evaluate(receipt)
            return False
        if mapping_id in self._receipts and receipt <= self._receipts[mapping_id]:
            return False
        self._receipts[mapping_id] = receipt
        observation, issue = normalize_report(
            report, mapping, self._inputs[mapping.logical_input_id]
        )
        if observation.status is ObservationStatus.AVAILABLE and report.observed_at is not None:
            provider_time = report.observed_at.astimezone(UTC)
            if (
                mapping_id in self._provider_times
                and provider_time <= self._provider_times[mapping_id]
            ):
                return False
            self._provider_times[mapping_id] = provider_time
        self._reports[mapping_id] = observation
        self._issues[mapping_id] = issue
        self._evaluate(receipt)
        return True

    def advance(self, at: datetime) -> None:
        """Re-evaluate all profiles at a monotonic, timezone-aware wall-clock instant."""
        require_aware(at, "at")
        at = at.astimezone(UTC)
        if self._clock is not None:
            if at < self._clock:
                raise ContractError("source manager clock cannot go backwards")
            if at == self._clock:
                return
        self._clock = at
        self._evaluate(at)

    def resolve(self, logical_id: str, at: datetime, profile: str = "default") -> ResolvedInput:
        """Get the immutable selection for one consumer at this instant."""
        self.advance(at)
        return self._resolved[logical_id, profile]

    def report_evidence(self, mapping_id: str) -> tuple[Observation | None, ReportIssue | None]:
        """Expose the last report and its validation issue for internal diagnostics."""
        return self._reports.get(mapping_id), self._issues.get(mapping_id)

    def invalidate(self, mapping_id: str, at: datetime) -> None:
        """Make the source ineligible on independently supplied negative evidence."""
        self.advance(at)
        mapping = self._mappings[mapping_id]
        if mapping_id in self._internal:
            self._calculation_paused.add(mapping_id)
        report = SourceReport(None, mapping.source_unit, at, status=ObservationStatus.UNAVAILABLE)
        observation, _ = normalize_report(report, mapping, self._inputs[mapping.logical_input_id])
        self._reports[mapping_id] = observation
        self._issues[mapping_id] = None
        self._evaluate(at.astimezone(UTC))

    def snapshots(self, at: datetime) -> tuple[ResolvedInput, ...]:
        """Capture all profiles at one clock instant."""
        self.advance(at)
        return tuple(self._resolved.values())

    def next_expiry(self) -> datetime | None:
        """First instant a still-fresh report may change selection, recovery or conflict."""
        if self._clock is None:
            return None
        deadlines = (
            self._expires(mapping, observation, self._profiles[key])
            for key, mappings in self._ranked.items()
            for mapping in mappings
            if (observation := self._reports.get(mapping.identifier)) is not None
            and observation.status is ObservationStatus.AVAILABLE
        )
        latest = datetime.max.replace(tzinfo=UTC)
        deadline = min((item for item in deadlines if self._clock <= item < latest), default=None)
        return deadline + timedelta.resolution if deadline is not None else None

    def _expires(
        self, mapping: SourceMapping, observation: Observation, profile: EligibilityProfile
    ) -> datetime:
        maximum_age = min(mapping.freshness, self._inputs[mapping.logical_input_id].freshness)
        if profile.maximum_age is not None:
            maximum_age = min(maximum_age, profile.maximum_age)
        deadline = _deadline(observation.effective_timestamp, maximum_age)
        if observation.valid_until is not None:
            deadline = min(deadline, observation.valid_until.astimezone(UTC))
        return deadline

    def set_calculation_paused(self, mapping_id: str, paused: bool, at: datetime) -> None:
        if mapping_id not in self._internal:
            return
        if paused:
            self._calculation_paused.add(mapping_id)
        else:
            self._calculation_paused.discard(mapping_id)
            self._calculation_resume_after[mapping_id] = at
        self.advance(at)
        self._evaluate(at)

    def calculation_reason(self, mapping_id: str) -> str | None:
        return self._calculation_reasons.get(mapping_id)

    def _calculate(self, mapping: SourceMapping, recipe: Calculation, at: datetime) -> None:
        observations: list[Observation] = []
        evidence: list[ComponentEvidence] = []
        values: dict[str, float] = {}
        deadlines: list[datetime] = []
        reason = "eligible"
        if mapping.identifier in self._calculation_paused:
            reason = "paused"
        else:
            for name, logical_id in recipe.inputs:
                result = self._resolved[logical_id, "default"]
                observation = result.observation
                if (
                    observation is None
                    or result.conflicts
                    or result.quality
                    not in (QualityClassification.VALID, QualityClassification.VERIFIED)
                    or result.valid_until is None
                    or at >= result.valid_until
                    or (
                        mapping.identifier in self._calculation_resume_after
                        and observation.received_at
                        <= self._calculation_resume_after[mapping.identifier]
                    )
                    or isinstance(result.value, bool)
                    or not isinstance(result.value, int | float)
                ):
                    reason = f"component_unavailable:{name}"
                    break
                component_value = float(result.value)
                values[name] = component_value
                observations.append(observation)
                deadlines.append(result.valid_until)
                evidence.append(
                    ComponentEvidence(
                        name,
                        logical_id,
                        observation.physical_source_id,
                        observation.source_entity_id,
                        observation.raw_value,
                        component_value,
                        observation.observed_at.isoformat() if observation.observed_at else None,
                        observation.effective_timestamp.isoformat(),
                        observation.received_at.isoformat(),
                        result.valid_until.isoformat(),
                        observation.provenance.value,
                    )
                )
        value = None
        if reason == "eligible":
            times = [item.effective_timestamp for item in observations]
            if max(times) - min(times) > recipe.max_skew:
                reason = "timestamp_misalignment"
            else:
                value = recipe.compute(values)
                if value is None:
                    reason = "invalid_calculation"
        self._calculation_reasons[mapping.identifier] = reason
        prior = self._reports.get(mapping.identifier)
        if value is None:
            if prior is None or prior.status is ObservationStatus.AVAILABLE:
                self._reports[mapping.identifier], self._issues[mapping.identifier] = (
                    normalize_report(
                        SourceReport(
                            None,
                            mapping.source_unit,
                            at,
                            status=ObservationStatus.UNAVAILABLE,
                            provenance=ObservationProvenance.CALCULATED,
                        ),
                        mapping,
                        self._inputs[mapping.logical_input_id],
                    )
                )
            return
        # Do not mint new observations or recovery credits on timer ticks. Evidence
        # timestamps/expiry are inherited, not reset to the calculation clock.
        if (
            prior is not None
            and prior.calculation is not None
            and prior.calculation.components == tuple(evidence)
        ):
            return
        received = max(item.received_at for item in observations)
        oldest = min(item.effective_timestamp for item in observations)
        report = SourceReport(
            value,
            mapping.source_unit,
            received,
            oldest,
            min(deadlines),
            provenance=ObservationProvenance.CALCULATED,
            confidence=min(item.evidence_confidence for item in observations),
        )
        observation, issue = normalize_report(
            report, mapping, self._inputs[mapping.logical_input_id]
        )
        self._reports[mapping.identifier] = replace(
            observation,
            calculation=CalculationEvidence(
                recipe.identifier,
                recipe.kind,
                self._revision,
                at,
                recipe.parameters,
                tuple(evidence),
            ),
        )
        self._issues[mapping.identifier] = issue

    def _evaluate(self, at: datetime) -> None:
        if not self._internal:
            for key, profile in self._profiles.items():
                self._resolved[key] = self._resolve_at(key, profile, at)
            return
        for logical_id in self._order:
            for mapping in self._internal.values():
                if mapping.logical_input_id == logical_id:
                    self._calculate(mapping, self._calculations[mapping.entity_id], at)
            for key, profile in self._profiles.items():
                if key[0] == logical_id:
                    self._resolved[key] = self._resolve_at(key, profile, at)

    def _resolve_at(
        self,
        key: tuple[str, str],
        profile: EligibilityProfile,
        at: datetime,
    ) -> ResolvedInput:
        contract: LogicalInputContract = self._inputs[key[0]]
        ranked = self._ranked[key]
        preferred = ranked[0] if ranked else None
        previous = self._resolved.get(key)
        candidates = []
        sources = []
        preferred_recovered = False
        for mapping in ranked:
            observation = self._reports.get(mapping.identifier)
            expiry = (
                self._expires(mapping, observation, profile) if observation is not None else None
            )
            state = self._recovery[mapping.identifier, profile.name]
            reason = _eligibility(observation, expiry, at, profile)
            if reason is EligibilityReason.ELIGIBLE:
                assert observation is not None and expiry is not None
                restriction = _fallback_restriction(mapping, preferred, profile)
                if restriction is not None:
                    reason = restriction
                else:
                    was_pending = state.pending
                    if not state.accepts(observation, mapping.recovery_observations):
                        reason = EligibilityReason.RECOVERING
                    else:
                        preferred_recovered |= mapping is preferred and was_pending
                        candidates.append(_Candidate(mapping, observation, expiry))
            elif observation is not None:
                state.fail()
            sources.append(
                SourceEligibility(
                    mapping.identifier,
                    mapping.physical_source_id,
                    mapping.priority,
                    reason,
                    mapping.upstream_dependency_id,
                    self._issues.get(mapping.identifier),
                    state.count,
                )
            )

        selected = candidates[0] if candidates else None
        if selected is not None:
            for higher in ranked:
                if higher is selected.mapping:
                    break
                if higher.identifier not in self._reports:
                    self._recovery[higher.identifier, profile.name].fail()
        conflicts = _conflicts(candidates, contract.conflict_tolerance)
        if conflicts and contract.conflict_policy is ConflictPolicy.WITHHOLD:
            selected, reason_code = None, SelectionReason.CONFLICT_WITHHELD
        elif selected is None:
            reason_code = SelectionReason.NO_ELIGIBLE_SOURCE
        elif selected.mapping is not preferred:
            reason_code = SelectionReason.FALLBACK
        elif preferred_recovered or (
            previous is not None
            and (previous.fallback_active or previous.reason is SelectionReason.PREFERRED_RESTORED)
        ):
            reason_code = SelectionReason.PREFERRED_RESTORED
        else:
            reason_code = SelectionReason.PREFERRED
        observation = selected.observation if selected is not None else None
        quality = observation.quality if observation is not None else QualityClassification.MISSING
        return ResolvedInput(
            logical_input_id=contract.identifier,
            data_type=contract.data_type,
            unit=contract.unit,
            measurement_semantics=contract.measurement_semantics,
            measurement_scope=self._scopes.get(contract.identifier),
            eligibility_profile=profile,
            missing_data_policy=contract.missing_data_policy,
            value=observation.normalized_value if observation is not None else None,
            quality=QualityClassification.CONFLICT if conflicts else quality,
            selected_source_id=selected.mapping.physical_source_id
            if selected is not None
            else None,
            preferred_source_id=preferred.physical_source_id if preferred is not None else None,
            source_priority=selected.mapping.priority if selected is not None else None,
            fallback_active=reason_code is SelectionReason.FALLBACK,
            reason=reason_code,
            observation=observation,
            valid_until=selected.expires_at if selected is not None else None,
            conflicts=conflicts,
            sources=tuple(sources),
        )
