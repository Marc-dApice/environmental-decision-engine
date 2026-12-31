# Changelog

## 0.1.0-alpha.25 (unpublished legacy export alias candidate)

- Add explicit outward export identities for immutable legacy local raw registrations. No duplicate registration, local identity rename or automatic sharing. Exact existing recipient approval and separate raw/display scopes remain mandatory; permanent disable tombstones reserve the identity.
- Keep generic v1 raw and v2 display wire contracts, existing observation/history and separate companion boundaries unchanged. No device control, application-specific code or new networking capability.

## 0.1.0-alpha.24 (unpublished observation resilience candidate)

- Bound observation scheduling to 16 reports per lock acquisition. Current status and peer access do not wait for an indefinitely replenished queue; pending snapshots are visibly marked, mapped exports and consumers stay fail-closed.
- Preserve real native receipt timestamps; delayed/future receipts cannot be promoted by advancing a processing clock. Defer policy sampling while captured report backlog is drained.
- Add a backward-compatible partial time index over exactly the prunable history population, preserving retention, capacity/tied-cutoff and transaction semantics. Existing schema version and data remain unchanged.

## 0.1.0-alpha.23 (unpublished resilience candidate)

- Decouple current monitoring and EDE Connections recovery from expensive historical summaries.
- Compute the existing historical metrics from a bounded, consistent local SQLite snapshot on a separate worker; unavailable summaries are explicitly reported, never substituted by zero.
- Retain all existing configuration, history, raw/mapped/display scopes and fail-closed typed consumer provenance; no application or actuator changes.

## 0.1.0-alpha.22 (offline architecture candidate)

- Separate application policy, equipment control, provider and card from the generic EDE runtime.
- Versioned local read-only consumer snapshot with exact entry/revision/scope and freshness.
- Preserve old opaque application settings for explicit reviewed external migration; no silent execution.
- Generic display-only provider registration and reviewed raw-peer scope, optional typed v2 envelope; existing raw/mapped semantics retained.
- Requires separately tested application migration before any rollout; not approved for release.

## 0.1.0-alpha.21 (offline review candidate)

- Optional passive MQTT display evidence over the existing scoped TLS peer channel, disabled by default and never usable as decision input or physical confirmation.
- Optional explicit owner schedule eligibility, separate from measured occupancy; previous behavior remains the default. Whole-system and individual overrides retain priority and unknown inputs remain withheld.
- Dormant native Smart AC control/commissioning code with no runtime connection, service registration, automatic dispatch or arm entry point. Requires separate physical evidence, review and exclusive-owner handover before use.

## 0.1.0-alpha.20 (unpublished candidate)

- Preserve exact whole-second v1 raw-share durations without rounding fractional settings.
- Allow explicit reviewed categorical-to-boolean source transforms; unknown, unavailable and unmapped values remain invalid, with original timestamps retained.
- Add dormant Phase2 mapped exchange with review, revocation, per-peer scope, and explicit receive-only pilot marker; v1 remains unchanged by default.
- Retain Alpha19 owner policy snapshots without promoting physical cache or owner snapshots as direct mapped evidence.


## 0.1.0-alpha.19 (unpublished owner-policy snapshot candidate)

- Opt-in sampling only for registry-pinned, semantically reviewed native HA owner
  helpers; static configuration resolves after reload without synthetic sensor
  observations. No change to non-opted physical measurements, LAN protocol v1,
  publications, or command boundary.
- Distinct owner-policy evidence; no physical delivery credit. Unknown/restored
  placeholders and invalid or disabled helpers are withheld. Existing documents
  remain valid; no schema or database migration.
- No production installation or public release approved.

## 0.1.0-alpha.17 (EDE Connections LAN pilot)

- Read-only, opt-in LAN peer exchange with independent receiver identity, per-peer allowlists, pinned TLS and registered-input specifications.
- Admin-only EDE Connections page for pairing, sharing and review of incoming inputs. Imported inputs never subscribe to spoofable HA state IDs; stale or revoked readings are withheld.
- Connections require explicit activation after a cold Home Assistant restart. Mapped-entity export, internet connectivity and remote management are not included.
- All earlier shadow-rule and calculated-input changes remain observation-only.

## 0.1.0-alpha.16 (Smart AC shadow model)

