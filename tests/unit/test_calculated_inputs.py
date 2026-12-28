"""Calculated input acceptance using synthetic evidence only."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from custom_components.ede.core.calculations import parse_calculations
from custom_components.ede.core.configuration import load_configuration
from custom_components.ede.core.contracts import EligibilityProfile
from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.normalization import SourceReport
from custom_components.ede.core.observation import ObservationProvenance, ObservationStatus
from custom_components.ede.core.source_manager import SourceManager

START = datetime(2026, 12, 26, tzinfo=UTC)
SCOPE = "synthetic home"
SOC = "custom.soc"
DRAW = "custom.draw"
RUNTIME = "custom.runtime"
SECOND = "custom.runtime_secondary"
CALC = "calculated.runtime"
MEASURED = "mapping.measured"


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def logical(key: str, semantic: str, unit: str) -> dict[str, Any]:
    return {
        "identifier": key,
        "domain": "custom",
        "display_name": key,
        "data_type": "number",
        "unit": unit,
        "measurement_scope": SCOPE,
        "measurement_semantics": semantic,
        "freshness_seconds": 60,
    }


def mapping(key: str, target: str, source: str, unit: str, priority: int) -> dict[str, Any]:
    internal = source.startswith("calculated.")
    return {
        "identifier": key,
        "logical_input_id": target,
        "physical_source_id": source,
        "integration_domain": "calculated" if internal else "synthetic",
        "entity_id": source if internal else "sensor." + source.replace(".", "_"),
        "data_type": "number",
        "source_unit": unit,
        "measurement_boundary": SCOPE,
        "priority": priority,
        "freshness_seconds": 45,
        "recovery_observations": 1,
        "semantically_verified": True,
    }


def document(*, calculated_primary: bool = True) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "revision": "synthetic_calculation_v1",
        "logical_inputs": [
            logical(SOC, "battery_state_of_charge", "%"),
            logical(DRAW, "battery_discharge_power", "W"),
            logical(RUNTIME, "battery_runtime_to_reserve", "h"),
            logical(SECOND, "battery_runtime_to_reserve", "h"),
        ],
        "calculated_inputs": [
            {
                "id": CALC,
                "kind": "battery_runtime",
                "scope": SCOPE,
                "inputs": {"soc": SOC, "discharge": DRAW},
                "parameters": {"capacity_kwh": 10, "reserve_percent": 20},
                "maximum_skew_seconds": 10,
            }
        ],
        "source_mappings": [
            mapping("mapping.soc", SOC, "synthetic.soc", "%", 1),
            mapping("mapping.draw", DRAW, "synthetic.draw", "W", 1),
            mapping("mapping.calculated", RUNTIME, CALC, "h", 1 if calculated_primary else 2),
            mapping("mapping.calculated_second", SECOND, CALC, "h", 1),
            mapping(MEASURED, RUNTIME, "synthetic.runtime", "h", 2 if calculated_primary else 1),
        ],
    }


def report(
    manager: SourceManager,
    key: str,
    value: object,
    unit: str,
    second: float,
    *,
    original: float | None = None,
    unavailable: bool = False,
) -> bool:
    return manager.ingest(
        key,
        SourceReport(
            value,
            unit,
            at(second),
            observed_at=at(original) if original is not None else None,
            status=ObservationStatus.UNAVAILABLE if unavailable else ObservationStatus.AVAILABLE,
        ),
    )


@pytest.mark.parametrize("primary", [True, False])
def test_reuse_bidirectional_failover_and_expiry(primary: bool) -> None:
    config = load_configuration(document(calculated_primary=primary))
    assert load_configuration(config.to_dict()) == config
    manager = SourceManager(config)
    assert not manager.resolve(RUNTIME, at(0)).available
    report(manager, "mapping.soc", 60, "%", 1)
    report(manager, "mapping.draw", 1000, "W", 2)
    for key in (RUNTIME, SECOND):
        result = manager.resolve(key, at(2))
        assert result.value == pytest.approx(4)
        assert result.provenance is ObservationProvenance.CALCULATED
        assert result.observation and result.observation.calculation
        trace = result.observation.calculation.to_dict()
        assert trace["revision"] == config.revision
        assert len(trace["components"]) == 2  # type: ignore[arg-type]
        assert result.valid_until == at(46)
    report(manager, MEASURED, 4, "h", 3)
    result = manager.resolve(RUNTIME, at(3))
    assert result.selected_source_id == (CALC if primary else "synthetic.runtime")
    report(manager, "mapping.draw", None, "W", 4, unavailable=True)
    assert manager.resolve(RUNTIME, at(4)).selected_source_id == "synthetic.runtime"
    assert manager.resolve(SECOND, at(4)).value is None
    report(manager, "mapping.draw", 1000, "W", 5)
    assert manager.resolve(SECOND, at(5)).value == pytest.approx(4)
    if not primary:
        report(manager, MEASURED, None, "h", 6, unavailable=True)
        assert manager.resolve(RUNTIME, at(6)).selected_source_id == CALC
    assert manager.resolve(SECOND, at(47)).value is None
    # A tick cannot extend upstream freshness or create a fresh result.


def test_timestamp_alignment_zero_and_no_spoof() -> None:
    manager = SourceManager(load_configuration(document()))
    assert not report(manager, "mapping.calculated", 99, "h", 0)
    report(manager, "mapping.soc", 60, "%", 1)
    report(manager, "mapping.draw", 1000, "W", 15)
    assert manager.resolve(RUNTIME, at(15)).value is None
    assert manager.calculation_reason("mapping.calculated") == "timestamp_misalignment"
    report(manager, "mapping.soc", 10, "%", 16)
    assert manager.resolve(RUNTIME, at(16)).value == 0
    report(manager, "mapping.draw", 0, "W", 17)
    assert manager.resolve(RUNTIME, at(17)).value is None
    report(manager, "mapping.draw", 1000, "W", 18)
    assert manager.resolve(RUNTIME, at(18)).value == 0
    manager.set_calculation_paused("mapping.calculated", True, at(19))
    assert manager.resolve(RUNTIME, at(19)).value is None
    assert manager.resolve(SECOND, at(19)).value == 0
    manager.set_calculation_paused("mapping.calculated", False, at(20))
    assert manager.resolve(RUNTIME, at(20)).value is None
    report(manager, "mapping.soc", 10, "%", 21)
    report(manager, "mapping.draw", 1000, "W", 22)
    assert manager.resolve(RUNTIME, at(22)).value == 0


@pytest.mark.parametrize(
    "change", ["scope", "unit", "quantity", "unknown", "fake", "unsafe", "params"]
)
def test_reject_contract_mismatch(change: str) -> None:
    raw = document()
    if change == "scope":
        raw["logical_inputs"][0]["measurement_scope"] = "other house"
    elif change == "unit":
        raw["logical_inputs"][0]["unit"] = "W"
    elif change == "quantity":
        raw["logical_inputs"][2]["measurement_semantics"] = "wrong duration"
    elif change == "unknown":
        raw["calculated_inputs"][0]["inputs"]["soc"] = "custom.missing"
    elif change == "fake":
        raw["source_mappings"][2]["integration_domain"] = "synthetic"
    elif change == "unsafe":
        raw["calculated_inputs"][0]["kind"] = "eval"
    else:
        raw["calculated_inputs"][0]["parameters"]["capacity_kwh"] = -1
    with pytest.raises(ConfigurationError):
        load_configuration(raw)


@pytest.mark.parametrize(
    ("kind", "inputs", "params", "expected"),
    [
        ("solar_surplus", {"generation": 3500, "load": 1200}, {}, 2300),
        ("solar_surplus", {"generation": 200, "load": 1200}, {}, 0),
        ("apparent_power", {"voltage": 230, "current": 10}, {}, 2300),
        ("calibrated_illuminance", {"raw": 100}, {"scale": 2, "offset": 3}, 203),
    ],
)
def test_constrained_recipes(
    kind: str, inputs: dict[str, float], params: dict[str, float], expected: float
) -> None:
    (recipe,) = parse_calculations(
        [
            {
                "id": "calculated.example",
                "kind": kind,
                "scope": SCOPE,
                "inputs": {key: f"custom.{key}" for key in inputs},
                "parameters": params,
                "maximum_skew_seconds": 10,
            }
        ]
    )
    assert recipe.compute(inputs) == pytest.approx(expected)
    if kind == "apparent_power":
        assert recipe.result_contract == ("single_phase_apparent_power", "VA")


def test_independence_and_schema() -> None:
    raw = document()
    schema = json.loads(Path("custom_components/ede/schemas/config-v1.schema.json").read_text())
    Draft202012Validator(schema).validate(raw)
    config = load_configuration(raw)
    manager = SourceManager(
        config, [EligibilityProfile("independent", require_independent_fallback=True)]
    )
    report(manager, MEASURED, 4, "h", 1)
    assert not manager.resolve(RUNTIME, at(1), "independent").available
    assert manager.resolve(RUNTIME, at(1)).value == 4


def test_registered_calculation_can_be_mapped_from_editor() -> None:
    from unittest.mock import Mock

    from custom_components.ede.core.registered_inputs import register_legacy_inputs
    from custom_components.ede.mapping import map_registered_input

    raw = document()
    raw["source_mappings"] = raw["source_mappings"][:2]
    raw["logical_inputs"] = raw["logical_inputs"][:2]
    explicit = register_legacy_inputs(raw)
    cast(list[dict[str, object]], explicit["registered_inputs"]).append(
        {
            "identifier": "ede_input.runtime",
            "display_name": "Calculated runtime",
            "entity_id": CALC,
            "integration_domain": "calculated",
            "data_type": "number",
            "source_unit": "h",
        }
    )
    baseline = load_configuration(explicit)
    hass = Mock()
    hass.states.get.return_value = None
    registry = Mock()
    registry.async_get.return_value = None
    hass.data = {"entity_registry": registry}
    data = {
        "logical_input": "derived_runtime",
        "unit": "h",
        "data_type": "number",
        "measurement_scope": SCOPE,
        "priority": 1,
        "freshness": 40,
        "recovery": 1,
        "verified": True,
    }
    mapped = map_registered_input(
        hass, baseline.to_dict(), "ede_input.runtime", data, existing_only=False
    )
    config = load_configuration(mapped, previous=baseline)
    assert config.logical_inputs[-1].measurement_semantics == "battery_runtime_to_reserve"
    assert config.source_mappings[-1].physical_source_id == CALC
    assert config.source_mappings[:2] == baseline.source_mappings
    assert config.registered_references[-1] == "ede_input.runtime"
    broken = baseline.to_dict()
    broken["calculated_inputs"] = []
    with pytest.raises(ConfigurationError, match="invalid calculation registration"):
        load_configuration(broken)
