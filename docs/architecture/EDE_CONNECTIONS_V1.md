# EDE Connections — phase 1 contract

Status: portable protocol and loopback-only HTTPS reference transport locally implemented; no live endpoint, pairing or deployment authorised by this document.
Targets: current EDE sandbox Alpha 16 / HA Core 2026.12.2 and later production candidate for Core 2026.12.3.
Current production Alpha 8 must not be replaced without the normal owner-reviewed release gate.

## User-facing model

An EDE instance has a persistent random UUID, an owner-defined display name, and an independent
credential for each direction of each connection. An IP address is a route, never an identity.
Multiple peers may send to the same instance; one instance may share different subsets with many
peers. No hub, shared global secret, broadcast discovery, automatic trust or forwarding is
required. A connection is disabled by default until both owners confirm a pinned identity.

A new **EDE Connections** page has three sections:

- **Connections:** name, stable identity/fingerprint, LAN endpoint, inbound/outbound permissions,
  last successful sync/error, pairing, pause, rotate and revoke. Secrets never return to the UI.
- **Shared inputs:** registered local inputs selected per peer, with explicit attribute selection
  (none by default), type, units, update behavior/expected interval, and freshness. A single input
  may be shared with multiple peers, independently.
- **Incoming inputs:** filter/group by originating EDE, view identity, source specification and
  observation age, accept/reject individual inputs, choose local display name; approved incoming
  readings become normal registered input sources usable by mapping and calculations. Unaccepted,
  changed, stale, unavailable or revoked readings cannot silently influence a rule.

## Data plane v1

Phase 1 is read-only observation sharing; no remote editing, mapped-entity exports, rule execution,
service calls, HA credentials, config dumps or forwarding. A sender can only export selected
**locally originated registered inputs**. The incoming identity is the pair (origin UUID, input
identifier), not a name or entity_id. HA-facing IDs are derived from this identity and remain
stable through display-name changes. The original observation time is preserved; network receipt
or heartbeat does not refresh a measurement. Unknown and unavailable are null, never zero or false.

The initial LAN transport will be a bounded, versioned HTTPS snapshot exchange (draft OpenAPI contract: ede-peer-api-v1.openapi.yaml). The receiver
initiates a request to a configured private-LAN endpoint; the sender returns only the requesting
peer's explicit share set. This avoids opening inbound ports on the receiving HA, while still
sending initial/current values and updated specifications. A snapshot is complete for that peer;
a missing input revokes its current value. Each direction has its own randomly generated scoped
credential; enrollment pins the other instance identity and TLS certificate/CA, verifies route
and authorization, and must never use a broad HA administrative token. TLS verification required;
no plaintext HTTP, no redirects, no WAN, no auto-discovery or port forwarding in phase 1.
If existing HA has only HTTP, a verified TLS transport is a prerequisite rather than disabling
verification. Only canonical numeric RFC1918 IPv4 or ULA IPv6 HTTPS origins are accepted. Private addressing alone does not prove a local route: the adapter must verify the configured interface/subnet and restrict the listener to that interface and confirmed peer addresses. Reject public, multicast, link-local and loopback addresses in live LAN mode;
allow loopback only in isolated testing. Do not trust arbitrary forwarded source IP headers.

Wire payload v1 (JSON UTF-8, maximum 256 KiB, maximum 200 items, exact fields):
{version: 1, sender: uuid, receiver: uuid, sequence: positive int, readings: [
  {spec: {input_id, display_name, data_type, unit, allowed_values, update_behavior,
          expected_interval_seconds, maximum_age_seconds}, spec_revision: sha256,
   observed_at: RFC3339 UTC or null, status: available|unknown|unavailable, value: scalar|null,
   quality, provenance, timestamp_kind, confidence}
]}
The schema is packaged as connection-snapshot-v1.schema.json; the typed parser additionally checks uniqueness, type/value agreement, revision hash and trusted peer identity. The source computes the revision over canonical spec JSON. Send spec at connection/first sync and
every snapshot thereafter (bounded overhead, robust to dropped deltas). Changes to spec require
recipient review again, preserving local identity but withholding the value until accepted.
Per-peer monotonic sequence counters and last accepted sequence are persisted across reopen
by the reference SQLite store. The future HA adapter must protect these across restart. On lost state, require re-pairing rather than silently resetting replay protection.
Duplicate/out-of-order snapshots, unexpected sender/recipient, unsupported versions, invalid types,
oversized documents, duplicate identifiers, nonfinite values, far-future source timestamps or
malformed metadata are rejected atomically. No dynamic execution, arbitrary templates or URLs
from peer metadata. Imported values are never forwarded as local inputs.

