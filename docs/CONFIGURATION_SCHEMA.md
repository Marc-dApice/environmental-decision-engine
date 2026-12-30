# Configuration schema

The runtime schema is [config-v1.schema.json](../custom_components/ede/schemas/config-v1.schema.json).
The Python loader performs structural validation and additional cross-reference and safety
validation. The adapter validates Home Assistant metadata before publication activation.

## Activation model

1. Parse untrusted JSON-compatible input.
2. Reject unknown fields, unsupported versions, non-finite numbers, invalid identifiers, and
   type violations.
3. Freeze nested settings to prevent post-validation mutation.
4. Validate duplicate IDs, domain/input references, source data types, semantic-verification
   gates, and EDE output feedback loops.
5. Return an immutable candidate snapshot. D0 previews schema, source bindings and publication
   metadata before activation. The HA config entry holds the active and previous revisions.

The loader performs no I/O. The [power example](../examples/configuration.synthetic.json)
demonstrates a single source, and the [temperature example](../examples/resolved-inputs.synthetic.json)
demonstrates standalone Celsius and Fahrenheit sources. Both use inert synthetic data.

## Milestone B v1 compatibility

The additions are optional. A v1 document with omitted publication fields loads with publication
enabled, diagnostics enabled, type-based platform, and no state class. An exported snapshot
materialises these defaults. The revision remains the supplied revision. No version bump or
runtime entity-registry migration is needed for foundation documents. Set `publication.enabled`
to `false` to opt out. A Milestone A reader cannot import an expanded Milestone B export. Keep the
original document when testing rollback to Milestone A.

Mandatory validation now rejects unsafe source overlaps, incompatible units or measurement
boundaries, and units on non-numeric inputs. Review such legacy documents before activation.
The runtime had no source conversion or native entities in Milestone A.

## Logical inputs and sources

- `custom.*` with `domain: "custom"` needs no domain declaration. Other namespaces require a
  domain declaration, which can be disabled for decision-making.
- `measurement_kind` defaults to `unspecified`. Use `instantaneous`, `accumulated`,
  `monotonic_counter`, `resettable_counter`, or `session` when known. Canonical type, unit, meaning,
  scope and allowed categories describe the logical input.
- `measurement_scope` identifies the same measurement boundary across providers. When omitted,
  EDE uses the boundary common to enabled mappings. Set it explicitly to preserve the boundary
  even when a revision has zero mappings. All enabled mappings must share it and have explicit
  `semantically_verified: true`. This records verification intent by the configurator.
- `conflict_policy` is `prefer_priority` by default or `withhold`. Numeric values disagree when
  their absolute difference exceeds `conflict_tolerance` in canonical units. A tolerance of
  zero checks exact equality. Boolean, categorical and text comparisons use exact equality.
- For categorical readings, `categorical_mapping` is a case-sensitive object from source
  tokens to declared logical options. Unmapped tokens can match an allowed category exactly.
  For Boolean readings, an explicitly nonempty mapping is an exhaustive reviewed transformation:
  only specified source tokens may map to the strings `true` and `false`; unknown, unavailable,
  none, null, unspecified tokens and non-string observations are rejected, never coerced.
  Existing Boolean mappings with an empty mapping retain their original behavior. The source
  evidence timestamp is preserved; the transformation does not turn a cache read into a report.
- Unitless inputs require unitless reports. Equal named units are accepted. The built-in
  dimension table converts Celsius, Fahrenheit and Kelvin, common power units and
  Wh/kWh/MWh. A non-identity v1 multiplier or offset is the complete explicit conversion to
  the canonical unit. It replaces the automatic transform and still requires compatible units.
- `depends_on_entities` describes known entity dependencies. The adapter also checks registry
  aliases and known external edges. `upstream_dependency_id` identifies a shared data dependency
  for correlation and independence filtering. It does not describe control authority.
- `entity_attribute` reads one explicit HA state attribute using the configured source unit.
  `timestamp_attribute` selects an explicit timezone-aware ISO provider timestamp. Malformed
  or missing selected fields create a boundary diagnostic.
