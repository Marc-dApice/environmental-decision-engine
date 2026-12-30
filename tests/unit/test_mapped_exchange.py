"""Phase 2 portable actual mapping/receiver tests; isolated synthetic values only."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from json import dumps, loads
from typing import Any, cast
from uuid import UUID

import pytest

from custom_components.ede.core.configuration import EDEConfiguration, load_configuration
from custom_components.ede.core.connections import IncomingInputs, PeerSnapshot
from custom_components.ede.core.errors import ContractError
from custom_components.ede.core.mapped_exchange import (
    ImportPlan,
    LocalMappedOffer,
    MappedInbox,
    MappedOffer,
    MappedSnapshot,
    build_mapped_snapshot,
    project_mapped,
)
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.observation import ObservationProvenance, ObservationStatus
from custom_components.ede.core.source_manager import SourceManager

A = UUID("10000000-0000-4000-8000-000000000001")
B = UUID("10000000-0000-4000-8000-000000000002")
C = UUID("10000000-0000-4000-8000-000000000003")
NOW = datetime(2026, 1, 1, tzinfo=UTC)
LOGICAL = "custom.temperature"
MAPPING = "mapping.test.main"


def t(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


def config(**options: Any) -> EDEConfiguration:
    return load_configuration(
        {
            "schema_version": 1,
            "revision": "sender",
            "logical_inputs": [
                {
                    "identifier": LOGICAL,
                    "domain": "custom",
                    "display_name": "Temperature",
                    "data_type": "number",
                    "unit": "C",
                    "measurement_semantics": "Air temperature",
                    "measurement_kind": "instantaneous",
                    "freshness_seconds": 120,
                    "expected_update_behavior": "polling",
                    "numeric_bounds": {"minimum": -50, "maximum": 60},
                }
            ],
            "source_mappings": [
                {
                    "identifier": MAPPING,
                    "logical_input_id": LOGICAL,
                    "physical_source_id": "test.main",
                    "integration_domain": "test",
                    "entity_id": "sensor.synthetic_test_temperature",
                    "data_type": "number",
                    "source_unit": "C",
                    "measurement_boundary": "Test room",
                    "freshness_seconds": 60,
                    "expected_update_interval_seconds": 30,
                    "semantically_verified": True,
                }
                | options
            ],
        }
    )


def empty() -> EDEConfiguration:
    return load_configuration({"schema_version": 1, "revision": "receiver"})


def candidate(
    peer: UUID = A,
    value: float = 0,
    *,
    at: int = 0,
    seconds: int = 0,
    document: EDEConfiguration | None = None,
    with_time: bool = True,
) -> LocalMappedOffer:
    document = document or config()
    manager = SourceManager(document)
    assert manager.ingest(
        MAPPING,
        SourceReport(
            value,
            "C",
            t(at),
            t(at) if with_time else None,
            valid_until=t(at + 20),
            provenance=ObservationProvenance.MEASURED,
            confidence=0.8,
        ),
    )
    result = project_mapped(
        document, manager.resolve(LOGICAL, t(seconds), "publication"), identity=peer, now=t(seconds)
    )
    assert result is not None
    return result


def send(
    peer: UUID,
    receiver: UUID,
    sequence: int,
    candidates: tuple[LocalMappedOffer, ...],
    now: int,
    shares: frozenset[str] = frozenset({LOGICAL}),
) -> bytes:
    return build_mapped_snapshot(peer, receiver, sequence, shares, candidates, now=t(now))


def joined(peer: UUID = A) -> MappedInbox:
    inbox = MappedInbox(B)
    inbox.enable(peer)
    return inbox


def accept(
    inbox: MappedInbox,
    row: LocalMappedOffer,
    destination: str = "mapped",
    age: int = 120,
    now: int = 0,
) -> ImportPlan:
    plan = inbox.accept(
        row.origin,
        LOGICAL,
        row.offer.spec.revision,
        destination=destination,
        maximum_age=age,
        now=t(now),
    )
    base = empty()
    inbox.activate(plan, previous=base, activated=plan.stage(base), now=t(now))
    return plan


def test_mapped_to_input_or_mapped_and_actual_normalization() -> None:
    row = candidate()
    inbox = joined()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    assert inbox.report(A, LOGICAL, now=NOW) is None
    raw = accept(inbox, row, "input").stage(empty())
    assert raw.registered_inputs is not None and not raw.logical_inputs and not raw.source_mappings
    inbox.reject(A, LOGICAL)
    plan = accept(inbox, row)
    draft = plan.stage(empty())
    assert draft.registered_inputs == raw.registered_inputs
    assert draft.logical_inputs[0].identifier == plan.logical_id
    assert draft.logical_inputs[0].unit == "C"
    assert str(A) in str(draft.logical_inputs[0].measurement_scope)
    assert draft.logical_inputs[0].numeric_bounds == row.offer.spec.bounds
    assert draft.source_mappings[0].expected_update_interval == timedelta(seconds=30)
    assert not draft.rules
    observation = inbox.report(A, LOGICAL, now=NOW)
    assert observation is not None and observation.value == 0
    assert observation.observed_at == NOW and observation.valid_until == t(20)
    assert observation.confidence == 0.8
    manager = SourceManager(draft)
    assert manager.ingest(draft.source_mappings[0].identifier, observation)
    resolved = manager.resolve(plan.logical_id, t(1))
    assert resolved.available and resolved.value == 0
    assert resolved.observed_at == NOW and resolved.provenance is ObservationProvenance.MEASURED
    assert manager.resolve(plan.logical_id, t(21)).value is None
    # No re-export through a locally mapped imported value, despite valid resolution.
    assert (
        project_mapped(
            draft, manager.resolve(plan.logical_id, t(21), "publication"), identity=B, now=t(21)
        )
        is None
    )
    assert plan.local_id != IncomingInputs.local_identifier(A, row.offer.spec.value_spec.input_id)


def test_independent_one_to_many_and_many_to_one() -> None:
    one, two = candidate(A, 10), candidate(C, 22)
    inbox_b, inbox_c = joined(), MappedInbox(C)
    inbox_b.enable(C)
    inbox_c.enable(A)
    inbox_b.receive(send(A, B, 1, (one, two), 0), sender=A, now=NOW)
    inbox_b.receive(send(C, B, 1, (one, two), 0), sender=C, now=NOW)
    inbox_c.receive(send(A, C, 1, (one,), 0, frozenset()), sender=A, now=NOW)
    assert inbox_c.report(A, LOGICAL, now=NOW) is None
    assert accept(inbox_b, one).local_id != accept(inbox_b, two).local_id
    reports = [inbox_b.report(peer, LOGICAL, now=NOW) for peer in (A, C)]
    assert [r.value for r in reports if r is not None] == [10, 22]
    inbox_b.receive(send(A, B, 2, (one,), 1, frozenset()), sender=A, now=t(1))
    assert inbox_b.report(A, LOGICAL, now=t(1)) is None
    assert inbox_b.report(C, LOGICAL, now=t(1)) is not None
    inbox_b.receive(send(A, B, 3, (one,), 2), sender=A, now=t(2))
    assert inbox_b.report(A, LOGICAL, now=t(2)) is None
    inbox_c.receive(send(A, C, 2, (one,), 2), sender=A, now=t(2))
    assert accept(inbox_c, one, now=2).peer == A
    assert inbox_c.report(A, LOGICAL, now=t(2)) is not None


def test_changed_spec_requires_new_approval_even_after_revert() -> None:
    original = candidate()
    changed = candidate(document=config(expected_update_interval_seconds=20))
    assert changed.offer.spec.revision != original.offer.spec.revision
    inbox = joined()
    inbox.receive(send(A, B, 1, (original,), 0), sender=A, now=NOW)
    old = accept(inbox, original)
    inbox.receive(send(A, B, 2, (changed,), 1), sender=A, now=t(1))
    assert inbox.report(A, LOGICAL, now=t(1)) is None
    with pytest.raises(ContractError):
        accept(inbox, original, now=1)
    new = accept(inbox, changed, now=1)
    assert old.local_id == new.local_id
    inbox.receive(send(A, B, 3, (original,), 2), sender=A, now=t(2))
    assert inbox.report(A, LOGICAL, now=t(2)) is None


def test_repeated_network_sync_cannot_refresh_or_extend_measurement_age() -> None:
    row = candidate()
    inbox = joined()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    accept(inbox, row, age=10)
    inbox.receive(send(A, B, 2, (row,), 9), sender=A, now=t(9))
    report = inbox.report(A, LOGICAL, now=t(9))
    assert report is not None and report.observed_at == NOW and report.valid_until == t(10)
    assert inbox.report(A, LOGICAL, now=t(11)) is None
    stale = candidate(seconds=21)
    assert stale.offer.reading.status is ObservationStatus.UNAVAILABLE
    assert stale.offer.reading.value is None and stale.offer.valid_until is None
    missing_time = candidate(with_time=False)
    assert missing_time.offer.reading.status is ObservationStatus.UNAVAILABLE


def test_disconnect_replay_and_revocation() -> None:
    row = candidate()
    inbox = joined()
    payload = send(A, B, 1, (row,), 0)
    inbox.receive(payload, sender=A, now=NOW)
    accept(inbox, row)
    inbox.disconnect(A)
    assert inbox.report(A, LOGICAL, now=NOW) is None
    with pytest.raises(ContractError):
        inbox.receive(payload, sender=A, now=NOW)
    inbox.receive(send(A, B, 2, (row,), 1), sender=A, now=t(1))
    assert inbox.report(A, LOGICAL, now=t(1)) is not None
    inbox.revoke(A)
    assert inbox.report(A, LOGICAL, now=t(1)) is None
    with pytest.raises(ContractError):
        inbox.receive(send(A, B, 3, (row,), 1), sender=A, now=t(1))
    inbox.enable(A)
    inbox.receive(send(A, B, 3, (row,), 1), sender=A, now=t(1))
    assert inbox.report(A, LOGICAL, now=t(1)) is None


def test_v1_parser_rejects_v2_and_v2_requires_explicit_identity() -> None:
    row = candidate()
    payload = send(A, B, 1, (row,), 0)
    with pytest.raises(ContractError):
        PeerSnapshot.decode(payload, authenticated_sender=A, receiver=B, now=NOW)
    with pytest.raises(ContractError):
        MappedSnapshot.decode(payload, sender=A, receiver=C, now=NOW)
    with pytest.raises(ContractError):
        MappedSnapshot.decode(payload, sender=C, receiver=B, now=NOW)
    with pytest.raises(ContractError):
        MappedSnapshot.decode(PeerSnapshot(A, B, 1, ()).encode(), sender=A, receiver=B, now=NOW)


@pytest.mark.parametrize("corruption", ["revision", "expiry", "kind", "unit", "duplicate", "value"])
def test_malformed_mapped_payloads_fail_closed(corruption: str) -> None:
    row = candidate()
    inbox = joined()
    payload = send(A, B, 1, (row,), 0)
    inbox.receive(payload, sender=A, now=NOW)
    accept(inbox, row)
    raw = loads(payload)
    raw["sequence"] = 2
    offer = raw["mapped"][0]
    if corruption == "revision":
        offer["revision"] = "fake"
    elif corruption == "expiry":
        offer["valid_until"] = t(61).isoformat()
    elif corruption == "kind":
        offer["kind"] = "command"
    elif corruption == "unit":
        offer["spec"]["value_spec"]["unit"] = "W"
    elif corruption == "duplicate":
        raw["mapped"].append(offer)
    elif corruption == "value":
        offer["reading"]["value"] = 200
    with pytest.raises(ContractError):
        inbox.receive(dumps(raw).encode(), sender=A, now=t(1))
    assert inbox.report(A, LOGICAL, now=t(1)) is None


def test_wrong_destination_and_append_only_stage() -> None:
    row = candidate()
    inbox = joined()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    with pytest.raises(ContractError):
        accept(inbox, row, "write")
    plan = accept(inbox, row)
    with pytest.raises(ContractError):
        accept(inbox, row, "input")
    existing = config()
    draft = plan.stage(existing)
    assert draft.logical_inputs[:1] == existing.logical_inputs
    assert draft.source_mappings[:1] == existing.source_mappings
    with pytest.raises(ContractError):
        plan.stage(draft)


def test_no_reexport_from_derived_or_dependent_source() -> None:
    for document in (
        config(integration_domain="template"),
        config(depends_on_entities=["sensor.other"]),
    ):
        manager = SourceManager(document)
        manager.ingest(MAPPING, SourceReport(20, "C", NOW, NOW))
        assert (
            project_mapped(
                document, manager.resolve(LOGICAL, NOW, "publication"), identity=A, now=NOW
            )
            is None
        )


def test_ambiguous_frequency_withholds_entire_offer() -> None:
    raw = config().to_dict()
    mappings = cast(list[dict[str, object]], raw["source_mappings"])
    mappings.append(
        mappings[0]
        | {
            "identifier": "mapping.test.other",
            "physical_source_id": "test.other",
            "entity_id": "sensor.synthetic_other_temperature",
            "priority": 200,
            "expected_update_interval_seconds": 60,
        }
    )
    document = load_configuration(raw)
    manager = SourceManager(document)
    result = manager.resolve(LOGICAL, NOW, "publication")
    assert project_mapped(document, result, identity=A, now=NOW) is None


def test_unavailable_followed_by_older_observation_rejected() -> None:
    inbox = joined()
    row = candidate(at=5, seconds=5)
    inbox.receive(send(A, B, 1, (row,), 5), sender=A, now=t(5))
    accept(inbox, row, now=5)
    unavailable = candidate(at=5, seconds=26)
    inbox.receive(send(A, B, 2, (unavailable,), 26), sender=A, now=t(26))
    assert inbox.report(A, LOGICAL, now=t(26)) is None
    with pytest.raises(ContractError):
        inbox.receive(send(A, B, 3, (candidate(),), 27), sender=A, now=t(27))


def test_same_time_conflict_fails_closed() -> None:
    inbox = joined()
    row = candidate()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    accept(inbox, row)
    with pytest.raises(ContractError):
        inbox.receive(send(A, B, 2, (candidate(value=1),), 1), sender=A, now=t(1))
    assert inbox.report(A, LOGICAL, now=t(1)) is None


def test_bounds_and_validity_checked_independently() -> None:
    row = candidate()
    bad = replace(row.offer, valid_until=t(1000))
    with pytest.raises(ContractError):
        MappedOffer.from_wire(bad.to_wire(), now=NOW)
    assert row.offer.spec.value_spec.maximum_age_seconds == 60


def test_native_source_report_timestamp_must_be_explicit_and_cannot_be_newer() -> None:
    document = config()
    manager = SourceManager(document)
    manager.ingest(MAPPING, SourceReport(10, "C", t(5), provenance=ObservationProvenance.REPORTED))
    result = manager.resolve(LOGICAL, t(6), "publication")
    for timestamp in (None, t(6)):
        offer = project_mapped(document, result, identity=A, now=t(6), ha_reported_at=timestamp)
        assert offer is not None and offer.offer.reading.value is None
    offer = project_mapped(document, result, identity=A, now=t(6), ha_reported_at=t(3))
    assert offer is not None and offer.offer.reading.value == 10
    assert offer.offer.reading.timestamp_kind == "ha_state_report"
    assert offer.offer.reading.observed_at == t(3)


@pytest.mark.parametrize(
    "kind,value,allowed",
    [
        ("boolean", False, []),
        ("categorical", "standby", ["standby", "active"]),
        ("text", "idle", []),
    ],
)
def test_non_numeric_values_are_not_converted(
    kind: str, value: bool | str, allowed: list[str]
) -> None:
    document = load_configuration(
        {
            "schema_version": 1,
            "revision": "non-numeric",
            "logical_inputs": [
                {
                    "identifier": LOGICAL,
                    "domain": "custom",
                    "display_name": "State",
                    "data_type": kind,
                    "allowed_values": allowed,
                    "measurement_semantics": "Equipment state",
                    "freshness_seconds": 120,
                }
            ],
            "source_mappings": [
                {
                    "identifier": MAPPING,
                    "logical_input_id": LOGICAL,
                    "physical_source_id": "test.main",
                    "integration_domain": "test",
                    "entity_id": "sensor.synthetic_state",
                    "data_type": kind,
                    "source_unit": None,
                    "measurement_boundary": "Test room",
                    "semantically_verified": True,
                    "freshness_seconds": 120,
                }
            ],
        }
    )
    manager = SourceManager(document)
    assert manager.ingest(MAPPING, SourceReport(value, None, NOW, NOW))
    row = project_mapped(
        document, manager.resolve(LOGICAL, NOW, "publication"), identity=A, now=NOW
    )
    assert row is not None and row.offer.reading.value == value
    inbox = joined()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    plan = accept(inbox, row)
    target = plan.stage(empty())
    report = inbox.report(A, LOGICAL, now=NOW)
    assert report is not None and type(report.value) is type(value)
    remote = SourceManager(target)
    assert remote.ingest(target.source_mappings[0].identifier, report)
    assert remote.resolve(plan.logical_id, NOW).value == value


def test_link_expiry_bound_and_same_time_extension_denied() -> None:
    row = candidate(document=config(freshness_seconds=120))
    inbox = joined()
    extended = replace(row, offer=replace(row.offer, valid_until=t(119)))
    inbox.receive(send(A, B, 1, (extended,), 0), sender=A, now=NOW)
    accept(inbox, extended)
    assert inbox.report(A, LOGICAL, now=t(89)) is not None
    assert inbox.report(A, LOGICAL, now=t(91)) is None
    shorter = replace(row, offer=replace(row.offer, valid_until=t(100)))
    inbox.receive(send(A, B, 2, (shorter,), 91), sender=A, now=t(91))
    assert inbox.report(A, LOGICAL, now=t(92)) is not None
    with pytest.raises(ContractError):
        inbox.receive(send(A, B, 3, (extended,), 92), sender=A, now=t(92))
    assert inbox.report(A, LOGICAL, now=t(92)) is None


def test_source_selection_policy_change_revision_even_if_units_same() -> None:
    row = candidate()
    modified = candidate(document=config(priority=200))
    assert modified.offer.spec.value_spec.unit == row.offer.spec.value_spec.unit
    assert modified.offer.spec.revision != row.offer.spec.revision


def test_same_named_mapped_imports_can_coexist_in_one_config() -> None:
    one, two = candidate(A), candidate(C)
    inbox = joined()
    inbox.enable(C)
    inbox.receive(send(A, B, 1, (one,), 0), sender=A, now=NOW)
    inbox.receive(send(C, B, 1, (two,), 0), sender=C, now=NOW)
    both = accept(inbox, two).stage(accept(inbox, one).stage(empty()))
    assert len(both.logical_inputs) == 2
    assert len({row.identifier for row in both.logical_inputs}) == 2
    assert len({row.measurement_scope for row in both.logical_inputs}) == 2


def test_approval_does_not_authorize_unapplied_or_modified_config() -> None:
    row = candidate()
    inbox = joined()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    plan = inbox.accept(
        A, LOGICAL, row.offer.spec.revision, destination="mapped", maximum_age=60, now=NOW
    )
    assert inbox.report(A, LOGICAL, now=NOW) is None
    base = empty()
    candidate_config = plan.stage(base)
    with pytest.raises(ContractError):
        inbox.activate(plan, previous=base, activated=base, now=NOW)
    with pytest.raises(ContractError):
        inbox.activate(
            replace(plan, maximum_age=1000), previous=base, activated=candidate_config, now=NOW
        )
    inbox.activate(plan, previous=base, activated=candidate_config, now=NOW)
    assert inbox.report(A, LOGICAL, now=NOW) is not None
    changed = candidate(document=config(priority=300))
    inbox.receive(send(A, B, 2, (changed,), 1), sender=A, now=t(1))
    reapproval = inbox.accept(
        A, LOGICAL, changed.offer.spec.revision, destination="mapped", maximum_age=60, now=t(1)
    )
    assert inbox.report(A, LOGICAL, now=t(1)) is None
    with pytest.raises(ContractError):
        reapproval.stage(candidate_config)
    inbox.revoke(A)
    with pytest.raises(ContractError):
        inbox.activate(reapproval, previous=base, activated=reapproval.stage(base), now=t(1))


def test_pending_acceptance_cannot_survive_spec_change_and_revert() -> None:
    row = candidate()
    inbox = joined()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    plan = inbox.accept(
        A, LOGICAL, row.offer.spec.revision, destination="input", maximum_age=60, now=NOW
    )
    changed = candidate(document=config(priority=300))
    inbox.receive(send(A, B, 2, (changed,), 1), sender=A, now=t(1))
    inbox.receive(send(A, B, 3, (row,), 2), sender=A, now=t(2))
    base = empty()
    with pytest.raises(ContractError):
        inbox.activate(plan, previous=base, activated=plan.stage(base), now=t(2))
    assert inbox.report(A, LOGICAL, now=t(2)) is None


@pytest.mark.parametrize(
    "corrupt",
    [
        "alias",
        "bounds",
        "kind",
        "expiry_format",
        "unavailable_deadline",
        "invalid_json",
        "large",
        "count",
    ],
)
def test_additional_contract_rejections(corrupt: str) -> None:
    from custom_components.ede.core.connections import MAX_BYTES, MAX_READINGS

    row = candidate()
    raw = loads(send(A, B, 1, (row,), 0))
    offer = raw["mapped"][0]
    if corrupt == "alias":
        offer["spec"]["value_spec"]["input_id"] = "ede_input.not_the_alias"
    elif corrupt == "bounds":
        offer["spec"]["bounds"]["maximum"] = "infinite"
    elif corrupt == "kind":
        offer["spec"]["measurement_kind"] = "other"
    elif corrupt == "expiry_format":
        offer["valid_until"] = "2026-01-01 00:00:20+00:00"
    elif corrupt == "unavailable_deadline":
        unavailable = candidate(seconds=21).offer.to_wire()
        unavailable["valid_until"] = t(20).isoformat()
        raw["mapped"] = [unavailable]
    elif corrupt == "count":
        raw["mapped"] = [{}] * (MAX_READINGS + 1)
    data = dumps(raw).encode()
    if corrupt == "invalid_json":
        data = b"{not a json document"
    elif corrupt == "large":
        data = b" " * (MAX_BYTES + 1)
    with pytest.raises(ContractError):
        MappedSnapshot.decode(data, sender=A, receiver=B, now=t(21))


def test_reapproval_uses_fresh_nonce_not_previous_plan() -> None:
    row = candidate()
    inbox = joined()
    inbox.receive(send(A, B, 1, (row,), 0), sender=A, now=NOW)
    first = inbox.accept(
        A, LOGICAL, row.offer.spec.revision, destination="mapped", maximum_age=60, now=NOW
    )
    inbox.reject(A, LOGICAL)
    second = inbox.accept(
        A, LOGICAL, row.offer.spec.revision, destination="mapped", maximum_age=60, now=NOW
    )
    assert first.approval_id != second.approval_id
    with pytest.raises(ContractError):
        inbox.activate(first, previous=empty(), activated=first.stage(empty()), now=NOW)
    inbox.activate(second, previous=empty(), activated=second.stage(empty()), now=NOW)
    assert inbox.report(A, LOGICAL, now=NOW) is not None
