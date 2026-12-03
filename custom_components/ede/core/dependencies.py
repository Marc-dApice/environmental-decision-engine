"""Reject known dependency cycles across logical inputs and source entities."""

from collections.abc import Iterable, Mapping
from graphlib import CycleError, TopologicalSorter

from .contracts import SourceMapping
from .errors import ContractError


def validate_feedback(
    mappings: Iterable[SourceMapping],
    published_entities: Mapping[str, str],
    external_dependencies: Mapping[str, Iterable[str]] | None = None,
) -> None:
    """Validate declared links and registry aliases supplied by the adapter."""
    graph: dict[str, set[str]] = {}
    for entity_id, references in (external_dependencies or {}).items():
        graph.setdefault(f"entity:{entity_id}", set()).update(
            f"entity:{reference}" for reference in references
        )
    for entity_id, logical_id in published_entities.items():
        graph.setdefault(f"entity:{entity_id}", set()).add(f"input:{logical_id}")
    for mapping in mappings:
        source = f"entity:{mapping.entity_id}"
        graph.setdefault(f"input:{mapping.logical_input_id}", set()).add(source)
        graph.setdefault(source, set()).update(
            f"entity:{reference}" for reference in mapping.depends_on_entities
        )
    # Inspect the part reachable from configured inputs; unrelated external cycles are irrelevant.
    reachable = {node for node in graph if node.startswith("input:")}
    stack = list(reachable)
    while stack:
        for dependency in graph.get(stack.pop(), ()):
            if dependency not in reachable:
                reachable.add(dependency)
                stack.append(dependency)
    try:
        TopologicalSorter(
            {node: sorted(graph.get(node, ())) for node in sorted(reachable)}
        ).prepare()
    except CycleError as err:
        raise ContractError("circular dependency between EDE inputs and sources") from err
