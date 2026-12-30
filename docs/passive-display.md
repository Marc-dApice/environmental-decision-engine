# Passive display evidence (offline candidate)

This optional feature is deliberately **not a decision input**. It does not
write Home Assistant state, publish MQTT messages, or alter existing raw v1
or mapped v2 control/observation semantics. The receipt is a local broker
receive time, not the physical device observation time or proof of airflow.

The existing TLS raw-snapshot request can optionally negotiate
`X-EDE-Display-Version: 1`. An upgraded sender wraps the unmodified v1
snapshot in a separately validated bounded display envelope; legacy requests
and legacy responders retain the existing raw contract. No additional port,
pairing, credentials, commands, wildcards, or endpoints are used. Existing
authentication, pin, address, rate, sequence, size, revision, accepted-share
and revoke gates remain; the display envelope is not passed to the decision
store. A malformed optional record is discarded, while a valid raw snapshot
is preserved.

The runtime supports an explicit private per-entry `passive_display` options
object (disabled/absent by default). The sender declares existing export peer
UUIDs and exact topic bindings with already-shared registered input ID,
physical registry ID, current spec revision, MQTT state topic and semantic
kind. The receiver declares exact existing importing peer and allowed input
IDs. An explicit local owner-reviewed commissioning step is required; no
automatic topic discovery or broad permission, no private household IDs in
repository. Configuration alone does not prove the supplied topic matches the
physical registry: review native device MQTT Info, exact state topic and
controller index. A user-facing configuration/preview workflow must be
approved and reviewed before using these options in production.

Only exact Actron-form state topics are subscribed via supported HA
`mqtt.async_subscribe`. Retained replay, wrong/invalid payload, stale/time
regression, disconnect and generation/teardown are excluded from current
status. Valid zero percentage is distinct from unknown. The receiver
presents cloud-reported values and original MQTT receipt age, or labelled
last-known values, with decision_eligible=false and can_animate=false.
Physical room mapping remains unverified. No state topic is ever published.

Acceptance: pure typed/scope validation; real isolated HA Core admin
WebSocket and TLS with a simulated MQTT callback boundary; exact bounded
loopback transport and revoke; native raw/mapped regression tests. Real isolated broker acceptance also passed with actual Home Assistant MQTT,
Paho 2.1.0 and aMQTT 0.12.2. The broker binds only loopback; the synthetic
publisher and native discovery use no production topics or credentials.
On Windows the isolated harness uses SelectorEventLoop and constrains
Paho's outbound ephemeral bind to loopback while retaining the network
audit hook. Retained replay, repeated identical live reports, true broker
disconnection/reconnect, TLS display-only transport, revoke and expiry
were exercised.

Reproduce with a separately provisioned, hash-verified HA test environment
containing its exact MQTT and Supervisor dependencies, plus a separate
aMQTT broker dependency directory; run
`scripts/accept_passive_display_broker.py <candidate-zip> --broker-dependencies <broker-site>`.
No runtime dependency on aMQTT is introduced. This is still an offline
candidate: reviewed owner activation/rollback, exact private scope and
release gates are separate.
