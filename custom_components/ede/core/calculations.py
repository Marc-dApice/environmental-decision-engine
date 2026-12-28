"""Bounded, typed, reusable calculation definitions; no executable expressions."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from graphlib import CycleError, TopologicalSorter
from math import isfinite

from .contracts import DataType, LogicalInputContract, SourceMapping
from .errors import ConfigurationError
from .identifiers import validate_entity_id

# Each quantity is explicit (a matching unit alone is never sufficient).
RECIPES: dict[str, tuple[dict[str, tuple[str, str]], tuple[str, str], tuple[str, ...]]] = {
    "battery_runtime": (
        {"soc": ("battery_state_of_charge", "%"), "discharge": ("battery_discharge_power", "W")},
        ("battery_runtime_to_reserve", "h"),
        ("capacity_kwh", "reserve_percent"),
    ),
    "solar_surplus": (
        {"generation": ("pv_generation_power", "W"), "load": ("house_load_power", "W")},
        ("available_solar_surplus", "W"),
        (),
    ),
    "apparent_power": (
        {"voltage": ("rms_voltage", "V"), "current": ("rms_current", "A")},
        ("single_phase_apparent_power", "VA"),
        (),
    ),
    "calibrated_illuminance": (
        {"raw": ("illuminance_raw", "count")},
        ("illuminance", "lx"),
        ("scale", "offset"),
    ),
}


@dataclass(frozen=True, slots=True)
class Calculation:
    """Immutable configuration, referenced by an internal calculated source ID."""

    identifier: str
    kind: str
    scope: str
    inputs: tuple[tuple[str, str], ...]
    parameters: tuple[tuple[str, float], ...]
    max_skew: timedelta

    @property
    def result_contract(self) -> tuple[str, str]:
        return RECIPES[self.kind][1]

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.identifier,
            "kind": self.kind,
            "scope": self.scope,
            "inputs": dict(self.inputs),
            "parameters": dict(self.parameters),
            "maximum_skew_seconds": self.max_skew.total_seconds(),
        }

    def compute(self, values: Mapping[str, float]) -> float | None:
        """Return None for impossible or undefined values; zero is meaningful only when valid."""
        p = dict(self.parameters)
        if any(not isfinite(v) for v in values.values()):
            return None
        if self.kind == "battery_runtime":
            soc, draw = values["soc"], values["discharge"]
            if not 0 <= soc <= 100 or draw <= 0:
                return None
            result = max(0.0, soc - p["reserve_percent"]) / 100 * p["capacity_kwh"] * 1000 / draw
        elif self.kind == "solar_surplus":
            generation, load = values["generation"], values["load"]
            if min(generation, load) < 0:
                return None
            result = max(0.0, generation - load)
        elif self.kind == "apparent_power":
            if min(values.values()) < 0:
                return None
            result = values["voltage"] * values["current"]
        else:
            result = values["raw"] * p["scale"] + p["offset"]
        return result if isfinite(result) and result >= 0 else None


def _finite(value: object, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ConfigurationError(path, "requires a finite number")
    try:
        result = float(value)
    except OverflowError as err:
        raise ConfigurationError(path, "requires a finite number") from err
    if not isfinite(result):
        raise ConfigurationError(path, "requires a finite number")
    return result


def parse_calculations(raw: object) -> tuple[Calculation, ...]:
    if not isinstance(raw, list) or len(raw) > 32:
        raise ConfigurationError(
            "$.calculated_inputs", "requires an array of up to 32 calculations"
        )
    result: list[Calculation] = []
    seen: set[str] = set()
    for i, row in enumerate(raw):
        path = f"$.calculated_inputs[{i}]"
        if not isinstance(row, dict) or set(row) != {
            "id",
            "kind",
            "scope",
            "inputs",
            "parameters",
            "maximum_skew_seconds",
        }:
            raise ConfigurationError(
                path, "requires id, kind, scope, inputs, parameters and maximum_skew_seconds"
            )
        key, kind, scope = row["id"], row["kind"], row["scope"]
        if not isinstance(key, str) or not key.startswith("calculated.") or len(key) > 100:
            raise ConfigurationError(path, "requires an internal calculated.* ID")
        validate_entity_id(key)
        if key in seen:
            raise ConfigurationError(path, "duplicate calculation ID")
        seen.add(key)
        if not isinstance(kind, str) or kind not in RECIPES:
            raise ConfigurationError(path, "unsupported calculation kind")
        if not isinstance(scope, str) or not scope.strip() or len(scope) > 120:
            raise ConfigurationError(path, "requires an explicit measurement scope")
        operands, _, parameters = RECIPES[kind]
        refs, params = row["inputs"], row["parameters"]
        if (
            not isinstance(refs, dict)
            or set(refs) != set(operands)
            or any(not isinstance(v, str) or not v for v in refs.values())
        ):
            raise ConfigurationError(path, "named inputs must match the calculation kind")
        if len(set(refs.values())) != len(refs):
            raise ConfigurationError(path, "different operands require different logical inputs")
        if not isinstance(params, dict) or set(params) != set(parameters):
            raise ConfigurationError(path, "parameters must match the calculation kind")
        numbers = {name: _finite(params[name], path) for name in parameters}
        if kind == "battery_runtime" and not (
            0 < numbers["capacity_kwh"] <= 100000 and 0 <= numbers["reserve_percent"] <= 100
        ):
            raise ConfigurationError(path, "invalid usable capacity or reserve percentage")
        if kind == "calibrated_illuminance" and numbers["scale"] <= 0:
            raise ConfigurationError(path, "calibration scale must be positive")
        skew = _finite(row["maximum_skew_seconds"], path)
        if not 0 < skew <= 3600:
            raise ConfigurationError(
                path, "maximum timestamp skew must be between 0 and 3600 seconds"
            )
        result.append(
            Calculation(
                key,
                kind,
                scope,
                tuple(sorted(refs.items())),
                tuple(sorted(numbers.items())),
                timedelta(seconds=skew),
            )
        )
    return tuple(result)


def calculation_order(
    inputs: tuple[LogicalInputContract, ...],
    mappings: tuple[SourceMapping, ...],
    calculations: tuple[Calculation, ...],
) -> tuple[str, ...]:
    """Validate quantity, unit, scope, references and transitive dependency cycles."""
    contracts = {item.identifier: item for item in inputs}
    recipes = {item.identifier: item for item in calculations}
    graph: dict[str, set[str]] = {key: set() for key in contracts}
    for definition in calculations:
        for name, ref in definition.inputs:
            expected = RECIPES[definition.kind][0][name]
            c = contracts.get(ref)
            if (
                c is None
                or c.data_type is not DataType.NUMBER
                or (c.measurement_semantics, c.unit, c.measurement_scope)
                != (*expected, definition.scope)
            ):
                raise ConfigurationError(
                    "$.calculated_inputs",
                    f"{definition.identifier}: {name} quantity, unit or scope mismatch",
                )
    for m in mappings:
        if m.integration_domain != "calculated" and not m.entity_id.startswith("calculated."):
            continue
        recipe = recipes.get(m.entity_id)
        if (
            m.integration_domain != "calculated"
            or recipe is None
            or (
                m.registry_id is not None
                or m.entity_attribute is not None
                or m.timestamp_attribute is not None
                or m.upstream_dependency_id is not None
                or bool(m.depends_on_entities)
            )
        ):
            raise ConfigurationError(
                "$.source_mappings", "invalid internal calculated input binding"
            )
        c = contracts.get(m.logical_input_id)
        if (
            c is None
            or c.data_type is not DataType.NUMBER
            or (c.measurement_semantics, c.unit, c.measurement_scope)
            != (*recipe.result_contract, recipe.scope)
            or (
                m.source_unit != recipe.result_contract[1]
                or m.measurement_boundary != recipe.scope
                or m.physical_source_id != recipe.identifier
                or m.conversion_multiplier != 1
                or m.conversion_offset != 0
            )
        ):
            raise ConfigurationError(
                "$.source_mappings", "calculated source quantity, unit, scope or identity mismatch"
            )
        graph[c.identifier].update(ref for _, ref in recipe.inputs)
    try:
        return tuple(TopologicalSorter(graph).static_order())
    except CycleError as err:
        raise ConfigurationError("$.calculated_inputs", "circular calculation dependency") from err


@dataclass(frozen=True, slots=True)
class ComponentEvidence:
    name: str
    logical_id: str
    source_id: str
    entity_id: str
    raw_value: float | int | str | bool | None
    value: float
    observed_at: str | None
    effective_timestamp: str
    received_at: str
    valid_until: str
    provenance: str


@dataclass(frozen=True, slots=True)
class CalculationEvidence:
    identifier: str
    kind: str
    revision: str
    calculated_at: datetime
    parameters: tuple[tuple[str, float], ...]
    components: tuple[ComponentEvidence, ...]

    def to_dict(self) -> dict[str, object]:
        from dataclasses import asdict

        return {
            "id": self.identifier,
            "kind": self.kind,
            "revision": self.revision,
            "calculated_at": self.calculated_at.isoformat(),
            "parameters": dict(self.parameters),
            "components": [asdict(component) for component in self.components],
        }
