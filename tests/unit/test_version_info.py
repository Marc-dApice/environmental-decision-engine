"""Dashboard metadata follows the installed manifest, not a fixed release."""

import pytest

from custom_components.ede import version_info


def test_release_version_comes_from_loaded_manifest() -> None:
    assert version_info.dashboard_versions("3.2.1-rc.1") == {
        "release": "3.2.1-rc.1",
        "integration_layer": version_info.INTEGRATION_LAYER_VERSION,
        "mapping_layer": version_info.MAPPING_LAYER_VERSION,
        "fault_simulator": version_info.FAULT_SIMULATOR_VERSION,
    }


def test_component_can_advance_without_changing_others(monkeypatch: pytest.MonkeyPatch) -> None:
    before = version_info.dashboard_versions("3.2.1")
    monkeypatch.setattr(version_info, "MAPPING_LAYER_VERSION", "1.1.0")
    assert version_info.dashboard_versions("3.2.1") == {**before, "mapping_layer": "1.1.0"}


def test_unreported_manifest_version_is_not_fabricated() -> None:
    assert version_info.dashboard_versions(None)["release"] == ""
