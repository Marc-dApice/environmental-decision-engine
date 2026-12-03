# ADR 0005 — Component ownership and assurance history

Accepted for Milestone C.

Keep one Home Assistant integration and define component prefixes centrally. The Source
Manager retains its existing unique ID format. Other component keys include the owner and
stable output identity. A default name and entity-ID suggestion carry the owner. Explicit v1
names and IDs, and future registry customisations, retain their meaning.

Store portable assurance evidence in a dedicated SQLite history, separate from Recorder.
Persist named coverage epochs, observations, transport samples, source and input state
intervals, and a durable incident outbox. Confirm coverage through host ticks. Start a new epoch
after interruption, restart or an authorised cadence change. Historical state never seeds a
fresh Source Manager observation.

Health and diagnostics identify source evidence independently of physical control or policy
outcomes. Delivery reliability, telemetry request success, and resolved availability have
distinct denominators. Correlation needs affirmative dependency evidence. Redact diagnostic
exports through an allowlisted projection and keyed local aliases.

The future Home Assistant adapter owns workers, registry writes, event publication, runtime
scheduling and storage paths. The portable contracts remain usable under a synthetic clock.
