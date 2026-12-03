# Testing and evidence

Tests are derived from public contracts and failure modes. A green unit suite proves portable
code paths only; it does not prove Home Assistant lifecycle, UI/editor behaviour, HACS inclusion,
live providers, household suitability, physical commands, or measured savings.

## Local checks

Run from the repository root in the Python 3.14.2 environment:

```powershell
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe scripts\check_core_boundary.py
.\.venv\Scripts\python.exe -m build
.\.venv\Scripts\python.exe -m pip check
```

The test suite currently covers zero/false vs unknown/unavailable, aware timestamps,
consumer-specific freshness, validity expiry, typed numeric/categorical contracts, immutable
JSON, empty installation configuration, strict schema/version handling, semantic-equivalence
gating, direct EDE feedback rejection, duplicate references, round-trip export, domain registry,
manifest baseline, and portable-core dependency direction.

Milestone B adds synthetic-clock source and publication scenarios. Pytest measures branch-aware
coverage over the integration Python package, including the pure descriptor module. The
JSON Schema dev dependency compares both examples and their canonical exports with Draft 2020-12.
See [Milestone B traceability](MILESTONES.md#milestone-b--source-management-and-resolved-input-entities).

Milestone C uses a deterministic clock, synthetic sources, temporary SQLite files, a simulated
notification sink and redaction canaries. The JSON Schema suite validates generated incidents,
generated diagnostics and the documented diagnostic fixture. The milestone register lists tests
by requirement. The local security checks include a dependency audit, credential-pattern scan,
and verification that redaction canaries never reach exported diagnostics or their stored records.
The Windows test environment uses `tzdata` for portable IANA timezone fixtures.

## Deferred evidence layers

- Future schema/storage migrations.
- Home Assistant binding for reliability history, storage lifecycle and notifications.
- Incident, diagnostic, decision, energy, override, and simulation tests.
- Isolated Home Assistant setup/config-flow/reload/unload/entity/storage tests.
- Native entity registration and actual automation-editor enum options.
- Recorder write behaviour, statistics eligibility and Energy dashboard selection.
- Responsive/accessibility browser tests.
- HACS/Marketplace validation and exact ZIP installation/upgrade/rollback.
- Dependency audit, secret scan, and observed remote CI.

