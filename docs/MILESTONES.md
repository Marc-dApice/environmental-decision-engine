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

## Milestone B — Source management

Status: **not started**

Planned acceptance: logical registry, normalisation/validation, precedence, consumer-specific
eligibility, failover, debounced recovery, contradictions, shared upstream dependencies,
provider replacement without rule edits, and circular-dependency rejection beyond direct EDE
feedback.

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
in isolated Home Assistant 2026.11.3.

## Milestone F — User interface

Status: **not started**

Planned acceptance: onboarding and configuration flows, rule preview/editor, responsive accessible
status dashboard, reliability/incidents/diagnostics/simulation, import/export, and rollback. Any
custom panel requires a separate packaging and security decision.

## Milestone G — Release readiness

Status: **not started**

Planned acceptance: exact-artifact isolated install/upgrade/rollback, HACS/Marketplace validation,
docs and brand, security/dependency/secret checks, reproducible ZIP and checksum, observed CI,
owner-selected OSI licence, and owner approval before private remote push or release.

