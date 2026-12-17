# Changelog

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

