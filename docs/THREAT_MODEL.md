# Threat model

## Assets

Household configuration, historical observations, source health, rule intent, decisions,
overrides, diagnostics, Home Assistant credentials, and future execution authority.

## Trust boundaries

- Imported configuration and rules are untrusted.
- Home Assistant entity state and attributes are provider-controlled input, not code.
- Frontend requests are untrusted even from an authenticated browser and require server-side
  validation and administrator authorisation for configuration changes.
- Diagnostics cross a privacy boundary when copied outside the home.
- Repository dependencies, GitHub Actions, fetched standards, and example data are supply-chain
  inputs, not authority.
- Observation selection does not confer execution permission.

## Current controls

- Strict known-field configuration parsing with finite numeric values and stable identifiers.
- Immutable configuration and observation snapshots.
- No arbitrary Python, shell, template, or expression execution.
- No runtime third-party dependency in the portable core.
- No core network I/O and no production command dispatcher.
- Synthetic fixtures only; no credentials or household identifiers.
- Direct EDE-output feedback mappings are rejected.
- CI design uses read-only repository permissions and pinned third-party actions.

## Planned controls

- Deterministic schema migrations and atomic rollback.
- Server-side admin checks for configuration APIs.
- Redaction-at-serialization tests and bounded diagnostic scope.
- Bounded storage, retention, and corruption recovery.
- Rule complexity/size limits and denial-of-service protections.
- Dependency, secret, and artifact integrity scanning.
- Explicit capability-level execution permission and independent outcome confirmation if a future
  release is authorised to execute.

## Non-goals and current limitations

Milestone A is not a security-reviewed installable integration. It does not yet implement Home
Assistant authentication, persistence, frontend APIs, incident exports, or execution adapters.

