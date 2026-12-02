"""Immutable JSON trust-boundary tests."""

from math import inf

import pytest

from custom_components.ede.core.errors import ConfigurationError
from custom_components.ede.core.json_value import (
    FrozenJsonArray,
    FrozenJsonObject,
    freeze_json,
    thaw_json,
)


def test_nested_json_is_frozen_deterministically_and_thaws() -> None:
    frozen = freeze_json({"z": [1, True, None], "a": {"name": "synthetic"}})
    assert isinstance(frozen, FrozenJsonObject)
    assert [key for key, _value in frozen.values] == ["a", "z"]
    nested = frozen.values[1][1]
    assert isinstance(nested, FrozenJsonArray)
    assert thaw_json(frozen) == {
        "a": {"name": "synthetic"},
        "z": [1, True, None],
    }


def test_json_rejects_non_finite_numbers_and_non_string_keys() -> None:
    with pytest.raises(ConfigurationError, match="finite"):
        freeze_json(inf)
    with pytest.raises(ConfigurationError, match="keys must be strings"):
        freeze_json({1: "invalid"})
