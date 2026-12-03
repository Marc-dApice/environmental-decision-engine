# Milestone and acceptance register

Status terms: **not started**, **in progress**, **locally verified**, **isolated-HA verified**,
**owner accepted**, and **release ready**. A later status requires evidence for that layer.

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
| HA compatibility | Baseline selected only | HA 2026.11.3; isolated HA not yet installed/tested |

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

Live entity registration, registry renames and scheduled expiry are Milestone E acceptance.
Publication controls, preview and copy-entity-ID are Milestone F acceptance. Dashboard,
automation editor, Recorder, statistics and Energy dashboard evidence are Milestone G acceptance.

## Milestone C — System assurance

Status: **not started**

Planned acceptance: evidence-labelled reliability for Today/30/90 days, bounded persistence,
monitoring interruptions, universal incidents/notifications, correlation/deduplication,
unexpected-input diagnostics, redacted human/machine exports, and Copy diagnostic payload.

## Milestone D — Decision engine

Status: **not started**

Planned acceptance: safe typed rules, constraints, priorities, arbitration, overrides, energy
domain, expected incremental demand, attribution protection, immutable explanations, expiry,
simulation, and replay.

## Milestone E — Home Assistant integration

Status: **not started**

Planned acceptance: setup with no sources, config flows, state observation, storage/migrations,
entities/events/diagnostics, reload/unload cleanup, actual enum metadata, and enforced shadow mode
in isolated Home Assistant 2026.11.3. Exercise multiple instances, registry renames and retained
identities after opt-out/removal/re-creation. Verify restore-state rejection, filtered unchanged
state reports, exact expiry scheduling and timer cleanup. Confirm platform metadata through the
actual Home Assistant state machine.

## Milestone F — User interface

Status: **not started**

Planned acceptance: onboarding and configuration flows, rule preview/editor, responsive accessible
status dashboard, reliability/incidents/diagnostics/simulation, import/export, and rollback. Any
custom panel requires a separate packaging and security decision. Add visual publication controls,
generated entity previews and copy-entity-ID against the actual registry.

## Milestone G — Release readiness

Status: **not started**

Planned acceptance: exact-artifact isolated install/upgrade/rollback, HACS/Marketplace validation,
docs and brand, security/dependency/secret checks, reproducible ZIP and checksum, observed CI,
owner-selected OSI licence, and owner approval before private remote push or release.
Test isolated dashboards, automation editor options and triggers (including equal-value source
switches), Recorder write behaviour, long-term statistics and Energy selectors. Test mixed
baselines, replaced sources and resettable/session counters through Recorder.

