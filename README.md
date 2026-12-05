# Environmental Decision Engine

Environmental Decision Engine (EDE) is a local-first, deterministic platform for
normalising environmental observations and explaining desired operating states in Home
Assistant. Energy is the first domain; the architecture is intentionally extensible to
thermal comfort, occupancy, weather, air quality, water, and other household systems.

## Current status

Milestone D0 brings the portable source manager and system assurance into Home Assistant.
Version `0.1.0-alpha.2` installs empty and offers native read-only sensors, source mappings,
reliability history, incidents, redacted diagnostics and isolated fault simulation. Add EDE from
**Settings → Devices & services**, then use the admin-only **EDE** sidebar panel to review an
input and add a primary or fallback source without editing JSON.

**Resolved Input Entities** publish one entity per enabled logical input. The Health
Monitor and Incident Manager measure reliability and redundancy and publish local
`ede_incident` events. Namespaces and the `ede_source` attribute identify the owner of each
entity. See the [standalone temperature example](examples/resolved-inputs.synthetic.json).
Eligible instantaneous temperature outputs publish Home Assistant's temperature device class
and measurement state class so Recorder can generate long-term statistics. Unknown,
incompatible and accumulated inputs are not inferred.

EDE is observation-only during the initial release programme:

- no production command dispatcher is present;
- no household entity IDs, credentials, or private network data are included;
- synthetic examples are inert and cannot control devices;
- no production Home Assistant access is required for development or tests.

External Home Assistant automations can independently act on EDE states. Use observation-only
dashboards and test consumers during the household pilot.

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
# In an isolated environment containing Home Assistant Core and the dev tools
python -m mypy --follow-imports=silent
```

The dependency-free portable engine lives under `custom_components/ede/core/`. The native
adapter, schemas, translations and frontend live beside it within the installed integration.

## Distribution and licensing

The GitHub repository is `Marc-dApice/environmental-decision-engine`. Managed installations
on Core 2026.12 use Home Assistant's built-in Marketplace. See [installation](INSTALLATION.md),
[rollback](ROLLBACK.md), [release notes](RELEASE_NOTES.md) and
[Apache-2.0 licensing](docs/LICENSE_OPTIONS.md). GitHub publication, managed download and household
installation each have separate gates.

