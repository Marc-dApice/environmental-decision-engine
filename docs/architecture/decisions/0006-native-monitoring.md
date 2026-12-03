# ADR 0006 — Native observation-only monitoring

**Status:** Implemented for the D0 local candidate.

Use HA config entries and instance-scoped entity identities. Entry options store validated
v1 documents with the preceding revision and retained publication metadata. A dedicated worker
owns SQLite in `.storage/ede_history`. The HA adapter listens to keyed state events, schedules
portable expiry and dispatches its durable incident outbox on the HA event loop.

Use an admin-only custom panel with locally packaged assets and explicit WebSocket operations.
The panel can display cached previews and activate schema-conformant config revisions. No
arbitrary service, action or executable form is accepted. Diagnostics use the existing
redactor. Local notifications are optional and have a global minimum severity.

Simulate on a separate in-memory assurance instance seeded from recent reports. Trials have
one exact mapping target, a bounded duration, local audit records and no active restoration.
Simulated result and incident data stay in the trial panel.

Use the built-in Marketplace for managed installation on HA 2026.12. The independently
validated recovery ZIP has the same runtime bytes wrapped in Home Assistant's component path.
