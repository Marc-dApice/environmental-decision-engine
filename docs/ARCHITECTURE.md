# Architecture

## System boundary

EDE is a native Home Assistant custom integration containing a portable Python decision engine.
The portable core owns environmental semantics and deterministic decisions; the Home Assistant
adapter owns platform lifecycle, configuration UI, state observation, persistence, and entity
publication. A future execution interface is a separate, independently authorised boundary.

```text
Home Assistant states/config UI/storage
                 |
                 v
       Home Assistant adapter
                 |
                 v
  observations -> portable EDE core -> immutable decisions
                 |                         |
                 v                         v
      incidents/diagnostics        HA entities/events
                                           |
                                  no production commands
                                  in the initial release
```

## Component model

The planned dependency direction is:

1. **Typed contracts** — logical inputs, observations, sources, decisions, incidents, rules,
   configuration, and version registers.
2. **Observation pipeline** — mapping, normalisation, validation, provenance, and quality.
3. **Source assurance** — precedence, consumer-specific eligibility, failover, recovery,
   conflicts, reliability, and incidents.
4. **Decision engine** — declarative rules, mandatory constraints, priorities, arbitration,
   overrides, expiry, and explanations.
5. **Domain modules** — energy first, followed by independently registered environmental
   domains.
6. **Simulation** — synthetic clocks, observations, faults, recovery, overrides, and replay.
7. **Home Assistant adapter** — config entries, flows, entities, event subscriptions, storage,
   diagnostics, and frontend APIs.
8. **Future execution adapters** — interfaces and synthetic doubles only in the initial release.

Resolved inputs are a product capability in their own right. The portable source manager supplies
immutable resolved snapshots to both rule consumers and a publication profile. Read-only native
entity metadata and identity are derived at the adapter boundary. See
[ADR 0004](architecture/decisions/0004-resolved-input-publication.md).

The assurance coordinator turns the same evidence into separate physical-source delivery,
resolved-input availability, incident and diagnostic records. SQLite history runs independently
of Home Assistant Recorder. A host tick or report advances confirmed coverage. Interruption
closes coverage, and restart waits for fresh evidence. Entity ownership and name prefixes are
central contracts. See [ADR 0005](architecture/decisions/0005-assurance-and-component-ownership.md)
and [system assurance](SYSTEM_ASSURANCE.md).

## D0 monitoring assembly

Per-entry keyed state-change and unchanged-report subscriptions feed one bounded queue. The
entry's single serial worker owns SQLite, feeds the portable assurance clock and projects state
for the native sensor platforms. Entity updates compare value and compact provenance before
writing. Exact expiry deadlines and a periodic coverage tick share the same worker. Reload
removes subscriptions and entities before opening a new worker with the same config entry ID.
Cached state reads are used for mapping preview. Fresh observation handling requires a state
event; marked restore states are skipped.

See [ADR 0006](architecture/decisions/0006-native-monitoring.md) for the storage, simulation
and administration boundaries.

For Home Assistant wiring, validate the imported configuration and publication plan together
before committing a revision. Subscribe only to mapped source entities. A verified
`state_reported` event can carry unchanged evidence, subject to source semantics and a
per-entity event filter. A restored state or re-read of the state machine cannot stand in for that
evidence. Capture the trusted provider observation timestamp when known. Schedule
`next_expiry()`, reconcile timer changes after each report, and compare projected snapshots to
avoid duplicate writes. Preserve the signature and registry entry for disabled or removed inputs,
and resolve dependencies from current registry IDs. See
[Home Assistant state reports](https://contributors.home-assistant.io/blog/2024/03/20/state_reported_timestamp/).

Dependencies point inward. `custom_components/ede/core/` must remain importable and testable
without Home Assistant, network access, database services, containers, or provider credentials.

## Runtime invariants

- Unknown, unavailable, invalid, stale, and conflicting observations are not zero/false.
- Logical inputs are stable contracts; provider entity IDs are replaceable mappings.
- Every selected value retains source and evidence provenance.
- Source failover never transfers command ownership.
- Consumer suitability can differ; dashboard freshness does not imply control suitability.
- Decisions are coherent immutable snapshots with explicit validity and reason codes.
- Mandatory technical constraints cannot be bypassed by numeric priority or force-on override.
- No initial-release code path can dispatch a production physical command.
- Configuration changes are validated and previewed before an atomic revision becomes active.

## Repository layout

```text
custom_components/ede/
  core/                 portable engine (no Home Assistant imports)
  schemas/              runtime versioned schemas
  translations/         Home Assistant translations
  manifest.json         custom integration metadata
docs/                   architecture, contracts, status, testing, and handover
examples/               inert synthetic fixtures only
scripts/                local validation helpers
tests/                  contract-derived tests
```

See the [architecture decisions](architecture/decisions/) for the reasons behind these
boundaries.

