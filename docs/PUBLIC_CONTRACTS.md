# Public contracts register

## D0 native contracts

The local `ede_incident` bus event carries the existing v1 payload. The `ede/panel` command
requires an administrator and a loaded entry. Activation requires a matching configuration
preview. Private configuration v1 exports and redacted diagnostic v1 exports are separate.
Fault trials report their events in the trial interface.

This is the initial register, not a frozen release inventory. Contract changes before the first
validated alpha must still be explicit and recorded. Once distributed, changes follow semantic
versioning, migration, and deprecation rules.

| Contract | Current version | Status | Owner/module |
| --- | ---: | --- | --- |
| Portable core contract | 3 | Source management and system assurance | `core/version.py` |
| Configuration schema | 1 | Additive assurance settings | `schemas/config-v1.schema.json` |
| Observation snapshot | 1 | Implemented foundation | `core/observation.py` |
| Logical input contract | 1 | Implemented foundation | `core/contracts.py` |
| Source mapping | 1 | Implemented foundation | `core/contracts.py` |
| Domain module interface | 1 | Implemented foundation | `core/domains/` |
| Decision snapshot | — | Milestone D | not implemented |
| Incident event `ede_incident` | 1 | Portable local outbox and simulated sink | `core/incidents.py` |
| Reason-code register | — | Milestone D | not implemented |
| Resolved input and source reasons | 1 | Implemented and locally verified | `core/source_manager.py` |
| Publication descriptor and state projection | 2 | Component ownership and optional assurance outputs | `publication.py`, `assurance_publication.py` |
| Native entity registration | — | Milestone E | Adapter lifecycle |
| Diagnostic export | 1 | Redacted JSON/text and future rule context | `core/diagnostic.py` |
| Assurance history | 2 | SQLite with v1 migration | `core/history.py` |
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
enabled mapping requires semantic verification and compatible units and measurement boundary.
The configured EDE integration and the `ede_` entity prefix are reserved from source mappings.
The dependency graph also rejects cycles involving detected native IDs, retained registry aliases,
and declared external links. Dynamically computed templates, opaque custom integrations, and
undeclared external chains may hide dependencies.

## Resolved input semantics

The preferred source is the first configured candidate for the profile, ordered by ascending
priority number and then stable mapping ID. The selected source can be a lower-ranked eligible
fallback. Enabled sources with an explicitly disallowed failover flag may still be preferred.
New faults and expiry reset recovery. Repeated evaluation and repeated or older provider
timestamps supply no additional recovery evidence. A newer successful unchanged report can
refresh evidence. Freshness is limited by source, logical input, profile and report validity.
Expiry is inclusive at the deadline. `next_expiry()` gives the first subsequent clock instant
that may change a result. Use `advance()` then read the affected results when the timer fires.

The immutable result provides availability, selected value and quality, source IDs, priority,
fallback status, measurement semantics/scope, profile, validity and provenance, plus candidate
reasons and any conflict pairs. Effective validity is expressed in UTC. Unknown, unavailable and
invalid input states can withhold the logical value. Zero and false remain valid observations.
A fresh conflict can be exposed with a selected value or with the value withheld. Conflict
pairs preserve known shared upstream identity. A publication observation conveys measurement
evidence only. Equipment operation requires separate authorisation.

Stable selection codes are `preferred`, `preferred_restored`, `fallback`,
`no_eligible_source`, and `conflict_withheld`. Candidate codes are `eligible`,
`awaiting_report`, `unknown`, `unavailable`, `stale`, `quality`, `confidence`,
`recovering`, `failover_disabled`, `shared_upstream`, and `upstream_unverified`.
Report validation uses separate issue codes for a cached value, invalid value, unit mismatch,
unexpected category and numeric bounds violation.

## Resolved Input Entities

| Logical scalar | Platform | Default metadata |
| --- | --- | --- |
| Numeric | `sensor` | Canonical unit, optional validated device class and precision |
| Boolean | `binary_sensor` | Optional binary device class |
| Categorical | `sensor` | Native `enum` with the full logical vocabulary |
| Text | `sensor` | Plain state with native text limits |

### Ownership and naming

| Owner in `ede_source` | Entity-ID prefix | Default name prefix |
| --- | --- | --- |
| `source_manager` | `ede_sm_` | EDE SM |
| `rule_manager` | `ede_rm_` | EDE RM |
| `health_monitor` | `ede_hm_` | EDE HM |
| `incident_manager` | `ede_im_` | EDE IM |
| `execution_manager` | `ede_em_` | EDE EM |
| `system` | `ede_sys_` | EDE SYS |

