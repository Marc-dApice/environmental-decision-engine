# Project status and continuation record

Last updated: 2026-12-02 (Australia/Sydney)

## Current increment

Milestone A is implemented and locally verified on branch `codex/milestone-a-foundation` in:

`<EDE workspace>`

Foundation implementation commit: `af0408744276f84a01078b84c032b10c6745795d`. The repository
had no configured author identity, so the local commit uses `Codex <codex@local.invalid>`; amend
to the owner's preferred verified identity before any approved remote push if required.

The supplied workspace was an empty, already-initialised Git repository. The preferred alternate
path `<local path removed>` did not exist, so development stayed
in the supplied workspace instead of creating a disconnected duplicate.

No production Home Assistant, household discovery, provider credential, EVChargo Connect source,
automation, Node-RED flow, physical device, or remote repository was accessed or changed.

## Canonical standards

Repository: `Marc-dApice/home-assistant-development-skill`

- Default branch resolved live: `main`
- Standards revision: `5faed7071591717ad4d2f2be0f66c9c3aeb7682b`
- Previous reviewed revision comparison: unchanged
- Entrypoint: `skills/home-assistant-development/SKILL.md`
- Applied routes from the same revision: `capabilities.md`, `integrations.md`, `entities.md`,
  `security.md`, `quality-testing.md`, `distribution-release.md`, and `frontend.md`

Applied standards include portable provider/core separation, supported asynchronous lifecycle for
the future adapter, stable IDs and categorical semantics, unavailable-not-zero handling, strict
trust boundaries, contract-derived tests, isolated-HA/editor evidence requirements, HACS layout,
pinned/least-privilege CI, semantic compatibility, accessible future UI, and evidence-labelled
handover.

## Implemented

- Product/domain/version and repository/HACS skeleton without a licence or remote write.
- Portable core version register and explicit Home Assistant import boundary.
- Typed logical-input, source-mapping, numeric-bound, observation, quality, provenance,
  missing-data, update-evidence, and source-selection contracts.
- Explicit separation of available, unknown, and unavailable values; aware timestamps and
  consumer-specific freshness.
- Strict configuration v1 parser, immutable nested settings, JSON Schema, round-trip export,
  semantic-verification gate, cross-reference checks, duplicate detection, and direct EDE
  feedback rejection.
- Domain extension protocol and deterministic registry.
- Inert synthetic energy observation mapping; no rules and no device actions.
- Architecture decisions, public-contract register, milestone register, threat model, version
  baseline, HACS assessment, testing guide, install warning, and licence choices.
- Read-only/pinned CI and Dependabot definitions.

## Local validation evidence

Environment:

- Windows development host
- Python `3.14.2`
- target Home Assistant Core `2026.11.3` (selected baseline only; not installed in this increment)
- Ruff `0.14.8`, mypy `1.18.2`, pytest `9.0.1`, pytest-cov `7.0.0`, build `1.3.0`

Results:

| Command | Result |
| --- | --- |
| `python -m ruff format --check .` | Passed; 19 Python files formatted |
| `python -m ruff check .` | Passed |
| `python -m mypy` | Passed; 17 source files checked |
| `python -m pytest` | Passed; 55 tests, 90.17% branch coverage |
| `python scripts/check_core_boundary.py` | Passed; 11 core Python files, no HA imports |
| `python -m build` | Passed; sdist and wheel created locally |

The build outputs are ignored development artifacts, not a manually installable EDE release.
Remote CI, dependency audit, secret scan, JSON Schema tool validation, Home Assistant runtime,
HACS/Marketplace validation, browser/accessibility tests, and physical behaviour remain unverified.

## Repository and collision checks

- Connected GitHub read for `Marc-dApice/environmental-decision-engine`: 404/not resolvable. This
  means it was not accessible through the connected scope; it is not proof that no inaccessible
  private repository exists.
- Home Assistant Core tag `2026.11.3` had no `homeassistant/components/ede` path.
- Authenticated public GitHub code search returned zero exact `ede` integration manifests.
- The planned repository was absent from the current HACS default integration list.
- No remote repository was created, and no push/release/visibility operation occurred.

## Unimplemented requirements

Milestones B–G remain. In particular: source selection/failover/recovery, reliability persistence,
incidents/notifications, diagnostics, typed rules/constraints/arbitration, overrides, energy
decisions, simulation/replay, Home Assistant config entries/flows/entities/events/storage,
dashboard/editor, brand assets, isolated HA acceptance, release ZIP/checksum, upgrade/rollback,
security scans, licence selection, and owner-approved remote operations.

## Recommended next increment

Implement Milestone B entirely in the portable core:

1. logical input registry and source health/eligibility model;
2. type/unit/categorical normalisation with provenance-preserving validation;
3. consumer-specific selection, deterministic precedence, all-sources-unavailable behaviour, and
   shared-upstream/conflict signals;
4. debounced failover and recovery state machine with no command ownership semantics;
5. provider-replacement equivalence checks and dependency graph cycle detection; and
6. synthetic tests for primary failure, fallback, recovery, intermittent faults, freshness by
   consumer, contradictions, and provider replacement without rule changes.

Do not begin Home Assistant installation, household discovery, physical execution, licence
application, public visibility, or remote push without the applicable later gate.

