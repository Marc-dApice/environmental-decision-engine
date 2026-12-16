# Milestone and acceptance register

Status terms: **not started**, **in progress**, **locally verified**, **isolated-HA verified**,
**owner accepted**, and **release ready**. A later status requires evidence for that layer.

## EDE version visibility

| Acceptance item | Evidence / remaining boundary |
| --- | --- |
| Installed release and per-component versions | Packaged panel header; mobile browser acceptance checks the loaded manifest and all three component values. |
| Independent component tracking | Unit tests cover independent bumps and missing package metadata. |
| Release | Unreleased; does not change Marketplace metadata or the existing alpha.4 package. |

## EDE decision trace

| Acceptance item | Evidence / remaining boundary |
| --- | --- |
| Output, mapping and registered input graph | Node fixtures cover selection and missing evidence. Mocked Chromium checks desktop and mobile rendering, output selection and failover highlighting; the packaged panel also passed the installed loopback-only Home Assistant Core 2026.12.0 Chromium harness at both widths. |
| Actual rule and calculated-input lineage | Requires the typed rule snapshot and calculated-input lineage contracts. |
| Release | Independent next-release work; not part of alpha.6. |

## Milestone A — Foundation

Status: **locally verified; owner acceptance pending**

| Acceptance item | Status | Evidence / remaining boundary |
| --- | --- | --- |
| Repository structure | Locally verified | One `custom_components/ede/` directory; package build test |
| Architecture decisions | Implemented | ADRs 0001–0003 and `docs/ARCHITECTURE.md` |
| Typed contracts | Locally verified | Observation, input, source mapping, domain registry tests |
| Configuration schema | Locally verified foundation | v1 input/mapping contract; rules intentionally reserved |
| Observation model | Locally verified | Unknown/unavailable/zero/false/freshness tests |
| Domain extension interface | Locally verified | Protocol and deterministic registry tests |
| Test harness | Locally verified | Python 3.14.2, Ruff, strict mypy, pytest/coverage, build |
| Canonical standards | Verified current | SHA recorded in `PROJECT_STATUS.md` |
| HA compatibility | Source review | Core 2026.12.0 primary and 2026.11.3 secondary, isolated HA pending |

Milestone A does not claim a working config flow, loaded integration, entity, source manager,
decision engine, dashboard, release artifact, or HACS/Marketplace acceptance.

## Milestone B — Source management and Resolved Input Entities

Status: **locally verified** using synthetic inputs and metadata descriptors.

| Requirement | Acceptance evidence |
| --- | --- |
| Single, multiple and standalone inputs with no active rules or decision domain | Source management and publication tests |
| Deterministic precedence, silent expiry, equivalent-value fallback and restored primary | Explicit-clock source scenarios |
| Recovery hysteresis, all unavailable, cache/replay handling and validity | Failure, restart and unchanged-report scenarios |
| Numeric/temperature and categorical normalisation, boolean and unknown handling | Normalisation and descriptor scenarios |
| Consumer age, suitability, quality and confidence | Concurrent publication and rule profile tests |
| Conflicts and shared dependencies | Precedence/withhold and independent fallback tests |
| Provider replacement and unsafe changes | Previous revision and retained signature tests |
| Read-only types, native enum descriptors, optional publication and stable identity | Synthetic descriptor/projection contract tests |
| Backward-compatible v1 configuration | Default/import/export tests and JSON Schema meta-validation |
| Known direct and indirect cycles | Configured and renamed alias graph tests |
| Counter replacement, failover, reset and boundary compatibility | Metadata guards and synthetic level scenarios |
| Portable core boundary | AST import check and all foundation regressions |

The monitoring subset of native publication, expiry, configuration and consumer verification
is now tracked under D0. Remaining consumer and decision-output acceptance stays in E–G.

## Milestone C — System assurance

Status: **locally verified** with deterministic clocks, synthetic observations and portable
SQLite. D0 brings forward native monitoring acceptance.