- Opt-in Smart AC domain with separate core variance and per-zone offset bounds; occupancy, manual override, day/night priority, door state, and extreme-temperature mode.
- Demand-window forecast widens variance first, then eases the setpoint, and stops before the reserve plus compressor-rundown buffer. Unknown evidence withholds; no new starts during the demand window.
- Native range entities and Decision Trace show the same immutable resolved snapshot. All outputs are advisory; no device actions.
- Exact isolated package: 304 Python tests, 21 interface checks, 93.97% branch coverage; browser and native HA acceptance passed.

## 0.1.0-alpha.15 (local rule arbitration candidate)

- Optional rule priority (1 highest, 1000 lowest; legacy default 100).
- Final shadow recommendation per output; higher priority unresolved evidence and equal-priority conflicts withhold. Non-applicable rules are skipped.
- Rule Manager previews and Decision Trace expose selected, blocking, suppressed and not-applicable rules from one immutable snapshot. No physical action or published input value is changed.

## 0.1.0-alpha.13 (local shadow-rule editing candidate)

- Select and edit a saved shadow rule without changing its ID or other rules.
- Preserve clause identities and require a fresh, exact preview before saving the replacement.
- Discard drafts without altering the active revision; reject stale revisions and unknown edit targets.
- Prevent a late navigation refresh from discarding a newly opened input registration form.
- No device dispatch or physical control.

## 0.1.0-alpha.12 (sandbox candidate)

- Replace the top tab strip with a tiered, responsive side navigation, keeping every existing view.
- Add a Summary dashboard with drill-downs for incidents, shadow rules, configured/available redundancy and 24/48-hour entity check-in age. Missing report timestamps remain unknown.
- No configuration schema, mapping identity, monitoring or device-action changes.

## 0.1.0-alpha.11 (sandbox candidate)

- Add a native Rule Manager for creating, previewing and explicitly saving typed shadow rules.
- Show the decision, consulted readings and ordered clause evidence before saving.
- Reject stale base revisions, invalid types and mismatched confirmation; persist rules across restart.
- No device actions or changes to mapped output values.

## 0.1.0-alpha.10 (sandbox candidate)

- Show the friendly name followed by the complete registered input ID in the mapping picker.
- Numeric attributes can override the suggested source unit at registration, without changing the raw reading, sibling registrations, or existing mappings. The existing conversion behaviour is unchanged; calculated inputs remain separate.

## 0.1.0-alpha.9 (sandbox candidate)

- Show readable registered-input labels and keep stable IDs in source details.
- Detect units from numeric states and known climate attribute metadata; retain saved legacy units where they agree.
- Keep source and output units separate. Absolute temperatures support conversion; temperature steps retain their source unit.

All notable changes will be documented here. Versions follow Semantic Versioning while Home
Assistant compatibility is documented separately.

## v0.1.0-alpha.8 (release candidate)

- Allocate new registered input IDs as `ede_input.<name>` and show them in the preview and Inputs list.
- Preserve existing input IDs, mappings and published Home Assistant entity IDs. Renaming an input label does not change its ID.
- Includes the read-only Decision Trace from the alpha.7 sandbox build. No change to device control.

## v0.1.0-alpha.7 (sandbox candidate)

- Add a read-only Decision Trace tab that links published outputs, mappings, and source readings.
- Trace the latest executed shadow rule evaluation, its condition results, and timestamped source evidence. Shadow rules do not control devices or change published output values.
- Preserve alpha.6 mappings and entity IDs. Keep a pre-upgrade backup; rollback after adding any shadow rules requires restoring the alpha.6 configuration.

## v0.1.0-alpha.6

- Register a Home Assistant entity state or one scalar attribute as a separate EDE input. The picker searches by friendly name and entity ID.
- Assign primary and backup sources in Input mappings using registered inputs only. Existing mappings remain readable and retain their IDs.
- Back up Home Assistant before upgrading. Once the registered-input format is saved, restore the matching pre-upgrade backup to roll back.

## v0.1.0-alpha.4

- Preview a new input directly beneath its button. Allocate readable IDs for new mapped sensors without renaming existing entities.
- Allow editing existing inputs without changing their registry identity.
- Add an opt-in, marker-gated synthetic two-source failover lab. It uses in-memory generated data and does not write Home Assistant states or Recorder history.
- The external live-telemetry relay is not part of this release.

