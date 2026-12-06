# Testing and evidence

Tests are derived from public contracts and failure modes. A green unit suite proves portable
code paths only; it does not prove Home Assistant lifecycle, UI/editor behaviour, HACS inclusion,
live providers, household suitability, physical commands, or measured savings.

## Local checks

Run from the repository root in the Python 3.14.2 environment:

```powershell
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
# Run using the isolated interpreter with HA and mypy installed.
python -m mypy --follow-imports=silent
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
coverage over the portable core and pure descriptor modules. The
JSON Schema dev dependency compares both examples and their canonical exports with Draft 2020-12.
See [Milestone B traceability](MILESTONES.md#milestone-b--source-management-and-resolved-input-entities).

Milestone C uses a deterministic clock, synthetic sources, temporary SQLite files, a simulated
notification sink and redaction canaries. The JSON Schema suite validates generated incidents,
generated diagnostics and the documented diagnostic fixture. The milestone register lists tests
by requirement. The local security checks include a dependency audit, credential-pattern scan,
and verification that redaction canaries never reach exported diagnostics or their stored records.
The Windows test environment uses `tzdata` for portable IANA timezone fixtures.

## Isolated D0 acceptance

In a separate Python 3.14.2+ environment install `homeassistant==2026.12.0`,
`home-assistant-frontend==20261125.4` and `playwright==1.65.3`. Install Chromium with
`python -m playwright install chromium`. Build with `python scripts/build_release.py`;
run `python scripts/accept_ha.py dist/releases/v0.1.0-alpha.2/ede.zip --browser`. The harness extracts the actual
distribution into a fresh Core configuration directory. It enables the required Core
components, uses synthetic state and accounts, and denies non-loopback requests. Python
screens lifecycle and state evidence; Chromium verifies rendered panel behaviour.

Run `python scripts/accept_upgrade.py <released-alpha.1-ede.zip> <candidate-ede.zip>
--unpatched-alpha2-package <initial-alpha.2-ede.zip>` to exercise both direct alpha.1 migration
and an entry already advanced to initial alpha.2 minor version 2. The fixture uses the exact
legacy `custom.external_temprature` logical input and resolved entity ID, seeds Recorder history,
and loads each package in a separate interpreter. It checks preserved identity, mappings,
priorities and history, then queues Recorder's native statistics compiler and requires short-term
and hourly temperature rows. Omit the optional package to run only the direct alpha.1 path.

The alpha.2 browser path also creates the integration through Devices & Services, follows the
sidebar workflow, adds a fallback to the same input, previews and saves it, and selects the
resolved entity in the visual automation trigger editor. Remote CI, actual Marketplace download,
household use and in-place rollback remain separate gates. See [D0 handover](D0_HANDOVER.md).

