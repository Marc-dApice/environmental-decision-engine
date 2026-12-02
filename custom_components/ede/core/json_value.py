"""Immutable JSON-compatible values used at configuration trust boundaries."""

from dataclasses import dataclass
from math import isfinite

from .errors import ConfigurationError

type JsonScalar = None | bool | int | float | str
type FrozenJson = JsonScalar | FrozenJsonArray | FrozenJsonObject


@dataclass(frozen=True, slots=True)
class FrozenJsonArray:
    """Immutable JSON array."""

    values: tuple[FrozenJson, ...]


@dataclass(frozen=True, slots=True)
class FrozenJsonObject:
    """Immutable JSON object with deterministic key order."""

    values: tuple[tuple[str, FrozenJson], ...]


def freeze_json(value: object, *, path: str = "$") -> FrozenJson:
    """Validate and freeze an untrusted JSON-shaped value."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ConfigurationError(path, "JSON numbers must be finite")
        return value
    if isinstance(value, list):
        return FrozenJsonArray(
            tuple(freeze_json(item, path=f"{path}[{index}]") for index, item in enumerate(value))
        )
    if isinstance(value, dict):
        frozen_items: list[tuple[str, FrozenJson]] = []
        for key in sorted(value):
            if not isinstance(key, str):
                raise ConfigurationError(path, "JSON object keys must be strings")
            frozen_items.append((key, freeze_json(value[key], path=f"{path}.{key}")))
        return FrozenJsonObject(tuple(frozen_items))
    raise ConfigurationError(path, "value must be JSON-compatible")


def thaw_json(value: FrozenJson) -> JsonScalar | list[object] | dict[str, object]:
    """Convert an immutable JSON value to ordinary serializable containers."""
    if isinstance(value, FrozenJsonArray):
        return [thaw_json(item) for item in value.values]
    if isinstance(value, FrozenJsonObject):
        return {key: thaw_json(item) for key, item in value.values}
    return value
