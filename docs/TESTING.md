# Testing and evidence

Tests are derived from public contracts and failure modes. A green unit suite proves portable
code paths only; it does not prove Home Assistant lifecycle, UI/editor behaviour, HACS inclusion,
live providers, household suitability, physical commands, or measured savings.

## Local foundation checks

Run from the repository root in the Python 3.14.2 environment:

```powershell
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe scripts\check_core_boundary.py
.\.venv\Scripts\python.exe -m build
```

The test suite currently covers zero/false vs unknown/unavailable, aware timestamps,
consumer-specific freshness, validity expiry, typed numeric/categorical contracts, immutable
JSON, empty installation configuration, strict schema/version handling, semantic-equivalence
gating, direct EDE feedback rejection, duplicate references, round-trip export, domain registry,
manifest baseline, and portable-core dependency direction.

## Deferred evidence layers

- JSON Schema validator agreement and migration tests.
- Source failover/recovery and reliability maths.
- Incident, diagnostic, decision, energy, override, and simulation tests.
- Isolated Home Assistant setup/config-flow/reload/unload/entity/storage tests.
- Actual automation-editor enum options.
- Responsive/accessibility browser tests.
- HACS/Marketplace validation and exact ZIP installation/upgrade/rollback.
- Dependency audit, secret scan, and observed remote CI.