- Optional `registry_id` binds a source to its stable HA registry entry. Omitted fields retain
  v1 state and entity-ID behaviour. A private backup containing registry IDs belongs to the
  originating registry unless the configurator explicitly replaces the binding.
- Pass the active configuration as `previous=` to `load_configuration` when previewing a
  replacement. Published input registries also retain a signature across opt-out and removal.

## Publication options

`publication` accepts `enabled`, `display_name`, `suggested_entity_id`, `platform`,
`device_class`, `state_class`, `suggested_display_precision`, `diagnostics`, and `profile`.
Logical input fields supply measurement semantics, canonical unit and categorical options.
Publication does not override them. Numeric precision is a display hint from 0 through 9.

Profile overrides include `maximum_age_seconds`, `required_tag`, `minimum_confidence`,
`allow_degraded`, and `require_independent_fallback`. A required tag restricts eligible
mappings to those declaring it. Independent fallback requires distinct declared upstream IDs
for the preferred and fallback sources. The maximum age can tighten the stricter of the mapped
source and logical input limits. See [public contracts](PUBLIC_CONTRACTS.md) for runtime evidence.

## Current limits

- Pre-rule releases, including alpha.6, require an empty rule list. For next-release
  shadow rules, see the optional rule contract below.
- Actual entity existence, native metadata and subscriptions require isolated Home Assistant.
- Registry signature storage, atomic revision activation and rollback belong to Milestone E.

## Milestone C v1 assurance settings

The optional `assurance` block defaults to 90 days of retention, 500,000 history rows, a
300-second maximum monitoring gap, and a source degradation threshold of three consecutive
telemetry request failures. Keys are `retention_days`, `max_records`, `maximum_gap_seconds`
and `failure_threshold`. Accepted retention is 1–366 days, and capacity is 1–2,000,000 rows.
These settings govern the store created by `Assurance.open`. An injected store can use its own
retention implementation.

`published_sources` and `published_inputs` default to empty and opt individual configured
IDs into Health Monitor metrics. `publish_incidents` defaults to true for a non-empty
configuration. The [synthetic standalone example](../examples/resolved-inputs.synthetic.json)
shows both optional detail lists.

Existing v1 documents load without modifying IDs or requiring a configuration migration.
Generated suggestions now include `ede_sm_` for resolved inputs. Explicit names and IDs
retain their meaning. No aliases are generated. Expanded C exports include the assurance
block. Keep the original document for rollback to an older reader that rejects new fields.
The SQLite history migration is independent of the configuration version.

## Registered upstream inputs

An opt-in document may declare `registered_inputs`. Its source mappings must use
`registered_input_id` and cannot also carry a direct entity binding. An upstream
registration owns the HA entity, integration, optional registry identity and value
and timestamp attributes. Mapping-specific precedence, freshness, eligibility and
measurement checks stay on the mapping. Import expands references for the existing
runtime. Legacy documents still load. The dashboard presents the legacy sources
as registrations without changing them; saving from the new editor persists
explicit references and keeps the preceding configuration for in-version
rollback. After a registered document is activated, direct legacy writes are
rejected. To roll back to earlier integration code, restore the pre-upgrade
Home Assistant backup rather than expecting older code to read the new format.

Inputs has no source priority or output settings. Input mappings chooses registered
readings, creates or updates the resolved measurement, and sets primary/backup
precedence. A registration can feed more than one mapping; an input binds one entity state or one scalar attribute. For example, a climate
entity’s HVAC mode and its fan_mode attribute can be registered independently and
mapped to different outputs. The picker does not register lists or objects. A
weather temperature registration preserves the temperature unit. When Home
Assistant declares options for a reading, the mapping retains the enum options. Registering alone never
publishes a sensor or changes failover. Calculated inputs remain a separate feature.

### Optional shadow rules and Decision Trace