| Requirement | Test evidence |
| --- | --- |
| Prefixes, all six owners, explicit v1 overrides, identity preservation and collision rejection | `test_resolved_publication.py`, `test_assurance.py` |
| 33.3% example, duplicate/replayed/cached, unchanged, invalid, late and jittered observations | `test_reliability.py`, `test_assurance.py` |
| Poll results vs nominal slots, scheduled backoff, cadence changes, counter resets and event-driven sources | `test_reliability.py` |
| Partial coverage, planned/silent interruptions, local DST and weighted Today/30d/90d summaries | `test_reliability.py`, `test_assurance.py` |
| Independent source and group health, failover/recovery, selected availability, shared/independent backups, provider replacement | `test_assurance.py`, `test_source_management.py` |
| Incident opening, updates, acknowledgement, escalation, maintenance, correlation, restart, outbox retry and closure | `test_incident_history.py`, `test_assurance.py` |
| Missing, malformed and contradictory evidence, rule context, secret canaries and redacted exports | `test_assurance.py`, `test_diagnostic.py`, `test_resolved_publication.py` |
| SQLite migration, rollback, corrupt storage, backup, retention and bounded growth | `test_incident_history.py`, `test_assurance.py` |
| Config v1, notification and diagnostic schema conformance | `test_repository_contracts.py`, `test_diagnostic.py` |
| Static comparison of HA releases | [Compatibility review](SUPPORTED_VERSIONS.md) |

## Milestone D0 — Installable HACS monitoring pilot

Status: **in progress**. `v0.1.0-alpha.1` established the released upgrade baseline. The
`v0.1.0-alpha.2` candidate adds discoverable setup, a same-input fallback workflow and eligible
temperature statistics. Working-package Core 2026.12.0 acceptance covers rendered onboarding,
source ordering, fallback preview/save, state selection, expiry, failover, restoration,
all-unavailable behaviour, restart and alpha.1 identity/history migration. A corrective minor-v3
migration also covers the preserved `custom.external_temprature` contract from both released
alpha.1 and the initial minor-v2 alpha.2 build without changing entity identity or history. Exact committed
package, review-branch, sandbox and Marketplace gates remain distinct. See the
[D0 handover](D0_HANDOVER.md).

Local implementation, exact-package isolated Home Assistant acceptance, approved GitHub
prerelease publication and actual managed installation each require separate evidence. On
Core 2026.12.0 the built-in Marketplace is the HACS-managed installation interface.

## Milestone P1 — Household monitoring and source failover trials

Status: **not started**. Owner-operated setup, observation-only dashboard, simulated failures,
restart and upgrade continuity. Actual source outages require separate approval for the
specified source, duration and restoration procedure.

## Milestone D — Rule Manager and decision engine

Status: **initial typed shadow slice locally verified; remaining acceptance not started**

Planned acceptance: safe typed rules, constraints, priorities, arbitration, overrides, energy
domain, expected incremental demand, attribution protection, immutable explanations, expiry,
simulation, and replay.

## Milestone E — Remaining Home Assistant integration

Status: **not started**

Planned acceptance: setup with no sources, config flows, state observation, storage/migrations,
entities/events/diagnostics, reload/unload cleanup, actual enum metadata, and enforced shadow mode
in isolated Home Assistant 2026.12.0 and, where practical, 2026.11.3. Exercise multiple instances, registry renames and retained
identities after opt-out/removal/re-creation. Verify restore-state rejection, filtered unchanged
state reports, exact expiry scheduling and timer cleanup. Confirm platform metadata through the
actual Home Assistant state machine.
Run the SQLite worker and storage lifecycle outside the HA event loop, wire expiry and heartbeat
coverage, publish the local `ede_incident` event, and test notification only with an isolated sink.

## Milestone F — Remaining configuration and status interfaces

Status: **not started**

Planned acceptance: onboarding and configuration flows, rule preview/editor, responsive accessible
status dashboard, reliability/incidents/diagnostics/simulation, import/export, and rollback. Any
custom panel requires a separate packaging and security decision. Add visual publication controls,
generated entity previews and copy-entity-ID against the actual registry.
Include component-name searches and the Copy diagnostic for AI review feature with local-only export.

## Milestone G — Release readiness

Status: **not started**

Planned acceptance: exact-artifact isolated install/upgrade/rollback, HACS/Marketplace validation,
docs and brand, security/dependency/secret checks, reproducible ZIP and checksum, observed CI,
owner-selected OSI licence, and owner approval before private remote push or release.
Test isolated dashboards, automation editor options and triggers (including equal-value source
switches), Recorder write behaviour, long-term statistics and Energy selectors. Test mixed
baselines, replaced sources and resettable/session counters through Recorder.

## Milestone P2 — Household decision shadow-mode trials

Status: **not started**. Validate recommendations against owner observations with external
consumers configured for shadow mode.

## Future — Interoperability and physical execution

EVChargo Connect interoperability and any physical execution require separate owner authority.

## Registered source bindings (in development)

- [x] Opt-in input registry, strict references, and tested legacy conversion.
- [x] Separate Inputs and Input mappings workflows; persistent registered references.
- [ ] Verify the published Marketplace upgrade and rollback on the household sandbox.
