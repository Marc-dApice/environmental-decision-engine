# Project status and continuation record

Last updated 2026-12-06 (Australia/Sydney).

## Decision trace tab (next release; not in alpha.6)

The separate, read-only tab traces published source-manager outputs back to mappings and
registered Home Assistant state/attribute readings. Source selection and freshness come from
monitoring evidence; missing evidence and mismatched revisions are never highlighted.
Calculated-input lineage remains a separate follow-up.
No deployment, Marketplace publication, or change to zone mapping or uptime UI is included.
Verified with Node and a network-isolated Chromium fixture at 1260 px and 390 px; simulated
WebSocket snapshots exercise the actual panel in that fixture. A separate run of
`scripts/accept_ha.py ede.zip --browser` passed with Home Assistant Core 2026.12.0, frontend
20261125.4, and Playwright 1.65.3: the archive was installed into temporary loopback-only Core;
the canopy output displayed both configured registered state readings at mobile and desktop
widths. The broader run also passed distinct HVAC state and fan-attribute mapping, source
failover/recovery, Recorder provenance, and restart. These are synthetic observations in real
Core, not a live sandbox or production deployment. Windows logged socket-reset warnings on
browser teardown; the harness exited zero.

### Runtime rule evidence (next-release development)

An optional typed shadow rule links to a published logical output. The monitoring
cycle evaluates bounded scalar clauses and freezes the exact observations consulted
along with their IDs, timestamps, configuration revision, rule, outcome, and evaluated
condition results. The admin-only tab separates the shadow result from current source
selection. It does not re-evaluate on read, dispatch actions, or change published source
values. The last evaluation per rule lives in memory; it is not a decision journal.
No household configuration or provider calls are involved. Canonical standards:
b98a2455a2c4335e93c36ec255d4f883eee20a91 (capabilities, integration, entity,
frontend and testing references).

Verified 16 December 2026 (Sydney) using the integration ZIP built from
ee2a25e48bef8020e8fa6142b1f8d7764ba8f6fc (SHA-256
dd3b9ec319046277a2ae2d02b348d8b4da741af55f7ad397cf393af9eded3c33).
The loopback-only `scripts/accept_ha.py --browser` run passed with Core 2026.12.0,
frontend 20261125.4 and Playwright 1.65.3. It checked real rule evaluation,
evidence rendering at 390 px and 1260 px, renamed-source recovery, withholding when
every source was lost, and the existing mapping, Recorder and restart checks.
Ruff format/lint, mypy, the portable boundary checker, 213 Pytest tests (94.36%
branch-aware coverage), and 4 Node tests passed. No Marketplace, live sandbox or
production deployment. Chromium teardown produced intermittent Windows socket-reset
warnings; the harness exited zero.

## EDE dashboard version tracking (unreleased)

The panel header shows the installed package version from the manifest Home Assistant loaded,
plus independent versions for the integration layer, mapping layer, and fault simulator.
This does not change EDE's Config Entry version, configuration schema, entity identity, history,
or Marketplace update availability. Component tracking starts at 1.0.0 for each existing
component; earlier release versions are not inferred. Update only the affected component's
constant in `custom_components/ede/version_info.py` for subsequent changes, using semantic versioning
and noting the component change in the release notes. Publish the dashboard change under a new
package release; do not replace the existing alpha.4 tag or archive.

## Milestone D0 monitoring pilot

The clean public-history repository released `v0.1.0-alpha.1`; alpha.2 review continues on
`codex/v0.1.0-alpha.2-review` from the original candidate `344309e`. This focused compatibility update makes setup
discoverable through Devices & Services, adds an existing-input fallback workflow and migrates
eligible instantaneous temperature outputs to native measurement statistics metadata without
changing public identity. The corrected migration advances config entries to minor version 3 so
both released alpha.1 entries and entries already processed by the initial minor-v2 alpha.2 build
are reconsidered. The exact legacy `custom.external_temprature` identity qualifies only when its
numeric output, all enabled source units, descriptive temperature evidence, measurement kind and
publication metadata are compatible. Rate, total, accumulated, unit-incompatible and explicitly
conflicting inputs remain unchanged. The portable suite now contains 167 passing tests at 94.39%
branch-aware coverage.

