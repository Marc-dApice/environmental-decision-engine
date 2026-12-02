"""Repository and package boundary tests."""

import json
from pathlib import Path
from typing import cast

from scripts.check_core_boundary import main as check_core_boundary

ROOT = Path(__file__).resolve().parents[2]


def test_portable_core_has_no_home_assistant_imports() -> None:
    assert check_core_boundary() == 0


def test_manifest_and_hacs_baselines_are_consistent() -> None:
    manifest = cast(
        dict[str, object],
        json.loads(
            (ROOT / "custom_components" / "ede" / "manifest.json").read_text(encoding="utf-8")
        ),
    )
    hacs = cast(dict[str, object], json.loads((ROOT / "hacs.json").read_text(encoding="utf-8")))
    assert manifest["domain"] == "ede"
    assert manifest["version"] == "0.1.0-alpha.1"
    assert manifest["requirements"] == []
    assert manifest["config_flow"] is False
    assert hacs["homeassistant"] == "2026.11.3"
