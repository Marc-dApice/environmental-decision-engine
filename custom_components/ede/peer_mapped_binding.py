"""Bind a reviewed mapped offer to the actual active local configuration.

A separate config store and peer database cannot share one transaction.
Activation must commit config first, verify exact readback, then activate
approval. Pending approvals never publish, and subsequent config mismatch
invalidates the binding. This is a portable fence, not a native HA commit.
"""

from typing import cast

from .core.configuration import EDEConfiguration, load_configuration
from .core.errors import ContractError
from .core.mapped_exchange import ImportPlan


def _rows(config: EDEConfiguration, key: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], config.to_dict().get(key, []))


def _semantics(row: dict[str, object]) -> dict[str, object]:
    # A local display-name change does not redefine an input or measurement.
    return {key: value for key, value in row.items() if key != "display_name"}


def binding_matches(plan: ImportPlan, active: EDEConfiguration) -> bool:
    """Read back the exact approved binding, allowing unrelated edits and local rename."""
    try:
        reference = plan.stage(
            load_configuration({"schema_version": 1, "revision": "binding-fence"})
        )
    except ContractError:
        return False
    for key in ("registered_inputs", "logical_inputs", "source_mappings"):
        expected = _rows(reference, key)
        if not expected:
            continue
        actual = _rows(active, key)
        for row in expected:
            matches = [x for x in actual if x.get("identifier") == row.get("identifier")]
            if len(matches) != 1 or _semantics(matches[0]) != _semantics(row):
                return False
    if plan.destination == "mapped":
        # An extra source could silently turn a reviewed one-to-one mapping into failover.
        expected_ids = {row["identifier"] for row in _rows(reference, "source_mappings")}
        actual_ids = {
            row["identifier"]
            for row in _rows(active, "source_mappings")
            if row.get("logical_input_id") == plan.logical_id
        }
        if expected_ids != actual_ids:
            return False
    return True
