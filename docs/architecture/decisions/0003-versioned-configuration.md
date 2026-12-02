# ADR 0003: One strict, versioned configuration contract

- Status: Accepted
- Date: 2026-12-02

## Context

Visual editing, programmatic import/export, persistent storage, previews, and migrations must not
silently interpret the same configuration differently.

## Decision

Use one JSON-compatible configuration schema identified by `schema_version`, with a separate
human/audit `revision`. Reject unknown fields and unsupported versions. Parse into immutable typed
snapshots, perform semantic validation, and activate only a fully valid revision. Migrations will
be deterministic and independently tested before later schema versions are accepted.

Milestone A schema v1 accepts domains, logical inputs, and source mappings. Its `rules` array must
remain empty until the Milestone D typed rule contract is implemented. This prevents unsafe or
premature expression formats from becoming accidental public contracts.

## Consequences

The alpha schema can grow only through explicit versioning and migration. Frontend forms must
round-trip this same contract. Failed imports never partially mutate the active configuration.

