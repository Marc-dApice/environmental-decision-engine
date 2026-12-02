"""Fail when the portable core imports Home Assistant modules."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "custom_components" / "ede" / "core"


def main() -> int:
    """Inspect imports without executing project code."""
    violations: list[str] = []
    for path in sorted(CORE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                modules.append(node.module)
            for module in modules:
                if module == "homeassistant" or module.startswith("homeassistant."):
                    violations.append(
                        f"{path.relative_to(ROOT)}:{getattr(node, 'lineno', 0)}: {module}"
                    )
    if violations:
        print("Portable core boundary violations:")
        print("\n".join(violations))
        return 1
    print(f"Portable core boundary OK: {len(list(CORE.rglob('*.py')))} Python files checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
