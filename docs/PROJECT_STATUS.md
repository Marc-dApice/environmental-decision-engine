# Project status and continuation record

Last updated: 2026-12-03 (Australia/Sydney)

## Current increment

Milestone B is locally verified on branch `codex/milestone-b-source-management` in:

`<EDE workspace>`

The starting branch was `codex/milestone-a-foundation` at
`69959b9559b716d92c889a65764c99714ec3703b`. The tree was clean. The original 55 tests and
90.17% coverage reproduced under Python 3.14.2. There was no baseline divergence.
The foundation implementation remains at `af0408744276f84a01078b84c032b10c6745795d`.
The workspace has no configured Git author identity. The Milestone B commit uses the existing
local convention `Codex <codex@local.invalid>`. Prior author identities remain as committed.

The supplied workspace was an empty, already-initialised Git repository. The preferred alternate
path `<local path removed>` did not exist, so development stayed
in the supplied workspace instead of creating a disconnected duplicate.

Development used synthetic data throughout. The canonical standards and Home Assistant source
references were read remotely. Project commits and builds are local.

## Canonical standards

Repository: `Marc-dApice/home-assistant-development-skill`

- Default branch resolved live: `main`
- Standards revision: `5faed7071591717ad4d2f2be0f66c9c3aeb7682b`
- Previous reviewed revision comparison: unchanged
- Entrypoint: `skills/home-assistant-development/SKILL.md`
- Applied Milestone B routes from the same revision: `capabilities.md`, `integrations.md`,
  `entities.md`, `automation.md`, `security.md`, `quality-testing.md`, and `frontend.md`

Applied standards include core/adapter separation, stable registry identities, native enum
semantics, explicit unavailable state, preservation of source evidence, constrained diagnostics,
contract-driven tests and separate isolated HA/editor acceptance. Metadata was compared with
Home Assistant Core 2026.11.3 source and official entity, energy, Recorder and registry guidance.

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
- Milestone B adds one portable source manager with distinct rule and publication profiles,
  deterministic precedence, time-driven eligibility, failover, recovery, conflict policies and
  shared-upstream eligibility. It validates source units, measurement boundaries, categorical
  values, known cycles and compatible provider changes.
- The read-only publication descriptor and state projection use the shared resolved result.
  Core contract version 2 adds these types and stable selection codes. Config version 1 gains
  optional measurement, source and publication fields with a documented compatibility path.
- The standalone synthetic temperature example works with an empty decision configuration.
  Registry identity, incompatible changes and cumulative statistics were tested as pure contracts.

## Local validation evidence

Environment:

- Windows development host
- Python `3.14.2`
- target Home Assistant Core `2026.11.3` (selected baseline only; not installed in this increment)
- Ruff `0.14.8`, mypy `1.18.2`, pytest `9.0.1`, pytest-cov `7.0.0`, coverage `7.18.0`,
  build `1.3.0`, and jsonschema `4.26.0`

Results:

| Command | Result |
| --- | --- |
| `python -m pip install --disable-pip-version-check -e '.[dev]'` | Passed in the project venv |
| `python -m ruff format --check .` | Passed, 25 Python files |
| `python -m ruff check .` | Passed |
| `python -m mypy` | Passed, 24 source files |
| `python -m pytest` | Passed, 108 tests and 93.81% branch-aware coverage over the integration package |
| `python scripts/check_core_boundary.py` | Passed, 14 core files without HA imports |
| `python -m pip check` | Passed |
| `python -m build` | Passed, local Python sdist and wheel |
| `git diff --cached --check` | Passed |

The build outputs are ignored Python development artifacts. JSON Schema validation covers both
synthetic examples and canonical exports. Home Assistant runtime, real registry lifecycle,
automation editor, Recorder/statistics, browser accessibility, HACS, remote CI and physical
behaviour remain unverified. No release archive was prepared.

## Repository and collision checks

- Connected GitHub read for `Marc-dApice/environmental-decision-engine`: 404/not resolvable. This
  means it was not accessible through the connected scope; it is not proof that no inaccessible
  private repository exists.
- Home Assistant Core tag `2026.11.3` had no `homeassistant/components/ede` path.
- Authenticated public GitHub code search returned zero exact `ede` integration manifests.
- The planned repository was absent from the current HACS default integration list.
- No remote repository was created, and no push/release/visibility operation occurred.

## Unimplemented requirements

Milestones C–G remain. In particular: reliability persistence,
incidents/notifications, detailed diagnostics, typed rules/constraints/arbitration, overrides, energy
decisions, simulation/replay, Home Assistant config entries/flows/entities/events/storage,
dashboard/editor, brand assets, isolated HA acceptance, release ZIP/checksum, upgrade/rollback,
security scans, licence selection, and owner-approved remote operations.

## Recommended next increment

Milestone C can consume the source manager's per-source evidence and resolved transitions.
Implement evidence-labelled reliability windows, bounded persistence, incident correlation and
redacted diagnostic export. Use synthetic clock fixtures for missed and unchanged reports,
recovery streaks, gaps, and shared upstream outages. Preserve the portable package boundary.
Continue with isolated entity wiring in E, configuration UI in F, and consumer acceptance in G.

Do not begin Home Assistant installation, household discovery, physical execution, licence
application, public visibility, or remote push without the applicable later gate.

