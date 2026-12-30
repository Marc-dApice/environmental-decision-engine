"""Phase 2 portable mapped exchange candidate; not connected to any live listener."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from json import JSONDecodeError, loads
from math import floor, isfinite
from re import fullmatch
from typing import cast
from uuid import UUID, uuid4

from .configuration import EDEConfiguration, load_configuration, measurement_scopes
from .connections import (
    MAX_BYTES,
    MAX_READINGS,
    MAX_SECONDS,
    IncomingInputs,
    InputSpec,
    SharedReading,
    _canonical,
    _integer,
    _object,
    _peer,
    _string,
    _unique_object,
)
from .contracts import DataType, MeasurementKind, NumericBounds
from .errors import ContractError
from .identifiers import validate_dotted_identifier
from .normalization import SourceReport
from .observation import (
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
    require_aware,
)
from .registered_inputs import register_legacy_inputs
from .source_manager import ResolvedInput

_LINK_AGE = timedelta(seconds=90)
_GOOD = {QualityClassification.VALID, QualityClassification.VERIFIED}
_BLOCKED_DOMAINS = {"ede", "ede_peer", "calculated", "template", "group"}


def _alias(logical_id: str) -> str:
    # Separate namespace from native raw input IDs on the wire. Phase 2 envelope
    # identifies this as mapped data; do not pass this alias to a v1 peer.
    return "ede_input.mapped_" + sha256(logical_id.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class MappedSpec:
    logical_id: str
    value_spec: InputSpec
    semantics: str
    scope: str | None
    measurement_kind: MeasurementKind
    bounds: NumericBounds | None

    def to_wire(self) -> dict[str, object]:
        return {
            "logical_id": self.logical_id,
            "value_spec": self.value_spec.to_wire(),
            "semantics": self.semantics,
            "scope": self.scope,
            "measurement_kind": self.measurement_kind.value,
            "bounds": None
            if self.bounds is None
            else {"minimum": self.bounds.minimum, "maximum": self.bounds.maximum},
        }

    @property
    def revision(self) -> str:
        return sha256(_canonical(self.to_wire())).hexdigest()

    @classmethod
    def from_wire(cls, raw: object) -> MappedSpec:
        row = _object(
            raw, {"logical_id", "value_spec", "semantics", "scope", "measurement_kind", "bounds"}
        )
        logical_id = validate_dotted_identifier(_string(row["logical_id"]))
        spec = InputSpec.from_wire(row["value_spec"])
        if spec.input_id != _alias(logical_id) or spec.binding_revision is None:
            raise ContractError("mapped identity or binding revision does not match")
        bounds = None
        if row["bounds"] is not None:
            if spec.data_type is not DataType.NUMBER:
                raise ContractError("numeric bounds require a numeric mapped value")
            fields = _object(row["bounds"], {"minimum", "maximum"})
            values: list[float | None] = []
            for value in (fields["minimum"], fields["maximum"]):
                if value is None:
                    values.append(None)
                elif (
                    type(value) in {int, float}
                    and abs(cast(float, value)) <= 1e100
                    and isfinite(cast(float, value))
                ):
                    values.append(float(cast(float, value)))
                else:
                    raise ContractError("invalid mapped numeric bound")
            bounds = NumericBounds(*values)
        try:
            kind = MeasurementKind(_string(row["measurement_kind"]))
        except ValueError as exc:
            raise ContractError("unknown measurement kind") from exc
        scope = None if row["scope"] is None else _string(row["scope"], 256)
        return cls(logical_id, spec, _string(row["semantics"], 512), scope, kind, bounds)


@dataclass(frozen=True, slots=True)
class MappedOffer:
    spec: MappedSpec
    reading: SharedReading
    valid_until: datetime | None

    def to_wire(self) -> dict[str, object]:
        return {
            "kind": "mapped",
            "spec": self.spec.to_wire(),
            "revision": self.spec.revision,
            "reading": self.reading.to_wire(),
            "valid_until": self.valid_until.astimezone(UTC).isoformat()
            if self.valid_until
            else None,
        }

    @classmethod
    def from_wire(cls, raw: object, *, now: datetime) -> MappedOffer:
        row = _object(raw, {"kind", "spec", "revision", "reading", "valid_until"})
        if row["kind"] != "mapped":
            raise ContractError("mapped offer required")
        spec = MappedSpec.from_wire(row["spec"])
        reading = SharedReading.from_wire(row["reading"], now=now)
        if row["revision"] != spec.revision or reading.spec != spec.value_spec:
            raise ContractError("mapped specification revision mismatch")
        deadline = None
        if row["valid_until"] is not None:
            try:
                text = _string(row["valid_until"], 64)
                if not fullmatch(
                    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|\+00:00)", text
                ):
                    raise ContractError("mapped expiry must be RFC3339 UTC")
                deadline = datetime.fromisoformat(text)
                require_aware(deadline, "valid_until")
            except ValueError as exc:
                raise ContractError("invalid mapped expiry") from exc
            deadline = deadline.astimezone(UTC)
        if reading.status is ObservationStatus.AVAILABLE:
            observed = reading.observed_at
            if (
                observed is None
                or deadline is None
                or observed > now
                or not observed
                <= deadline
                <= observed + timedelta(seconds=spec.value_spec.maximum_age_seconds)
                or reading.quality not in _GOOD
                or reading.provenance
                in {ObservationProvenance.SYNTHETIC, ObservationProvenance.CALCULATED}
            ):
                raise ContractError("invalid available mapped evidence")
            if spec.bounds is not None and not spec.bounds.contains(cast(float, reading.value)):
                raise ContractError("mapped value outside declared bounds")
        elif deadline is not None:
            raise ContractError("unavailable mapped evidence must not have a validity deadline")
        return cls(spec, reading, deadline)


@dataclass(frozen=True, slots=True)
class LocalMappedOffer:
    origin: UUID
    offer: MappedOffer


def project_mapped(
    config: EDEConfiguration,
    result: ResolvedInput,
    *,
    identity: UUID,
    now: datetime,
    ha_reported_at: datetime | None = None,
) -> LocalMappedOffer | None:
    """Project a locally resolved mapping, never read a republished HA sensor.

    Conservative first slice: exclude calculated/remote/declared-dependent sources;
    the HA adapter must additionally verify actual registry provenance before enabling export.
    """
    require_aware(now, "now")
    logical = next(
        (item for item in config.logical_inputs if item.identifier == result.logical_input_id), None
    )
    sources = tuple(
        m
        for m in config.source_mappings
        if m.enabled and m.logical_input_id == result.logical_input_id
    )
    if logical is None or not sources or result.eligibility_profile != logical.publication.profile:
        return None
    if any(
        m.integration_domain in _BLOCKED_DOMAINS
        or m.entity_id.startswith("ede_peer.")
        or m.entity_id.split(".", 1)[1].startswith("ede_")
        or m.depends_on_entities
        for m in sources
    ):
        return None
    if any(item.identifier == logical.identifier for item in config.calculated_inputs):
        return None
    # Frequency is a property of the possible sources, not network polling.
    intervals = {m.expected_update_interval for m in sources}
    if len(intervals) != 1:
        return None
    interval = next(iter(intervals))
    expected = None if interval is None else floor(interval.total_seconds())
    age = min(logical.freshness, max(m.freshness for m in sources))
    if logical.publication.profile.maximum_age is not None:
        age = min(age, logical.publication.profile.maximum_age)
    seconds = min(MAX_SECONDS, floor(age.total_seconds()))
    if seconds < 1 or (expected is not None and not 1 <= expected <= MAX_SECONDS):
        return None
    # Hash the exact source selection/mapping specification, not dynamic readings
    # or the unrelated global configuration revision. No raw binding is sent.
    serialized = config.to_runtime_dict()
    raw_logicals = cast(list[dict[str, object]], serialized["logical_inputs"])
    raw_mappings = cast(list[dict[str, object]], serialized["source_mappings"])
    logical_row = next(row for row in raw_logicals if row["identifier"] == logical.identifier)
    mapping_rows = sorted(
        (row for row in raw_mappings if row["logical_input_id"] == logical.identifier),
        key=lambda row: str(row["identifier"]),
    )
    binding = sha256(_canonical([str(identity), logical_row, mapping_rows])).hexdigest()
    try:
        spec = MappedSpec.from_wire(
            {
                "logical_id": logical.identifier,
                "value_spec": {
                    "input_id": _alias(logical.identifier),
                    "display_name": logical.display_name,
                    "data_type": logical.data_type.value,
                    "unit": logical.unit,
                    "allowed_values": sorted(logical.allowed_values),
                    "update_behavior": logical.expected_update_behavior.value,
                    "expected_interval_seconds": expected,
                    "maximum_age_seconds": seconds,
                    "binding_revision": binding,
                },
                "semantics": logical.measurement_semantics,
                "scope": measurement_scopes(config).get(logical.identifier),
                "measurement_kind": logical.measurement_kind.value,
                "bounds": None
                if logical.numeric_bounds is None
                else {
                    "minimum": logical.numeric_bounds.minimum,
                    "maximum": logical.numeric_bounds.maximum,
                },
            }
        )
    except ContractError:
        return None
    obs, deadline = result.observation, result.valid_until
    # Only the trusted HA adapter may supply the selected source's exact native report
    # timestamp from the same snapshot. Absent this evidence, never substitute receipt.
    observed = obs.observed_at if obs is not None else None
    timestamp_kind = "provider_observation"
    if observed is None and obs is not None and ha_reported_at is not None:
        require_aware(ha_reported_at, "ha_reported_at")
        if ha_reported_at <= obs.received_at:
            observed, timestamp_kind = ha_reported_at, "ha_state_report"
    if (
        obs is not None
        and observed is not None
        and deadline is not None
        and result.quality in _GOOD
        and obs.quality in _GOOD
        and obs.provenance
        not in {ObservationProvenance.SYNTHETIC, ObservationProvenance.CALCULATED}
        and any(
            m.physical_source_id == result.selected_source_id
            and m.integration_domain == obs.source_integration
            for m in sources
        )
        and result.data_type == logical.data_type
        and result.unit == logical.unit
        and spec.value_spec.accepts(result.value)
        and (spec.bounds is None or spec.bounds.contains(cast(float, result.value)))
    ):
        deadline = min(deadline, observed + timedelta(seconds=seconds))
        if observed <= now <= deadline:
            return LocalMappedOffer(
                identity,
                MappedOffer(
                    spec,
                    SharedReading(
                        spec.value_spec,
                        observed,
                        ObservationStatus.AVAILABLE,
                        result.value,
                        result.quality,
                        obs.provenance,
                        timestamp_kind,
                        obs.evidence_confidence,
                    ),
                    deadline,
                ),
            )
    return LocalMappedOffer(
        identity,
        MappedOffer(
            spec,
            SharedReading(
                spec.value_spec,
                None,
                ObservationStatus.UNAVAILABLE,
                None,
                QualityClassification.MISSING,
                ObservationProvenance.REPORTED,
                "unknown",
                0.0,
            ),
            None,
        ),
    )


@dataclass(frozen=True, slots=True)
class MappedSnapshot:
    sender: UUID
    receiver: UUID
    sequence: int
    offers: tuple[MappedOffer, ...]

    def encode(self) -> bytes:
        return _canonical(
            {
                "version": 2,
                "sender": str(self.sender),
                "receiver": str(self.receiver),
                "sequence": self.sequence,
                "mapped": [row.to_wire() for row in self.offers],
            }
        )

    @classmethod
    def decode(
        cls, payload: bytes, *, sender: UUID, receiver: UUID, now: datetime
    ) -> MappedSnapshot:
        require_aware(now, "now")
        if len(payload) > MAX_BYTES:
            raise ContractError("mapped snapshot exceeds resource limit")
        try:
            raw = loads(payload.decode(), object_pairs_hook=_unique_object)
        except (UnicodeError, JSONDecodeError, RecursionError, ValueError) as exc:
            raise ContractError("malformed mapped snapshot") from exc
        row = _object(raw, {"version", "sender", "receiver", "sequence", "mapped"})
        if type(row["version"]) is not int or row["version"] != 2:
            raise ContractError("mapped exchange requires version 2")
        actual_sender, actual_receiver = _peer(row["sender"]), _peer(row["receiver"])
        if actual_sender != sender or actual_receiver != receiver or sender == receiver:
            raise ContractError("mapped snapshot identity mismatch")
        items = row["mapped"]
        if not isinstance(items, list) or len(items) > MAX_READINGS:
            raise ContractError("mapped snapshot exceeds item limit")
        offers = tuple(MappedOffer.from_wire(item, now=now) for item in items)
        if len({offer.spec.logical_id for offer in offers}) != len(offers):
            raise ContractError("duplicate mapped identity")
        return cls(sender, receiver, _integer(row["sequence"], 2**63 - 1), offers)


def build_mapped_snapshot(
    sender: UUID,
    receiver: UUID,
    sequence: int,
    shares: frozenset[str],
    candidates: tuple[LocalMappedOffer, ...],
    *,
    now: datetime,
) -> bytes:
    """Only exact per-peer selections, locally originated, never v1 wire."""
    payload = MappedSnapshot(
        sender,
        receiver,
        sequence,
        tuple(
            item.offer
            for item in candidates
            if item.origin == sender and item.offer.spec.logical_id in shares
        ),
    ).encode()
    MappedSnapshot.decode(payload, sender=sender, receiver=receiver, now=now)
    return payload


@dataclass(frozen=True, slots=True)
class ImportPlan:
    peer: UUID
    spec: MappedSpec
    destination: str
    maximum_age: int
    approval_id: UUID

    @property
    def local_id(self) -> str:
        return IncomingInputs.local_identifier(self.peer, "mapped:" + self.spec.logical_id)

    @property
    def logical_id(self) -> str:
        return "custom.remote_mapped_" + self.local_id.removeprefix("ede_input.peer_")

    def stage(self, config: EDEConfiguration) -> EDEConfiguration:
        """Create an append-only validated draft; never activate a receiver config."""
        if self.destination not in {"input", "mapped"}:
            raise ContractError("choose input or mapped destination")
        document = register_legacy_inputs(config.to_dict())
        registered = cast(list[dict[str, object]], document["registered_inputs"])
        logical = cast(list[dict[str, object]], document["logical_inputs"])
        mappings = cast(list[dict[str, object]], document["source_mappings"])
        spec = self.spec.value_spec
        virtual = "ede_peer." + self.local_id.split(".", 1)[1]
        if any(row["identifier"] == self.local_id for row in registered):
            raise ContractError("existing imported binding requires explicit reviewed edit")
        registered.append(
            {
                "identifier": self.local_id,
                "entity_id": virtual,
                "integration_domain": "ede_peer",
                "display_name": spec.display_name,
                "data_type": spec.data_type.value,
                **({"source_unit": spec.unit} if spec.unit is not None else {}),
                **({"allowed_values": list(spec.allowed_values)} if spec.allowed_values else {}),
            }
        )
        if self.destination == "mapped":
            if any(row["identifier"] == self.logical_id for row in logical):
                raise ContractError("existing mapped destination requires explicit reviewed edit")
            # Keep different peers' physical measurement scopes distinct, even if names agree.
            scope = f"peer {self.peer}: {self.spec.scope or self.spec.logical_id}"
            bounds = (
                None
                if self.spec.bounds is None
                else {
                    key: value
                    for key, value in (
                        ("minimum", self.spec.bounds.minimum),
                        ("maximum", self.spec.bounds.maximum),
                    )
                    if value is not None
                }
            )
            age = min(self.maximum_age, spec.maximum_age_seconds)
            logical.append(
                {
                    "identifier": self.logical_id,
                    "domain": "custom",
                    "display_name": spec.display_name,
                    "data_type": spec.data_type.value,
                    "unit": spec.unit,
                    "allowed_values": list(spec.allowed_values),
                    "numeric_bounds": bounds,
                    "measurement_semantics": self.spec.semantics,
                    "measurement_kind": self.spec.measurement_kind.value,
                    "measurement_scope": scope,
                    "freshness_seconds": age,
                    "expected_update_behavior": spec.update_behavior.value,
                    "missing_data_policy": "no_recommendation",
                }
            )
            suffix = self.local_id.removeprefix("ede_input.peer_")
            mappings.append(
                {
                    "identifier": f"mapping.remote.mapped_{suffix}",
                    "logical_input_id": self.logical_id,
                    "physical_source_id": f"remote.source_{suffix}",
                    "registered_input_id": self.local_id,
                    "data_type": spec.data_type.value,
                    "source_unit": spec.unit,
                    "measurement_boundary": scope,
                    "freshness_seconds": age,
                    "expected_update_interval_seconds": spec.expected_interval_seconds,
                    "recovery_observations": 1,
                    "semantically_verified": True,
                    "failover_eligible": False,
                }
            )
        document["revision"] = "mapped-preview-" + sha256(_canonical(document)).hexdigest()
        return load_configuration(document, previous=config)


class MappedInbox:
    """Isolated in-memory reference receiver; live adapter needs durable atomic state."""

    def __init__(self, identity: UUID) -> None:
        self.identity = identity
        self.enabled: set[UUID] = set()
        self._sequence: dict[UUID, int] = {}
        self._received: dict[UUID, datetime] = {}
        self._offers: dict[tuple[UUID, str], MappedOffer] = {}
        self._approved: dict[tuple[UUID, str], ImportPlan] = {}
        self._pending: dict[tuple[UUID, str], ImportPlan] = {}
        self._highwater: dict[tuple[UUID, str, str], tuple[datetime, object, datetime]] = {}

    def enable(self, peer: UUID) -> None:
        if (
            peer == self.identity
            or peer.version != 4
            or (peer not in self.enabled and len(self.enabled) >= 32)
        ):
            raise ContractError("invalid mapped peer")
        self.enabled.add(peer)

    def receive(self, payload: bytes, *, sender: UUID, now: datetime) -> None:
        # Transport failures must invalidate link immediately, not retain last-good.
        self._received.pop(sender, None)
        if sender not in self.enabled:
            raise ContractError("mapped peer is not enabled")
        snapshot = MappedSnapshot.decode(payload, sender=sender, receiver=self.identity, now=now)
        if snapshot.sequence <= self._sequence.get(sender, 0):
            raise ContractError("mapped snapshot sequence replay")
        rows = {(sender, item.spec.logical_id): item for item in snapshot.offers}
        marks = {
            key: value
            for key, value in self._highwater.items()
            if key[0] != sender
            or ((key[0], key[1]) in rows and rows[(key[0], key[1])].spec.revision == key[2])
        }
        for key, item in rows.items():
            observed = item.reading.observed_at
            if (
                observed is not None
                and item.valid_until is not None
                and item.reading.status is ObservationStatus.AVAILABLE
            ):
                mark_key = (*key, item.spec.revision)
                prior = marks.get(mark_key)
                if prior is not None and (
                    observed < prior[0]
                    or (
                        observed == prior[0]
                        and (item.reading.value != prior[1] or item.valid_until > prior[2])
                    )
                ):
                    raise ContractError("mapped evidence moved backwards or conflicts")
                marks[mark_key] = (observed, item.reading.value, item.valid_until)
        for key, old in tuple(self._offers.items()):
            if key[0] == sender:
                if key not in rows or old.spec.revision != rows[key].spec.revision:
                    self._approved.pop(key, None)
                    self._pending.pop(key, None)
                del self._offers[key]
        self._offers.update(rows)
        self._highwater = marks
        self._sequence[sender] = snapshot.sequence
        self._received[sender] = now

    def accept(
        self,
        peer: UUID,
        logical_id: str,
        revision: str,
        *,
        destination: str,
        maximum_age: int,
        now: datetime,
    ) -> ImportPlan:
        key = (peer, logical_id)
        row = self._offers.get(key)
        if row is None or row.spec.revision != revision or not self._link_ok(peer, now):
            raise ContractError("mapped offer missing, changed or disconnected")
        if destination not in {"input", "mapped"}:
            raise ContractError("choose input or mapped destination")
        plan = ImportPlan(peer, row.spec, destination, _integer(maximum_age), uuid4())
        prior = self._approved.get(key) or self._pending.get(key)
        if prior is not None and prior.destination != plan.destination:
            raise ContractError(
                "changing destination requires explicit rejection and config review"
            )
        self._approved.pop(key, None)
        self._pending[key] = plan
        return plan

    def activate(
        self,
        plan: ImportPlan,
        *,
        previous: EDEConfiguration,
        activated: EDEConfiguration,
        now: datetime,
    ) -> None:
        """Reference atomic acceptance checkpoint; caller supplies actually activated config.

        Native adapter must perform this validation and its config commit in one durable
        owner-approved transaction. This portable prototype never mutates HA config.
        """
        key = (plan.peer, plan.spec.logical_id)
        row = self._offers.get(key)
        if (
            self._pending.get(key) != plan
            or row is None
            or row.spec.revision != plan.spec.revision
            or not self._link_ok(plan.peer, now)
        ):
            raise ContractError("mapped activation is not bound to a current reviewed offer")
        if activated.to_dict() != plan.stage(previous).to_dict():
            raise ContractError("mapped activation differs from exact reviewed config draft")
        self._approved[key] = plan
        self._pending.pop(key)

    def _link_ok(self, peer: UUID, now: datetime) -> bool:
        require_aware(now, "now")
        received = self._received.get(peer)
        return (
            peer in self.enabled
            and received is not None
            and timedelta(0) <= now - received <= _LINK_AGE
        )

    def disconnect(self, peer: UUID) -> None:
        self._received.pop(peer, None)

    def reject(self, peer: UUID, logical_id: str) -> None:
        self._approved.pop((peer, logical_id), None)
        self._pending.pop((peer, logical_id), None)

    def revoke(self, peer: UUID) -> None:
        self.disconnect(peer)
        self.enabled.discard(peer)
        self._highwater = {key: value for key, value in self._highwater.items() if key[0] != peer}
        for key in tuple(self._offers):
            if key[0] == peer:
                self._offers.pop(key)
                self._approved.pop(key, None)
                self._pending.pop(key, None)

    def report(self, peer: UUID, logical_id: str, *, now: datetime) -> SourceReport | None:
        key = (peer, logical_id)
        row, plan = self._offers.get(key), self._approved.get(key)
        if (
            row is None
            or plan is None
            or not self._link_ok(peer, now)
            or plan.spec.revision != row.spec.revision
        ):
            return None
        observed = row.reading.observed_at
        if (
            observed is None
            or row.valid_until is None
            or row.reading.status is not ObservationStatus.AVAILABLE
        ):
            return None
        received = self._received[peer]
        deadline = min(
            row.valid_until, observed + timedelta(seconds=plan.maximum_age), received + _LINK_AGE
        )
        if not observed <= now <= deadline:
            return None
        return SourceReport(
            row.reading.value,
            row.spec.value_spec.unit,
            received,
            observed,
            deadline,
            status=row.reading.status,
            provenance=row.reading.provenance,
            quality=row.reading.quality,
            confidence=row.reading.confidence,
            reported_entity_id="ede_peer." + plan.local_id.split(".", 1)[1],
        )