Expected frequency is a source contract, not the network sync period; missing interval is
explicitly supported for event-driven/on-demand sources. The existing EDE metadata currently
records update frequency on source mappings, so the adapter must infer nothing: if multiple
mappings disagree, require the sender owner to choose an export specification.
Freshness is the stricter of the remote contract and local receiver policy; link health and
measurement freshness are separate. Source labels describe report versus measured evidence;
the wire includes quality, provenance, timestamp kind and explicit source confidence; the future adapter must preserve attribute-specific timestamps rather than
manufacture them.

## Reference transport checkpoint (Phase 1B1)

The reference transport deliberately refuses non-isolated stores and uses ephemeral loopback
ports only. Three synthetic identities and two actual TLS listeners exercise 1-to-many and
many-to-one concurrently. Owner-side methods enroll each direction separately: a receiver's
random 256-bit bearer credential is issued once, the sender stores only its digest, and the
receiver stores that credential with the independently verified certificate fingerprint and
certificate. TLS uses hostname/IP validation against the pinned certificate and verifies exact
leaf fingerprint during every connection before sending an Authorization header. Only the
snapshot GET is available; it rejects write methods, other routes and malformed authentication.
Authentication and rate limiting precede any source reads or allocation of a new sequence.

The private SQLite store explicitly provisions once; normal open never creates a missing DB.
Transactions atomically preserve sender/receiver sequence high-water marks, accepted input
specifications, sharing and per-direction revoke/rotation state. A pairing generation fences an
in-flight response from an older pairing. The receiver's confirmed approval is removed on
changes to specification or withdrawal. A failed transport invalidates current link eligibility
immediately; the last successful receipt is retained for diagnosis. For the reference, a
90-second link ceiling is separate from the stricter local and remote measurement-age ceilings.
The projected SourceReport retains original observation time, confidence, quality, provenance,
local identity, and the earliest valid-until bound. It has passed normal EDE registered-input
configuration expansion and SourceManager resolution without treating repeated polls as fresh data.

The isolated store contains synthetic credentials in the test temp directory and must not be
deployed as an unattended service. The real HA adapter must use restricted owner-only config
storage (including SQLite sidecars), exclude secrets and raw input data from diagnostics/logs,
protect backup and re-enrollment, and refuse automatic trust after a restore or lost state.
The reference only tests ordinary restart/reopen; rollback of an entire trusted database or
secret store is not cryptographically detected. Restore must require explicit peer disable and
re-pair/rotate before reuse. The native pilot now provides token expiry, bounded polling, an enabled IPv4 subnet check, native asynchronous transport/lifecycle, admin UI, and virtual input binding. Automatic certificate rollover and distinct-host LAN acceptance remain pending. An imported EDE source must bypass ordinary HA state listener
claims through a dedicated trusted adapter path; a forged HA entity cannot impersonate it.
This evidence is isolated and does not establish live deployment.

## Delivery sequence

1. **Phase 1A** portable identity/specification/snapshot model, scoped publish/receive,
   explicit local acceptance and freshness, synthetic multi-peer, malformed/replay/revocation tests.
2. **Phase 1B** persisted connection configuration, enrollment and credentials, authenticated
   HTTPS transport and diagnostics, integration lifecycle, isolated distinct HA Core instances.
3. **Phase 1C** Connections UI, per-peer share management, incoming entity approval and registration
   into EDE's normal input registry; validate both desktop/mobile and existing mappings/rules.
4. **Phase 1D** approved production candidate deployment and shared-sandbox trial: select specific
   non-sensitive production inputs, verify source types/timestamps/cadence, new and changed specs,
   disconnection and revocation, no control path; preserve existing sandbox mappings and trials.
   Backup each installation, prove rollback and regression before approving live rollout.
5. **Phase 2** map entities with explicit destination semantics (mapped or raw input), provenance
   and loop prevention; no automatic re-export.
6. **Phase 3** site-to-site encrypted transport, separately enrolled remote identities, no inbound
   public HA access; NAT traversal or private VPN as appropriate. No Nabu Casa dependency.
7. **Phase 4** separately authorized remote EDE administration, local owner revocation, auditable
   change requests, scoped capabilities and approval for sensitive changes. Not remote HA admin
   or full system management by virtue of a telemetry connection.

## Acceptance proof

Phase 1 complete only on real production-to-sandbox registered-input delivery after owner rollout
approval. Test 2->1 and 1->2 independently, duplicate entity names, independent share/revoke,
schema updates, stale/missing/false/zero, clock skew, restart/reconnect, unauthorized peer,
credentials rotation, rejected scope, TLS failures, replay across restarts, bounded retry/limits,
unload cleanup and no regression to local inputs or active rules. Existing production-to-sandbox
mirrors remain until equivalent native behavior is demonstrated; do not stop current trials.
No internet access, remote management, mapped sharing or physical commands in phase 1.