## [Unreleased]

- Show the installed EDE release and independently tracked integration layer, mapping layer,
  and fault simulator versions in the EDE panel header.

## [0.1.0-alpha.2] - 2026-12-05

### Added

- Targeted Input mappings workflow for selecting an existing logical input, reviewing sources
  in priority order, adding a semantically verified fallback and previewing the sensor name and
  entity ID before activation.
- Contextual setup, empty-state and sidebar guidance with direct navigation where Home Assistant
  supports it.
- Exact released-alpha.1 upgrade acceptance for configuration, registry identity, Recorder
  history and native temperature statistics.

### Changed

- Classify EDE as a service integration so it remains discoverable in Core 2026.12 Devices &
  Services; the monitoring panel remains administrator-only.
- Add temperature device and measurement state metadata only to unambiguous instantaneous
  temperature inputs with compatible source units.

### Fixed

- Migrate the preserved `custom.external_temprature` alpha.1 contract from either minor version 1
  or the initial alpha.2 minor version 2 without renaming the input, entity or registry identity.
  The corrected minor-v3 migration still requires compatible temperature units and unambiguous
  descriptive evidence, and does not override conflicting publication metadata.
- Preserve canonical preview confirmation after normalisation so panel-created fallback sources
  activate without a false confirmation mismatch.
- Preserve v1 identifiers, explicit publication settings and the existing
  `measurement_boundary` configuration key during metadata migration.

## [0.1.0-alpha.1] - 2026-12-04

### Added

- Milestone A repository and packaging skeleton.
- Portable observation, logical-input, source-mapping, configuration, and domain-extension
  contracts.
- Synthetic configuration fixture and contract-derived unit test harness.
- Architecture decisions, milestone register, supported-version baseline, security boundary,
  and continuation record.
- Portable source resolution with unit and category normalisation, consumer-scoped eligibility,
  precedence, timed failover, recovery validation, conflicts and dependency checks.
- Resolved Input Entity descriptors, optional v1 publication fields, an inert standalone
  example and independent synthetic acceptance tests.
- Portable delivery reliability, source health, redundancy history, incidents and a durable
  notification outbox, with schema-validated redacted diagnostic exports.
- Central component namespaces and optional Health and Incident Manager descriptors.

### Changed

- Primary Home Assistant acceptance target to 2026.12.0, with 2026.11.3 retained as secondary.
- Native observation-only sensors, a config flow and status panel, a serial SQLite worker,
  staged v1 settings, local incident events, diagnostics and isolated fault trials.


## Alpha.14 - reusable calculated inputs (isolated candidate)

- Inputs now supports Add calculated input. A calculation is a reusable internal
  reading, not a Home Assistant input entity or command. Register it once and
  select it in multiple Input mappings as primary or backup. Do not map an EDE
  published output back as a raw source.
- Four bounded recipes: battery runtime to reserve (hours, steady positive
  battery discharge), available PV surplus (watts, max(0, generation - load),
  not actual export or guaranteed EV charging power), single-phase RMS apparent
  power (VA, not real watts), and verified linear illuminance calibration (lux).
- A new numeric output may explicitly declare a measurement quantity in the
  mapping editor. Existing declarations and entity identities are unchanged.
  A calculated mapping must have matching quantity, exact canonical unit and
  explicit measurement scope. A shared-unit or similar-name match is not proof.
- Each recipe takes named logical readings, explicit timestamp skew tolerance
  and bounded recipe-specific parameters. No executable expression or arbitrary
  code is accepted. Missing, stale, conflicting, invalid or misaligned evidence
  withholds the result. A valid zero is distinct from absence. Zero or negative
  battery discharge is undefined rather than infinite or zero runtime.
- Calculation evidence includes source identity, raw and normalized values,
  provider observation time when available, receipt/effective time, inherited
  expiry, calculation time, recipe parameters and configuration revision. The
  oldest component timestamp and earliest eligibility expiry constrain the
  calculated result; clock ticks never refresh source evidence. Measured and
  calculated readings are eligible alternatives, not automatically independent
  physical backups. No device delivery credit is manufactured.
- This is a sandbox candidate; existing shared sandbox and production are not
  changed by this implementation. Explicit owner rollout approval and
  verified backup/rollback are required before replacing the shared build.
