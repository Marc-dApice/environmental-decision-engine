"""Commissioning evidence review only; never authorizes or dispatches HA actions.

An application/owner must independently verify the submitted evidence. This pure
review gate is deliberately not connected to NativeControlAdapter.arm().
"""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Requirement(StrEnum):
    COMMAND_REGISTRY = "command_registry"
    FEEDBACK_REGISTRY = "feedback_registry"
    PHYSICAL_ROOM_MAPPING = "physical_room_mapping"
    PHYSICAL_COMPRESSOR_FEEDBACK = "physical_compressor_feedback"
    MINIMUM_WEIGHTED_AIRFLOW = "minimum_weighted_airflow"
    MANUFACTURER_RUN_IDLE_POSTRUN = "manufacturer_run_idle_postrun"
    SUPPORTED_SETPOINT_FAN_LIMITS = "supported_setpoint_fan_limits"
    OWNER_HOUSE_TARGET_AND_PERIOD = "owner_house_target_and_period"
    ZONE_ELIGIBILITY_AND_OVERRIDES = "zone_eligibility_and_overrides"
    FRESH_PROVIDER_REPORTS = "fresh_provider_reports"
    MANUAL_OVERRIDE_WINS = "manual_override_wins"
    LEGACY_WRITER_INVENTORY = "legacy_writer_inventory"
    LEGACY_QUIESCENCE = "legacy_quiescence"
    RESTORE_AND_ROLLBACK = "restore_and_rollback"
    ISOLATED_ACCEPTANCE = "isolated_acceptance"
    OWNER_EXACT_RELEASE_ACCEPTANCE = "owner_exact_release_acceptance"


@dataclass(frozen=True, slots=True)
class AcceptedEvidence:
    requirement: Requirement
    evidence_sha256: str
    revision: str
    accepted_at: datetime
    owner_or_qualified_reviewer: bool
    independent_physical_proof: bool = False


_PHYSICAL = frozenset(
    {
        Requirement.PHYSICAL_ROOM_MAPPING,
        Requirement.PHYSICAL_COMPRESSOR_FEEDBACK,
        Requirement.MINIMUM_WEIGHTED_AIRFLOW,
        Requirement.MANUFACTURER_RUN_IDLE_POSTRUN,
        Requirement.SUPPORTED_SETPOINT_FAN_LIMITS,
    }
)


def blockers(
    configured_revision: str,
    reviewed: tuple[AcceptedEvidence, ...] = (),
    *,
    at: datetime,
) -> tuple[Requirement, ...]:
    """Compute missing evidence, not an authorization token or a trusted assertion.

    Duplicate, future, wrong-revision, malformed and non-accepted records cannot
    satisfy a requirement. Physical claims need independent physical evidence,
    not merely an MQTT topic or command acknowledgment. A complete review still
    requires a separate live single-writer/owner authorization gate.
    """
    if not configured_revision or at.tzinfo is None or at.utcoffset() is None:
        return tuple(Requirement)
    accepted: set[Requirement] = set()
    for item in reviewed:
        if (
            sum(other.requirement is item.requirement for other in reviewed) != 1
            or item.revision != configured_revision
            or item.owner_or_qualified_reviewer is not True
            or not re.fullmatch(r"[0-9a-f]{64}", item.evidence_sha256)
            or item.accepted_at.tzinfo is None
            or item.accepted_at.utcoffset() is None
            or item.accepted_at > at
            or (item.requirement in _PHYSICAL and item.independent_physical_proof is not True)
        ):
            continue
        accepted.add(item.requirement)
    return tuple(requirement for requirement in Requirement if requirement not in accepted)
