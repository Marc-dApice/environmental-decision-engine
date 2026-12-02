# Public contracts register

This is the initial register, not a frozen release inventory. Contract changes before the first
validated alpha must still be explicit and recorded. Once distributed, changes follow semantic
versioning, migration, and deprecation rules.

| Contract | Current version | Status | Owner/module |
| --- | ---: | --- | --- |
| Portable core contract | 1 | Implemented foundation | `core/version.py` |
| Configuration schema | 1 | Domains/inputs/mappings implemented; rules reserved | `schemas/config-v1.schema.json` |
| Observation snapshot | 1 | Implemented foundation | `core/observation.py` |
| Logical input contract | 1 | Implemented foundation | `core/contracts.py` |
| Source mapping | 1 | Implemented foundation | `core/contracts.py` |
| Domain module interface | 1 | Implemented foundation | `core/domains/` |
| Decision snapshot | — | Milestone D | not implemented |
| Incident event `ede_incident` | — | Milestone C/E | not implemented |
| Reason-code register | — | Milestone D | not implemented |
| Entity/interface register | — | Milestone E | candidates only |
| Diagnostic export | — | Milestone C | not implemented |
| Future execution adapter | — | interface only after decision engine | not implemented |

## Observation semantics

An observation identifies one logical input and one physical source and retains raw value,
normalised value, unit, observation/receipt/validity timestamps, availability status, quality,
provenance, and evidence confidence. `available`, `unknown`, and `unavailable` are explicit status
values. Unknown/unavailable observations cannot carry a normalised value; zero and false remain
ordinary available values.

Freshness is evaluated for a named consumer at a specific aware timestamp. A consumer's maximum
age does not change the source record. Provider time is preferred when present, otherwise receipt
time is used and provenance remains visible.

## Logical input semantics

Logical identifiers are lower-case dotted names rooted in their decision domain, such as
`energy.solar.power`. Contracts define type, unit, measurement meaning, categorical vocabulary or
numeric bounds, freshness, missing-data policy, update evidence model, criticality, source
selection, and dependent rules.

## Source mapping semantics

A mapping has a stable mapping ID and physical source ID independent of a mutable entity ID. An
enabled mapping must be explicitly marked semantically verified. Similar names do not establish
equivalence. Mappings from the `ede` integration or any `*_sensor.ede_*`-shaped EDE output are
rejected to prevent feedback cycles.

## Planned entity vocabulary

The brief's entity list remains an architectural candidate. Entities will be created only for
implemented capabilities. The proposed EV desired states are `charging`, `stopped`, and
`no_recommendation`; none is currently published. `stopped` must remain distinct from no
recommendation, unknown, unavailable, and expired.

