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
| Assurance | Silent expiry, equal-value fallback, distinct unchanged reports for recovery, separate request evidence and SQLite history. Recorder stored both source provenances at the same value | Sustained load, long-term statistics, baseline Recorder activity and Energy eligibility |
| Configuration | Admin field editing, cached preview, private v1 backup, staged import, previous revision and retained publication semantics | Refined native attribute and priority editing, broader external dependency validation, concurrent activation tests |
| Incidents | Local `ede_incident` dispatch, persisted attempt evidence, HA persistent notification verified through its native API, and acknowledgement | Rendered notification receipt, external destinations and scheduled maintenance UI |
| Diagnostics | Native summary, redacted text/JSON, local copy control and unavailable rule context | Browser clipboard and native diagnostic download acceptance |
| Simulation | Separate in-memory monitor, exact mapping, bounded expiry, cancellation and audit | Isolated acceptance of every fault kind, event timing and restart scenario |
| Frontend | Packaged admin panel rendered at mobile and desktop widths. A native dashboard rendered the EDE Source Manager name | Dark theme, keyboard, picker search and automation editor acceptance |
| Distribution | Commit-sourced ZIPs, checksums, brand icon, metadata and staged CI | Observed remote CI, listing validation, actual Marketplace prerelease install, update and rollback |

The fixture uses Windows Python 3.14.2, Core 2026.12.0 and frontend 20261125.4 with
synthetic state and users. Core 2026.11.3 passed the secondary packaged runtime workflow.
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

| Command | Result |
| --- | --- |
| `python -m ruff format --check .` and `python -m ruff check .` | Passed, Ruff 0.14.8 |
| `python -m mypy --follow-imports=silent` | Passed, strict mypy 1.18.2 against the installed Core dependencies |
| `python -m pytest -q` | 151 passed, 94.39% branch-aware portable coverage. Pytest 9.0.3, pytest-cov 7.0.0, coverage 7.18.0 and jsonschema 4.26.0 |
| `python scripts/check_core_boundary.py` | Passed for 22 files |
| `node --check custom_components/ede/frontend/ede-panel.js` | Passed, Node 24.19.0 |
| `python -m build --outdir dist/d0-python` and `python -m pip check` | Wheel and sdist built with build 1.3.0. Both venvs passed dependency consistency |
| `python -m pip_audit --progress-spinner off` and `python -m pip_audit --path .venv/Lib/site-packages --progress-spinner off` | No known advisories after updating the Core test venv from pip 25.3 to 26.3. The advisory database skipped the unpublished EDE package |
| `gitleaks git --log-opts=--all --redact --no-banner .` and `gitleaks dir --max-archive-depth 1 --redact --no-banner dist/d0` | Gitleaks 8.30.1 reported no leaks in reachable history or release assets |
| `python scripts/build_release.py --output dist/d0` and the same command with `--output dist/d0-repeat` | Repeated ZIPs match. Each archive is re-opened and its members are matched to the committed tree |
| `python scripts/accept_ha.py dist/d0/ede.zip --browser` | Passed Core 2026.12.0 and Playwright 1.65.3 Chromium. The Windows test host logged a transient connection reset during browser navigation. Assertions passed |

The controlled primary delivered 1 of 3 expected opportunities. The backup kept the logical
input available after its initial reports. The history denominator includes a brief startup
interval while no reports were yet present. An isolated restart retained reliability and
diagnostics and withheld cached states. One short fixture occupied about 100 KiB of EDE
history. This is a fixture measurement. Sustained load and Raspberry Pi performance remain
open.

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
