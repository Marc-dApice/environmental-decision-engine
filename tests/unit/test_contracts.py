"""Contract tests derived from typed logical-input requirements."""

from datetime import timedelta
from math import inf

import pytest

from custom_components.ede.core.contracts import (
    DataType,
    LogicalInputContract,
    NumericBounds,
    SourceMapping,
    value_matches_data_type,
)
from custom_components.ede.core.errors import ContractError


def _numeric_contract(**overrides: object) -> LogicalInputContract:
    values: dict[str, object] = {
        "identifier": "energy.solar.power",
        "display_name": "Solar power",
        "domain": "energy",
        "data_type": DataType.NUMBER,
        "unit": "W",
        "measurement_semantics": "Instantaneous active generation power",
    }
    values.update(overrides)
    return LogicalInputContract(**values)  # type: ignore[arg-type]


def _source(**overrides: object) -> SourceMapping:
    values: dict[str, object] = {
        "identifier": "source.synthetic.primary",
        "logical_input_id": "energy.solar.power",
        "physical_source_id": "synthetic.solar_primary",
        "integration_domain": "input_number",
        "entity_id": "input_number.synthetic_solar_power",
        "data_type": DataType.NUMBER,
        "source_unit": "W",
        "measurement_boundary": "Synthetic generation boundary",
    }
    values.update(overrides)
    return SourceMapping(**values)  # type: ignore[arg-type]


def test_numeric_bounds_are_inclusive_and_reject_boolean() -> None:
    bounds = NumericBounds(minimum=0, maximum=10)
    assert bounds.contains(0)
    assert bounds.contains(10)
    assert not bounds.contains(-0.1)
    assert not bounds.contains(True)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"minimum": 2, "maximum": 1}, "cannot exceed"),
        ({"minimum": inf}, "must be finite"),
    ],
)
def test_invalid_numeric_bounds_are_rejected(kwargs: dict[str, float], message: str) -> None:
    with pytest.raises(ContractError, match=message):
        NumericBounds(**kwargs)


def test_logical_identifier_must_match_domain() -> None:
    with pytest.raises(ContractError, match="start with"):
        _numeric_contract(identifier="weather.solar.power")


def test_categorical_contract_requires_options() -> None:
    with pytest.raises(ContractError, match="require at least one"):
        LogicalInputContract(
            identifier="energy.mode",
            display_name="Mode",
            domain="energy",
            data_type=DataType.CATEGORICAL,
            measurement_semantics="Synthetic operating mode",
        )


def test_numeric_contract_rejects_categorical_options() -> None:
    with pytest.raises(ContractError, match="cannot define"):
        _numeric_contract(allowed_values=frozenset({"high"}))


def test_non_numeric_contract_rejects_bounds() -> None:
    with pytest.raises(ContractError, match="only valid"):
        LogicalInputContract(
            identifier="energy.mode",
            display_name="Mode",
            domain="energy",
            data_type=DataType.CATEGORICAL,
            measurement_semantics="Synthetic mode",
            allowed_values=frozenset({"normal"}),
            numeric_bounds=NumericBounds(minimum=0),
        )


@pytest.mark.parametrize(
    ("value", "data_type", "expected"),
    [
        (False, DataType.BOOLEAN, True),
        (0, DataType.BOOLEAN, False),
        (0, DataType.NUMBER, True),
        (False, DataType.NUMBER, False),
        ("normal", DataType.CATEGORICAL, True),
        (1, DataType.TEXT, False),
        (inf, DataType.NUMBER, False),
    ],
)
def test_value_type_matching(value: object, data_type: DataType, expected: bool) -> None:
    assert value_matches_data_type(value, data_type) is expected


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"priority": -1}, "negative"),
        ({"freshness": timedelta(0)}, "positive"),
        ({"conversion_multiplier": 0}, "non-zero"),
        ({"confidence": 1.1}, "between 0 and 1"),
        ({"recovery_observations": 0}, "at least one"),
        ({"entity_id": "not an entity"}, "entity_id"),
    ],
)
def test_invalid_source_mapping_is_rejected(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ContractError, match=message):
        _source(**overrides)