Omit rules or use an empty list to preserve observation-only mappings. An optional
shadow rule identifies a published logical output with its `output` key. The rule
is linked for inspection only: it does not write the publication or invoke a
Home Assistant action. A rule uses at most 16 ordered clauses, each with 1–8
typed scalar comparisons (`eq`, `ne`, `lt`, `le`, `gt`, `ge`; ordering is
numeric only). Outcomes are `recommend`, `decline`, and `withhold`. Stale,
conflicting, or unavailable readings cannot produce a recommendation.
An unresolved higher-priority clause blocks lower-priority matches unless
another condition already rules that clause out.

For example, the following object may be added to a synthetic configuration's
rules array for a published numeric `custom.canopy` input. Use the existing
configuration preview and activation workflow; the Trace tab remains read-only.

    {
      "id": "review_canopy",
      "mode": "shadow",
      "output": "custom.canopy",
      "required_inputs": ["custom.canopy"],
      "clauses": [{
        "id": "warm",
        "when": [{"input": "custom.canopy", "op": "gt", "value": 19}],
        "outcome": "recommend"
      }]
    }

The admin Trace tab distinguishes the latest shadow evaluation from current
mapping selection. Each completed monitoring cycle captures the rule, configuration
revision, evaluation timestamp, evaluated clauses and checks, and readings actually
consulted. Observation IDs fingerprint individual source snapshots. Downstream
clauses that were not examined are not presented as evaluated. Evidence is kept in
memory for the latest evaluation per rule and refreshed from new evaluations after
reload or restart; this is not a persistent decision log or an atomic provider snapshot.
Keep a pre-upgrade configuration if enabling rules: alpha.6 cannot load a nonempty
rule list on rollback.

### Registered input IDs

New registrations made in the editor receive an internal `ede_input.<name>`
identifier derived from the input label, such as
`ede_input.ac_zone_position_master`. A duplicate name gets a stable suffix
derived from the source binding. The preview and the Inputs list show the ID
separately from the label. Changing a label does not change its identifier.
Existing `ha.input_...` IDs and references stay valid and are not migrated.
This is not a Home Assistant entity ID: the upstream entity and mapped
`sensor.ede_sm_...` output keep their own identities.

## Calculated inputs (optional Alpha.14 contract)

A calculated source is a virtual reading with an ID under calculated.*, referenced
by an ordinary registered input under ede_input.*. The binding has integration_domain
calculated, numeric data_type and the exact recipe output source_unit; it must not
carry an entity registry ID, attribute or provider timestamp attribute. The virtual
ID is never a HA state subscription and cannot ingest a provider report.

Declare the optional top-level calculated_inputs array (maximum 32 definitions).
Each definition has id, kind, scope, inputs (name to logical input ID), parameters
(recipe-specific numeric constants) and maximum_skew_seconds (positive, at most
3600). Matching measurement_semantics, declared measurement_scope and exact
canonical unit are required for every operand and mapped output. The target source
mapping uses physical_source_id equal to the virtual ID with identity conversion.
Calculated sources cannot claim verified independent upstream via an arbitrary
dependency label. Known dependency cycles are rejected before activation.

| kind | required readings | result quantity and unit | parameters |
|---|---|---|---|
| battery_runtime | soc: battery_state_of_charge (%); discharge: battery_discharge_power (W), positive discharge | battery_runtime_to_reserve (h) | capacity_kwh (>0, usable capacity); reserve_percent (0–100) |
| solar_surplus | generation: pv_generation_power (W); load: house_load_power (W) | available_solar_surplus (W) | none |
| apparent_power | voltage: rms_voltage (V); current: rms_current (A), same single phase | single_phase_apparent_power (VA) | none |
| calibrated_illuminance | raw: illuminance_raw (count) | illuminance (lx) | scale (>0), offset (lx), verified calibration |