The canonical default `main` resolved live to
`5faed7071591717ad4d2f2be0f66c9c3aeb7682b`. The capabilities, integrations, entities,
automation, frontend, security, quality-testing and distribution-release references were read
at that revision. The separate standards handoff is [recorded here](STANDARDS_FEEDBACK_ALPHA2.md)
and does not gate EDE.

Isolated Core 2026.12.0 acceptance uses the exact released alpha.1 ZIP as its baseline. Direct
alpha.1-to-corrected-alpha.2 and alpha.1-to-initial-alpha.2-to-corrected-alpha.2 paths preserved
the legacy configuration, registry identity, entity ID, unique ID, label, source mappings,
priorities and existing Recorder rows. Recorder then created 12 short-term and one hourly
statistics row in each corrected path. The rendered fresh-install path found the
sidebar, added a second source to the same input, previewed the existing entity and exercised
failover, all-unavailable, recovery and restart. Exact committed-package validation and the
authorised review-branch/sandbox gates are recorded in the final alpha.2 test report.

See the [D0 handover](D0_HANDOVER.md), [milestone gates](MILESTONES.md), [installation](../INSTALLATION.md)
and [owner pilot plan](../PILOT_TEST_PLAN.md). A dedicated GitHub review branch and the named
HA-EDE-Sandbox are authorised only after release-candidate checks; merge, tag, release and
production deployment remain separate gates.

## Milestone C handover

Milestone C is locally verified on `codex/milestone-c-system-assurance`.
The starting branch `codex/milestone-b-source-management` was clean at
`f3c1172cfb41c6b21d8c6d8b197100f2b67d68f4`. Its Python 3.14.2 baseline reproduced
108 tests and 93.81% branch-aware coverage. The earlier foundation commits are
`af0408744276f84a01078b84c032b10c6745795d` and `69959b9559b716d92c889a65764c99714ec3703b`.
Historical development commits retain their original `Codex <codex@local.invalid>` attribution.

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


## Alpha.4 release candidate

Recover the sandbox-verified runtime over the published alpha.2 baseline. The candidate adds readable new sensor IDs, inline preview, and an opt-in synthetic lab. Live production telemetry and physical control are outside this package. Sandbox Marketplace upgrade and rollback are separate acceptance gates.

Standards: b98a2455a2c4335e93c36ec255d4f883eee20a91.

## Registered input and mapping workflow

Built locally against alpha.5. Inputs registers one Home Assistant reading without
publishing an output or choosing a priority. Input mappings chooses registered
readings and sets precedence. Exact entity-ID and friendly-name search includes
available weather temperature attributes. A reading can be reused by more than
one resolved mapping but cannot be registered twice through the editor.

Legacy documents remain compatible. Saving an explicit document preserves registry
references and mapping identities, and direct legacy writes are then blocked.
An older package requires restoration of the pre-upgrade Home Assistant backup.
Calculated inputs are tracked separately and are not implemented here.

Verified 191 tests (94.28% measured branch-aware coverage), Ruff, strict mypy,
Node source search, and the packaged Home Assistant Core 2026.12.0 acceptance
suite with Chromium. Browser proof covered new weather registration with no
published output, then mapping it as a backup and reusing it in a new resolved
output. Recorder and dashboard checks passed. No Marketplace publication,
household sandbox deployment, or production access. Canonical HA standards
revision `b98a2455a2c4335e93c36ec255d4f883eee20a91`.


### Entity state and attribute picker

The same Home Assistant entity can supply independently registered readings.
The picker can select its state or a scalar attribute. A numeric value keeps
explicit unit metadata where available; declared category options are retained.
Compound values are not accepted. This change has no device control.
