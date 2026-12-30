# EDE Connections Phase 2: mapped-entity exchange

Status: isolated portable candidate, not wired into the production or sandbox
Home Assistant integration. Disposable loopback TLS listeners only; no live configuration changes.
Target the existing Alpha 17 / HA Core 2026.12.2 and 2026.12.3 installation
contract. Phase 1 distinct-host transport and registry registration remain
independent; an actual fresh Phase 1 reading remains an acceptance gate.

## Owner workflow

On EDE Connections, choose a peer, then **Shared entities**:
- Registered inputs (existing Phase 1), or mapped entities (Phase 2).
- A mapped export is the resolved canonical value after source selection, unit
  conversion, quality checks and conflict handling, not a copy of its local
  Home Assistant sensor or the underlying mappings, rule definitions or secrets.
- Each share shows its type, unit, allowed options, expected source cadence,
  maximum age, measurement kind and scope, plus the current quality.
- Each peer has its own explicit selection; no wildcard sharing. A mapping
  configuration or specification change is a new reviewed revision. No forwarding.

Under **Incoming entities**, filter by originating EDE (name and pinned identity),
  kind, approval and freshness. For a mapped offer, choose:
1. **Receive as input**: register a virtual read-only source in normal Inputs;
   the owner can subsequently perform local source mapping.
2. **Receive as mapped entity**: preview a new local registered peer binding,
   logical contract and one-to-one source mapping using the sender's canonical
   unit, type, options and bounds. This gives a locally managed mapped reading
   eligible for local rules. No remote rules or source priority policy copied.
   Assign a new peer-specific measurement scope; do not silently merge with any
   existing logical entity or physical scope. Owner reviews exact spec and
   destination before activation. Preserve user-visible IDs on rename; semantic
   type, units or measurement change requires explicit migration or a new ID.

Changing a destination, accepting a revised spec or mapping onto an existing
logical entity needs explicit local preview/confirmation and validated config
revision. Approval must be atomically tied to that exact activation; an
unapplied draft must not authorize existing mappings. The prototype stages a
candidate only; no service call, rule or equipment action is performed.

## Portable candidate

- A separate v2 mapped-only snapshot (not v1 raw-input traffic), exact field
  validation, authenticated sender/receiver identity supplied by transport,
  bounded JSON and item count, monotonic per-peer sequence.
- Stable identity is (origin UUID, kind=mapped, originating logical ID),
  never the display name. Destination ID uses a kind-separated hash, so
  a raw input cannot collide even if its name matches an internal alias.
- Each spec carries canonical typed value contract, allowed values, expected
  update behavior and interval, maximum age, measurement semantics, scope, kind,
  bounds and a fingerprint of relevant local source mappings and logical
  contract. No raw upstream entity IDs, credentials or configuration are shared.
  Full specification revision is a hash over canonical spec JSON.
- Snapshot contains original selected reading timestamp, value/status,
  provenance, quality, confidence and actual source-valid-until deadline.
  Trusted HA native report time is permitted only when supplied from the same
  exact selected-source snapshot; no poll-time, publication-time or restart
  substitutes. Provider timestamp takes precedence. Unknown time, stale,
  conflict, unavailable or ambiguous cadence withholds the offer/value.
- Per-peer receiver acceptance chooses raw input or mapped destination and
  maximum age. Receiver freshness is the strictest source deadline, local max
  age and 90-second link ceiling. Repeat delivery cannot refresh measurement
  age or extend the same observation's deadline. A bad or replayed payload
  invalidates link eligibility, not the existing configuration. A withdrawal,
  revision change (including change and revert) or revoke removes approval.
- Export refuses EDE, imported, calculated, template/group or known dependent
  mappings; this prevents obvious loops and laundering through a local mapping.
  No forwarding, including into a future UAT receiver. HA adapter must validate
  real registry and upstream provenance rather than trust entity name hints.
  Computed mapped entities require a separate reviewed lineage design, as do
  indirect derived HA sources whose origin cannot be established.
- The first prototype conservatively withholds a peer on backwards source
  timestamp or conflicting same-time value. A legitimate fallback may have an
  older valid observation than the last selected source. Before supporting that
  live, design source-lineage identity, monotonic per-source evidence and
  selection epochs, and test the receiver's existing SourceManager replay
  behavior without manufacturing fresh timestamps. Until then use an explicit
  limited single-source test.

## Remaining implementation and gates

1. Durable mapped shares, acceptance/activation transaction, sequences and
   high-water state in the existing peer store, bounded retention, generation
   fences, reboot/restore/revoke/credential expiry. Never treat a full DB restore
   as a trustworthy replay reset; require re-pair. The isolated durable checkpoint
   is now tested; native config atomicity, backup and restore gate remain.
2. Separate opt-in versioned mapped read route/capability on the existing
   encrypted LAN transport. No new network ports or automatic upgrade of v1
   peers. Existing v1 listener and raw share behavior byte-compatible; v2
   is a separate opt-in bound to the same independently pinned per-peer credentials. TLS negative,
   unauthorized, mixed-version, one-to-many and many-to-one transport tests.
3. Native HA worker snapshot integration: capture result and source evidence
   together after resolution, verify source registry/provenance, invalidate on
   disconnect or contract change, never use the published sensor as an alias.
   Bound output history and timeouts; test two Core instances with actual
   registered/mapped entities, original timestamps and rules, no physical
   actions. Test actual frontend desktop and mobile and config refresh.
4. EDE Connections UI and native config preview/activation: peer-specific
   shared/received groups, destination selection, specification review, changed
   spec/revoke state, separate link versus source age, clear error states.
5. Exact-artifact upgrade/backward compatibility, backup and rollback; separate
   sandbox approval, followed by separate production approval. Phase 1 pilot
   remains unmodified; no live action to generate a fresh reading.
6. Future production-like UAT has separate HA/EDE identity, address,
   certificate and credential with explicit independent share allowlists, a
   sanitized offline clone, isolated actuation/notifications and no provision
   until owner chooses. WAN and remote administration remain later phases.

## Acceptance slice completed locally

Portable tests use synthetic source-manager configuration and actual resolved
normalized evidence, strict v2 wire parser, peer-specific selection, draft
configuration loader and normal SourceManager receiver resolution, not a mocked
mapping engine. Validate 0, false and categorical/text values, independent
1-to-many and many-to-1, equal names, local draft mapping, spec changes,
mixed-version rejection, timestamp/expiry, missing/invalid data, no forwarding,
malformed payload, replay, disconnect and revoke.

29 December: isolated additive SQLite v2 store and real pinned TLS loopback
route now tested. Existing v1 database metadata, raw shares, approval, sequence
and route remain independent. v2 export requires explicit per-peer scope and
current credential hash, v2 receive requires explicit current pairing-version
consent, and checkpoint stores replay/evidence watermarks and pending/approved
review plans. Rotation/revoke invalidates v2 data and approval; sequence survives.
Three disposable peers validated mapped many-to-one/one-to-many selection,
no forwarding, and old v1-only peer (404) without fallback or raw-link failure.
No production/sandbox database migration, actual HA configuration activation,
HA-native HTTP adapter or UI test has been conducted. No release prepared.

Reference standard: HA development skill revision
9c6e836204daa8c6b483e9d3c8082b0f7c9f3da2 retrieved from default branch
28 Dec 2026. Selected entity, security and quality-testing requirements.
