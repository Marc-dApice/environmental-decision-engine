# Project status and continuation record

Last updated 2026-12-03 (Australia/Sydney).

## Milestone D0 monitoring pilot

Development continues on `codex/milestone-d0-monitoring-pilot` from clean Milestone C
`6fbc3076bc49bc1b5093fd3dee14f0bd4adc8209`. The baseline reproduced 149 tests and 94.43%
portable branch coverage. The canonical default `main` resolved to
`5faed7071591717ad4d2f2be0f66c9c3aeb7682b`. The capabilities, integrations, entities,
automation, frontend, security, quality-testing and distribution-release references were read
at that revision. PR #2 was open, so the user's explicit managed-installation requirements apply.

See the [D0 handover](D0_HANDOVER.md), [milestone gates](MILESTONES.md), [installation](../INSTALLATION.md)
and [owner pilot plan](../PILOT_TEST_PLAN.md). GitHub publication, managed download acceptance
and household deployment require separate evidence.

## Milestone C handover

Milestone C is locally verified on `codex/milestone-c-system-assurance` in
`<EDE workspace>`.
The starting branch `codex/milestone-b-source-management` was clean at
`f3c1172cfb41c6b21d8c6d8b197100f2b67d68f4`. Its Python 3.14.2 baseline reproduced
108 tests and 93.81% branch-aware coverage. The earlier foundation commits are
`af0408744276f84a01078b84c032b10c6745795d` and `69959b9559b716d92c889a65764c99714ec3703b`.
Local commits use the established `Codex <codex@local.invalid>` convention.

The canonical standards default branch `main` resolved live to
`5faed7071591717ad4d2f2be0f66c9c3aeb7682b`. The entry point and `capabilities`,
`integrations`, `entities`, `automation`, `frontend`, `security`, `quality-testing` and
`distribution-release` references were read from that revision. Applied standards preserve
entity and registry identity, keep the core portable, qualify evidence, redact diagnostics,
validate consumer contracts independently, and defer runtime acceptance and release claims.

Core **2026.12.0** is the primary target and **2026.11.3** is secondary. The frontend pins
are 20261125.4 and 20261028.8. Both Core tags require Python 3.14.2 or newer. The owner
supplied Supervisor 2026.11.0 and OS 18.5 as deployment context. The assessment used
official release notes and tagged source only. See [comparison and Milestone E follow-up]
(SUPPORTED_VERSIONS.md). Household deployment, provider access and release operations are
outside this increment.

## Implemented contracts

- Portable Core contract 3 with component-owned descriptors, stable `ede_source` and
  independent physical source provenance.
- Additive configuration v1 assurance settings, preserved Source Manager unique IDs and
  explicit name/ID overrides. Changed default creation suggestions use `ede_sm_`.
- Reliability for Today, 30 and 90 days, with distinct delivery, request and coverage
  evidence. Profile-specific physical and resolved availability, failover, restoration,
  utilisation and redundancy history.
- Synchronous SQLite history v2 with transactional migration, interruption boundaries,
  restart recovery, capacity/age pruning and explicit recovery backup.
- Persistent incident lifecycle, causal correlation and a local `ede_incident` v1 outbox.
- Redacted text and JSON diagnostics v1, synthetic rule context and optional Health
  Monitor and Incident Manager publication descriptors.

See [public contracts](PUBLIC_CONTRACTS.md), [assurance methodology](SYSTEM_ASSURANCE.md),
[configuration](CONFIGURATION_SCHEMA.md) and [acceptance traceability](MILESTONES.md).

## Validation

Windows Python 3.14.2. Ruff 0.14.8, mypy 1.18.2, pytest 9.0.3, pytest-cov 7.0.0,
coverage 7.18.0, jsonschema 4.26.0, tzdata 2026.6 and build 1.3.0.
Run the commands below from the repository root with the project venv Python.

| Command | Result |
| --- | --- |
| `python -m pip install --disable-pip-version-check 'pip==26.3'` | Passed |
| `python -m pip install --disable-pip-version-check -e '.[dev]'` | Passed |
| `python -m ruff format --check .` | Passed, 38 files |
| `python -m ruff check .` | Passed |
| `python -m mypy` | Passed, 37 source files |
| `python scripts/check_core_boundary.py` | Passed, 22 portable core files |
| `python -m pytest` | Passed, 149 tests at 94.43% branch-aware coverage. Includes configuration, notification and diagnostic schema validation |
| `python -m pip check` | Passed |
| `python -m build` | Passed, local Python sdist and wheel |
| `python -m pip_audit --path .venv/Lib/site-packages --progress-spinner off` using audit venv version 2.10.1 | No known advisories after upgrading pip and pytest. Private EDE package skipped by the advisory database |
| `git diff --cached --check` | Passed |

The first advisory check identified pip 25.3 and pytest 9.0.1. The development environment
and bootstrap instructions now use pip 26.3 and pytest 9.0.3. The milestone includes a
staged credential-pattern check and diagnostics redaction canaries. Python artifacts are
local development builds. Native registration, a rendered picker, notify delivery, Recorder,
database sizing under sustained HA load and Marketplace acceptance remain unverified.

## Next development

Milestone D should build declarative rule evaluation on the immutable `ResolvedInput`
contract. Carry the selected eligibility profile, reason codes and constraints into each
decision. Route failed and skipped evaluations through `RuleDiagnostic` with every affected
logical dependency. Generate Rule Manager descriptors with `Component.RULE_MANAGER`.
Keep simulation deterministic and execution shadow-only.

The canonical references already distinguish source contracts and verification layers.
The synthetic backoff, outage and unchanged-report tests provide a candidate addition
to `integrations.md` or `quality-testing.md` explaining why observation slots, upstream
request attempts and monitored coverage need separate denominators. The canonical tree
was reviewed read-only.

