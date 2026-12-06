"""Config-entry migration regressions for corrected alpha.2 packages."""

import asyncio
from copy import deepcopy
from typing import cast

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.ede.migration import async_migrate_entry
from tests.unit.test_compatibility import legacy_sandbox_document


class _Entry:
    def __init__(self, minor_version: int, *, version: int = 1) -> None:
        self.version = version
        self.minor_version = minor_version
        self.entry_id = "01M923AF7F54GCW3GE9P5H1S9B"
        document = legacy_sandbox_document()
        self.options: dict[str, object] = {
            "document": document,
            "previous": deepcopy(document),
            "publication_signatures": {},
        }


class _ConfigEntries:
    def async_update_entry(
        self,
        entry: _Entry,
        *,
        options: dict[str, object],
        minor_version: int,
    ) -> None:
        entry.options = options
        entry.minor_version = minor_version


class _Hass:
    def __init__(self) -> None:
        self.config_entries = _ConfigEntries()


@pytest.mark.parametrize("starting_minor", [1, 2])
def test_legacy_temperature_migrates_from_alpha1_and_initial_alpha2(
    starting_minor: int,
) -> None:
    entry = _Entry(starting_minor)
    hass = _Hass()

    assert asyncio.run(async_migrate_entry(cast(HomeAssistant, hass), cast(ConfigEntry, entry)))

    assert entry.minor_version == 3
    document = cast(dict[str, object], entry.options["document"])
    logical = cast(list[dict[str, object]], document["logical_inputs"])[0]
    assert logical["identifier"] == "custom.external_temprature"
    assert logical["measurement_kind"] == "instantaneous"
    assert logical["publication"] == {
        "device_class": "temperature",
        "state_class": "measurement",
    }
    mappings = cast(list[dict[str, object]], document["source_mappings"])
    assert mappings[0]["identifier"] == (
        "custom.external_temprature.sensor.entity_sandbox_temperature_primary"
    )
    signatures = cast(dict[str, object], entry.options["publication_signatures"])
    assert len(signatures) == 1
    assert next(iter(signatures)).endswith(":custom.external_temprature")

    unchanged = deepcopy(entry.options)
    assert asyncio.run(async_migrate_entry(cast(HomeAssistant, hass), cast(ConfigEntry, entry)))
    assert entry.minor_version == 3
    assert entry.options == unchanged


def test_unknown_major_version_is_not_migrated() -> None:
    entry = _Entry(0, version=2)
    before = deepcopy(entry.options)

    assert not asyncio.run(
        async_migrate_entry(cast(HomeAssistant, _Hass()), cast(ConfigEntry, entry))
    )
    assert entry.minor_version == 0
    assert entry.options == before
