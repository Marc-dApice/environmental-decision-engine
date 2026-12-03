# D0 monitoring pilot handover

Development starts from `6fbc3076bc49bc1b5093fd3dee14f0bd4adc8209` on
`codex/milestone-d0-monitoring-pilot`. The clean Milestone C checkout reproduced 149 tests and
94.43% portable branch coverage. The release builder identifies the exact committed artifact
source. The intended tag is `v0.1.0-alpha.1`.

The canonical standards were read at `5faed7071591717ad4d2f2be0f66c9c3aeb7682b` from
default branch `main`. Relevant references covered capabilities, integrations, entities,
automation, frontend, security, quality testing and distribution. [PR #2](https://github.com/Marc-dApice/home-assistant-development-skill/pull/2)
was open. The owner's managed-installation preference applies.

## Implemented and open

| Area | Implemented or evidenced locally | Remaining acceptance |
| --- | --- | --- |
| Native runtime | Empty entry, native quick-add form, config reload, sensor and binary sensor, scoped report listeners, registry binding and local events | Extended multiple-instance, registry and unload stress tests |
| Assurance | Silent expiry, equal-value fallback, distinct unchanged reports for recovery, separate request evidence and SQLite history | Sustained load, Recorder writes and long-term statistics |
| Configuration | Admin field editing, cached preview, private v1 backup, staged import, previous revision and retained publication semantics | Refined native attribute and priority editing, broader external dependency validation, concurrent activation tests |
| Incidents | Local `ede_incident` dispatch, persisted attempt evidence, optional HA persistent notifications and acknowledgement | Rendered notification receipt, external destinations and scheduled maintenance UI |
| Diagnostics | Native summary, redacted text/JSON, local copy control and unavailable rule context | Browser clipboard and native diagnostic download acceptance |
| Simulation | Separate in-memory monitor, exact mapping, bounded expiry, cancellation and audit | Isolated acceptance of every fault kind, event timing and restart scenario |
| Frontend | Packaged admin panel and rendered mobile workflow | Full desktop, dark theme, keyboard, native dashboard and automation editor acceptance |
| Distribution | Commit-sourced ZIPs, checksums, brand icon, metadata and staged CI | Observed remote CI, listing validation, actual Marketplace prerelease install, update and rollback |

The fixture uses Windows Python 3.14.2, Core 2026.12.0 and frontend 20261125.4 with
synthetic state and users. Core 2026.11.3 remains the secondary source-reviewed target.
Raspberry Pi 5, Supervisor 2026.11.0 and HA OS 18.5 are the intended household environment.

## Contracts and storage

- Entity IDs and user naming preferences are handled by the HA registry. The EDE unique
  ID uses the entry and logical input. `ede_source` identifies the owner and `active_source`
  identifies the selected physical source.
- Delivery counts distinct reports in expected service opportunities. Actual request
  success requires independent poll evidence. Coverage and logical availability have
  distinct denominators. See the [assurance methodology](SYSTEM_ASSURANCE.md).
- Entry options retain the previous revision and publication signatures. Physical histories
  use provider identity, while logical history persists across providers. SQLite lives under
  `.storage/ede_history`. See [rollback](../ROLLBACK.md) for stopped-Core backup and recovery.
- A crash between dispatch and durable acknowledgement can repeat a notification event.
  Consumers can deduplicate using `event_id`. The dispatcher records HA acceptance for
  the request. Human receipt remains separate.
- The private config export contains mapping identifiers. Redacted AI review exports instead
  include aliased references, a diagnostic ID, structured evidence and its limitations.
  See the [synthetic examples](../examples).

## Validation commands

The portable venv runs Ruff, pytest and the Python build. The isolated Core venv runs native
acceptance, mypy against Core types and its own dependency audit.

| Command | Scope |
| --- | --- |
| `python -m ruff format --check .` and `python -m ruff check .` | Formatting and lint |
| `python -m mypy --follow-imports=silent` | Strict application and test typing |
| `python -m pytest -q` | Portable branch coverage and synthetic schema contracts |
| `python scripts/check_core_boundary.py` | Portable dependency boundary |
| `node --check custom_components/ede/frontend/ede-panel.js` | JavaScript syntax |
| `python -m build`, `python -m pip check` and `python -m pip_audit --progress-spinner off` | Python build, dependencies and advisory audit |
| `gitleaks git --log-opts=--all --redact --no-banner .` | Reachable local history |
| `python scripts/build_release.py --output dist/d0` | Commit-sourced ZIPs and checksums |
| `python scripts/accept_ha.py dist/d0/ede.zip --browser` | Extracted package and rendered Chromium |

## Publication gates

Git transport and the GitHub API returned repository not found for
`Marc-dApice/environmental-decision-engine` with the current credentials. Existence behind
other private permissions remains unverified. This checkout has no remote. There were no
accessible issues, release assets or workflow logs to review.

Share only the approved branch and tag refs. Workspace capture refs are local. The project
contains owner attribution and the GitHub handle. MIT is the recommendation if permissive
reuse is desired. No licence has been selected. See [licence options](LICENSE_OPTIONS.md).

After outstanding local gates, obtain approval for the exact repository, public visibility
during retrieval, licence and push SHA. Review remote CI before prerelease publication.
Public downloads and forks can outlast a visibility change. Marketplace cannot retrieve
new artifacts while the repository is private. See the [owner pilot plan](../PILOT_TEST_PLAN.md).

The isolated and portable checks support a reusable standards example that separates
observation-delivery opportunities, telemetry requests and monitored coverage. The current
canonical material addresses evidence layers without giving that denominator example.
