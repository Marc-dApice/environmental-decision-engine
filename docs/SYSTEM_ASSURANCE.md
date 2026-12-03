# System assurance

The portable `Assurance` coordinator uses the same Source Manager snapshots as publication.
It registers configured mappings and accepts explicit observation, expiry and heartbeat times.
See [public contracts](PUBLIC_CONTRACTS.md) for the Home Assistant descriptor boundary.

## Evidence and denominators

| Measure | Numerator | Denominator |
| --- | --- | --- |
| Update delivery | Distinct completed slots with a timely usable observation | Completed nominal slots in monitored coverage |
| Request success | Successful direct telemetry requests | Successful plus failed telemetry requests |
| Monitoring coverage | Confirmed monitored time | Requested elapsed window |
| Physical availability | Time with affirmative available evidence | Time with known availability while enabled and monitored |
| Resolved availability | Time the profile returned an available value | Confirmed monitored time for the input and profile |
| Primary and fallback utilisation | Time using the respective selection | Time with a resolved value |
| Redundancy coverage | Time with an available selection and an eligible alternative with a distinct declared upstream | Monitored time for the input and profile |

Nominal deadlines are `epoch start + n × interval` for positive integers `n`. A usable sample
matches the nearest deadline using provider observation time, or trusted receipt time when the
observation time is absent. It must fall within the configured jitter around that deadline and
arrive by deadline plus jitter. Jitter is smaller than half the interval and defaults to 10% for
a configured heartbeat. Reports outside that tolerance can remain valid observations.
Provider timestamps deduplicate repeated observations even when retry IDs change. Evidence channels
are retained separately. At most one success counts toward each nominal slot.

Only full intervals and their elapsed grace periods inside both the requested period and a
continuous monitored epoch count. Samples arriving after an interruption cannot fill its slots.
A zero denominator yields an unavailable percentage. Indirect Home Assistant reports produce
estimated delivery. Direct poll or verified provider evidence can support measured delivery.
An event-driven source without a known heartbeat can expose availability and health.
Coverage, counts, invalid values, late reports, entity reports, provider timestamps and
insufficient evidence remain visible alongside the result.

Tracked request opportunities include backoff separately from nominal slots, so failure backoff
cannot improve delivery reliability by shrinking the denominator. A cadence change starts a new
epoch. Direct telemetry request events take precedence over telemetry counters in the same report
window. Counter deltas count only within one monitored epoch and wholly inside the window.
A reset establishes a new baseline. Mixed authentication, command and telemetry counters are
tracked separately from telemetry success. Use one distinct telemetry counter stream per source.

Today starts at local midnight. The 30- and 90-day windows use UTC elapsed time. A local day can
be 23 or 25 hours around DST. Aggregation sums counts or duration before division. Pauses suspend
expected slots. Restart, an excessive heartbeat gap, or explicit suspend/resume creates a gap.
No historical observation is restored as fresh. Host outages within the heartbeat lease need an
explicit interruption signal to be distinguished from normal operation.

## Source health and provider changes

Health states are healthy, degraded, stale, offline, recovering, paused, unknown and disabled.
Reachability, authentication, availability and freshness carry separate evidence. A child entity
fault does not establish a parent outage. Integration instance, device and entity relationships use
`SourceIdentity`. Independently supplied group evidence uses `HealthMonitor.track_group`.
The configured request-failure threshold can degrade a source without inferring reachability.

Resolved history is keyed by logical input and profile. Selection changes count as switches even
when the value stays the same. Failover records a switch to a fallback. Restoration records a
validated switch back to the preferred source. Time without an eligible backup is separate from
time without any usable selection. Shared or unknown upstreams can sustain availability without
establishing independent redundancy. A primary delivering 33.3% of expected updates can coexist
with 100% availability for the resolved input.

Physical histories use provider identity, integration and instance where supplied, with the
configured entity reference as a fallback identity. Replacement starts a separate physical
history and preserves logical history. A new revision awaits new evidence. An existing provider
timestamp watermark excludes restart replays from replacing fresh evidence.

## Persistence and recovery

`SQLiteHistory` uses a single synchronous writer and atomic transactions. It coalesces unchanged
state intervals, keys distinct observations, and retains bounded diagnostic cohorts. The default
cap is 500,000 records with up to 90 days of history. The recorded history floor advances after
retention or capacity pruning, so deleted samples cannot be counted as misses. Capacity pressure
can shorten history. Active incidents and current alias, cadence and pause metadata survive
history pruning. SQLite can reuse freed pages while file size remains unchanged.

Version 1 gains a history floor and time index in one v2 transaction. Opening a store checks
integrity and supported versions. The backup API creates an independent copy. A corrupt or
unsupported store fails closed, and a validated backup can be opened explicitly. HACS, Recorder,
network services and Supervisor are outside the storage dependency chain. Milestone E owns paths,
host backup and single-worker lifecycle.

## Incidents and diagnostics

Incidents retain updates, acknowledgements, escalations and recovery. Maintenance suppresses
emission while retaining findings. Source removal, disablement and pause retire source faults
quietly. Confirmed or probable common failures require affirmative dependency evidence. They
can attach child incidents to one notifying parent while retaining child evidence. Equal
timestamps and shared names cannot establish causation.

The `ede_incident` v1 event carries timestamps, severity, source, fallback, affected inputs and
rules, impact and recovery status. Unknown evidence is null and error messages use fixed EDE
text. A local outbox persists events and supports retry with stable IDs within its retention
window. A destination may receive a retry after a successful send whose acknowledgement failed.
Use a deduplicating sink. No destination is configured by default. See the
[notification schema](../custom_components/ede/schemas/notification-v1.schema.json).

The JSON and text diagnostics use keyed aliases. They preserve safe primitives, recognised
syntax, bounded occurrence history and structured rule context. Arbitrary provider text and
sensitive fields are redacted. Rule definitions, dependency IDs, known constraints and
decision/execution implications can be attached without rule evaluation. Retention, depth and
size limits can trim detail. See the [synthetic export](../examples/diagnostics/unit-mismatch.synthetic.json)
and [diagnostic schema](../custom_components/ede/schemas/diagnostic-v1.schema.json).
