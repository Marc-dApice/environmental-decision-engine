# Environmental Decision Engine

Environmental Decision Engine (EDE) is a local-first, deterministic platform for
normalising environmental observations and explaining desired operating states in Home
Assistant. Energy is the first domain; the architecture is intentionally extensible to
thermal comfort, occupancy, weather, air quality, water, and other household systems.

## Current status

This repository has reached **pre-alpha Milestone C**. The portable source manager selects
eligible sources, fails over on expiry or failure, and restores preferred sources after fresh
evidence. Configuration and publication planning are available for synthetic testing.

**Resolved Input Entities** will give dashboards, scripts and automations one read-only native
entity per logical input, with a stable identity across provider changes. An input can use this
capability without decision rules or an active decision domain. Milestone B implements the
source manager and entity descriptors. The Health Monitor and Incident Manager add reliability,
redundancy history, local incident events and redacted diagnostics. Component prefixes and
`ede_source` distinguish observed inputs, future decisions and assurance metrics. Home Assistant entity registration is scheduled for
Milestone E. See the [standalone temperature example](examples/resolved-inputs.synthetic.json).

EDE is observation-only during the initial release programme:

- no production command dispatcher is present;
- no household entity IDs, credentials, or private network data are included;
- synthetic examples are inert and cannot control devices;
- no production Home Assistant access is required for development or tests.

See [project status](docs/PROJECT_STATUS.md), [system assurance](docs/SYSTEM_ASSURANCE.md),
[architecture](docs/ARCHITECTURE.md), and [supported versions](docs/SUPPORTED_VERSIONS.md).

## Development

The development baseline is Python 3.14.2 with Home Assistant Core 2026.12.0 as the primary
acceptance target and 2026.11.3 as secondary. On
Windows, create the isolated environment with the Python launcher:

```powershell
py -V:Astral/CPython3.14.2 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "pip==26.3"
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy
```

The portable engine lives under `custom_components/ede/core/` and must never import
Home Assistant. The native adapter will live beside it under `custom_components/ede/`.

## Distribution and licensing

The planned repository is `Marc-dApice/environmental-decision-engine`, initially private.
No remote repository has been created or written by this foundation increment. No public
software licence has been selected; redistribution is not authorised until the owner chooses
a licence. See [licence options](docs/LICENSE_OPTIONS.md).