All components publish under integration domain `ede`. Ownership is part of the descriptor
and is included in every projected state, even with optional provenance disabled.
`active_source` identifies the selected physical provider separately. The registry identity,
user name, and owner attribute survive source switches and eventual owner renames.

Example creation suggestions are `sensor.ede_sm_outdoor_temperature` and
`sensor.ede_rm_indoor_temperature_target`. A default name could read
“EDE SM – Outdoor temperature.” Generic defaults encode stable keys without ambiguous
separator normalisation. Valid explicit v1 names and IDs remain overrides. A combined plan
rejects duplicate identities and suggestions. Home Assistant allocates actual IDs across
instances. A Source Manager key retains the existing instance/logical-ID format. The
Rule, Health, Incident, Execution and System keys also encode the stable owner.

The tagged picker uses contextual registry names and optional entity-ID display. EDE's
owner-qualified defaults give the picker displayable information. The custom attribute
serves machine consumers and is independent of the picker's filters. See
[compatibility and rendered acceptance](SUPPORTED_VERSIONS.md).

Numeric classes currently validated are temperature, power, battery, humidity and energy.
Other numeric values can use a generic sensor. Structured observations have no scalar
publication contract. A visible text state must fit Home Assistant's 255-character limit and
cannot use `unknown` or `unavailable` as ordinary values.

Creation derives the unique ID from the immutable configuration-instance ID and full logical ID.
Default suggestions encode separators and underscores distinctly. The registry allocates an
actual entity ID and handles cross-instance or external name collisions in Milestone E. Source
switches, edits to priority or display name, reload and restart reuse the same unique ID.
The registered entity ID takes precedence over the creation suggestion, including owner renames.
A disabled or removed input stops publication. The Milestone E registry design retains
the identity and a compatibility signature so a compatible re-creation can reclaim it.
Incompatible type, meaning, unit, scope or native metadata changes require explicit migration or
a new logical ID. Explicit registry deletion cannot preserve a prior user rename.

The compact diagnostic attributes are `logical_input`, `active_source`, `preferred_source`,
`source_priority`, `fallback_active`, `source_quality`, `selection_reason` and `observation_scope`.
Exact timestamps, elapsed age, raw source values, and HA provider entity IDs are excluded from
this projection. Use non-private scalar values and non-sensitive scope labels in publishable
inputs. An equal-value source switch changes the provenance attributes when enabled. Repeated
equal reports from the same source can produce an identical projection and skip state writes.

### History and statistics

Home Assistant Recorder tracks changes to entity states. Instantaneous numeric inputs may
explicitly set `measurement` for long-term min/max/mean statistics. Aggregates, monotonically
increasing and resettable counters, and session totals publish level readings without a state
class. Different source baselines and genuine resets can create level discontinuities. Until
EDE implements verified continuity, these outputs are unsuitable for accumulated-energy
statistics or user-created delta sensors. Qualifying instantaneous power metadata may make
an entity a candidate for the Energy dashboard. Actual eligibility and history are Milestone G
checks. See [sensor statistics](https://contributors.home-assistant.io/core/entities/sensor/#long-term-statistics),
[Recorder](https://www.home-assistant.io/integrations/recorder/), and the
[Energy dashboard requirements](https://www.home-assistant.io/docs/energy/faq/).

### Assurance outputs

The Health Monitor owns opt-in physical delivery reliability for Today, 30 days and 90 days,
physical availability, health, last successful observation, logical availability, utilisation and
redundancy coverage. A missing denominator publishes unavailable. Health's portable `unknown`
is excluded from enum options and represented by native unavailability. Last observation is
a timestamp descriptor. Percentages use `%`. Rolling metrics have no cumulative state class.

The Incident Manager owns active and critical incident counts and attention required. Its small
aggregate set is optional and generated when inputs or sources exist. A parent incident stands
for correlated children in aggregate counts, and child evidence remains available.
See the [assurance and persistence contracts](SYSTEM_ASSURANCE.md).

## Planned entity vocabulary

The brief's entity list remains an architectural candidate. Entities will be created only for
implemented capabilities. The proposed EV desired states are `charging`, `stopped`, and
`no_recommendation`; none is currently published. `stopped` must remain distinct from no
recommendation, unknown, unavailable, and expired.

