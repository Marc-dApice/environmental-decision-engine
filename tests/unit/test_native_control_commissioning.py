from dataclasses import replace
from datetime import UTC, datetime, timedelta

from custom_components.ede.core.native_control_commissioning import (
    AcceptedEvidence,
    Requirement,
    blockers,
)

NOW = datetime(2026, 12, 30, tzinfo=UTC)
REV = "synthetic-review-revision"


def evidence(requirement: Requirement) -> AcceptedEvidence:
    return AcceptedEvidence(requirement, "a" * 64, REV, NOW, True, True)


def test_default_is_every_blocker_and_not_authorization() -> None:
    assert blockers(REV, at=NOW) == tuple(Requirement)
    assert blockers("", tuple(evidence(r) for r in Requirement), at=NOW) == tuple(Requirement)


def test_valid_review_is_complete_but_does_not_produce_lease() -> None:
    records = tuple(evidence(r) for r in Requirement)
    assert blockers(REV, records, at=NOW) == ()
    assert blockers(REV, records[1:], at=NOW) == (Requirement.COMMAND_REGISTRY,)


def test_cloud_or_topic_claim_is_not_independent_physical_evidence() -> None:
    records = tuple(evidence(r) for r in Requirement)
    row = next(x for x in records if x.requirement is Requirement.PHYSICAL_COMPRESSOR_FEEDBACK)
    reviewed = tuple(
        replace(x, independent_physical_proof=False) if x is row else x for x in records
    )
    assert blockers(REV, reviewed, at=NOW) == (Requirement.PHYSICAL_COMPRESSOR_FEEDBACK,)


def test_ambiguous_duplicate_future_wrong_revision_unaccepted_and_bad_digest_fail_closed() -> None:
    r = evidence(Requirement.COMMAND_REGISTRY)
    adversaries = (
        (r, r),
        (replace(r, revision="other"),),
        (replace(r, owner_or_qualified_reviewer=False),),
        (replace(r, evidence_sha256="not-a-hash"),),
        (replace(r, accepted_at=NOW + timedelta(seconds=1)),),
        (replace(r, accepted_at=NOW.replace(tzinfo=None)),),
    )
    for rows in adversaries:
        assert blockers(REV, rows, at=NOW) == tuple(Requirement)