All examples require compatible physical measurement boundaries. Battery runtime
is an estimate at the current discharge rate, not a forecast; solar surplus is
a PV-minus-load estimate, not measured grid export. A missing operand, unverified
quantity, invalid result or timestamp skew over the stated limit yields unavailable.
The saved rule and source trace may include calculation evidence containing the
raw component identities and timestamps; only the authorized local admin panel
can view it. Do not export private traces outside the household. Observer-visible
mapped sensors publish compact calculated provenance without component data.

Create new explicitly typed numeric mappings before registering the calculation,
or import a validated configuration document. Editing recipe definitions is
available through Settings configuration preview/import; the first dedicated
form creates a new definition only. Neither workflow silently reinterprets an
existing published input.


## Output-level shadow rule arbitration (Alpha 15)

Each rule accepts optional integer `priority` (1 through 1000, lower number is
higher precedence). Omitted priority means 100; default is omitted from exports
to preserve legacy configuration identity. Rule order and clause order remain
independent. For each output, evaluate every rule against one immutable resolved
snapshot; a rule with no matched clause is not applicable. At the highest
applicable priority, explicit or evidence-related withholding blocks lower
recommendations; contradictory recommend/decline results at equal priority
produce `priority_conflict` and withhold. Agreement selects all top-priority
rules. Lower applicable rules are suppressed. No applicable rule yields
withhold. A mismatched snapshot is rejected, never combined.

The additive `output_arbitrations` status array includes output, outcome, reason,
selected priority, selected/blocking/suppressed/not-applicable rule IDs,
evaluation time, configuration revision, and `action_sent: false`. The preview
returns the candidate rule's individual evidence plus `arbitration` for that
output, using all peer rules in the candidate document. Neither preview nor
arbitration changes actual mapped output state or dispatches equipment commands.

## Smart AC shadow domain (Alpha 16)

Opt-in via domains[].identifier = smart_ac, enabled = true. Domain settings bind typed logical inputs for core setpoint/variance, demand active and remaining minutes, battery SOC and estimated runtime, cooling state, manual override, day/night period, indoor/outdoor temperature, alfresco door and optional extreme-mode selector. Each zone has an ID, group, day/night ranks, bounded offset, and temperature/occupied/override/offset input bindings. The offset shifts the zone centre independently of the existing variance. Extreme modes none, bias and narrow change effective/selectable offset only. On observed day-to-night transition, a previous local offset is reset until a fresh selection.

Optional owner-authored room eligibility (private candidate): `zone_settings.eligibility_mode` defaults to `measured_occupancy`, retaining the previous fail-closed behavior. An explicitly reviewed `owner_schedule` mode requires each zone to specify `eligible_periods` as a unique list of `day`/`night` (both permits comfort in either period, one restricts the zone, empty explicitly excludes it). The genuine bound period must be valid and fresh. Actual `occupied` remains a distinct observation and is never replaced or asserted from a schedule. Unknown occupancy may still produce a shadow comfort recommendation only in explicitly selected owner-policy mode. Actual known unoccupied evidence may lower priority; unknown does not pretend to be occupied. Manual room override (true or unknown), unknown actual temperature or invalid policy withhold; owner schedule exclusion yields no new comfort call, not an equipment close command. Physical safeguards remain separate.

An optional per-zone `additional_overrides` list accepts distinct known boolean logical inputs; these combine conservatively with the primary override (any true wins, any remaining unknown withholds). This permits preserving a shared override while adding independent individual room controls. The whole-system override and energy arbitration remain higher priority. Trace fields `occupancy`, `eligible_by_owner_policy`, `eligibility_source` and `override_sources` distinguish evidence and policy. No native control or service invocation is enabled by these settings.

Trial demand settings: reserve 10%, shutdown buffer 2%, rundown 20 minutes, widened variance 2 C, warm shift 0.5 C and reassessment 15 minutes. These are test assumptions, not commissioned thresholds. Missing or unsafe evidence withholds; the controller cannot start equipment during demand. The output owner publishes sensor.ede_rm_zone_range_<zone> with range, offset bounds, recommendation and evidence, and action_sent is always false. See examples/smart-ac.synthetic.json.
