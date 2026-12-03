# Changelog

All notable changes will be documented here. Versions follow Semantic Versioning while Home
Assistant compatibility is documented separately.

## [Unreleased]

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

## [0.1.0-alpha.1] - Unreleased

The local candidate adds native observation-only sensors, a config flow and status panel,
a serial SQLite worker, staged v1 settings, local incident events, diagnostics and isolated
fault trials. GitHub publication and actual managed installation remain separate.

