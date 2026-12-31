# EDE v0.1.0-alpha.25 - unpublished legacy export alias candidate

Optional owner-reviewed export alias for an existing immutable legacy registration. It creates only an outward wire identity for one existing recipient, preserving the original local source, registry, references and history. The source must be unique, native, enabled and match the reviewed revision. Sharing and recipient acceptance remain independent. Disable is permanent; no identity reuse or hidden duplicate. The optional generic display scope continues to require exact raw offer and provider approval; display evidence is never a decision input. No new network routes, control, application-specific code or dependency. Retain prior package and options before an approved upgrade; cold restart requires explicit existing LAN restoration. If reverting to Alpha24, the older package ignores the new alias option and cannot export legacy aliases, while existing canonical grants and local mappings remain unchanged. Do not delete alias tombstones when rolling back; preserve options for re-upgrade.

# EDE v0.1.0-alpha.24 - unpublished observation resilience candidate

Alpha24 adds bounded observation scheduling, original native receipt preservation, and a backward-compatible prunable-history index. It retains Alpha23 detached history and generic-only application boundary. No device control or app-specific scope.

This corrective candidate addresses responsiveness with a large local history. Current monitoring and EDE Connections no longer wait on historical summaries; history is computed on a separate, bounded SQLite snapshot, with explicit unavailable/busy results when its budget is exceeded. Existing exact admin approvals, pinned TLS identities, raw/mapped/display grants, observer provenance and consumer fail-closed checks remain unchanged. No schema migration, additional port, remote administration, application-specific policy or physical controls are introduced. Existing separated companion applications retain their configured EDE entry and revision. Preserve the previous exact package and backup before any separately approved installation; cold Core restart still requires explicit LAN connection restoration. Production recovery requires verification on the actual host, not inference from synthetic tests.

# EDE v0.1.0-alpha.22 - offline architecture candidate

This candidate removes application-specific control and policy from the distributable. The generic core publishes read-only versioned observations and arbitration. Legacy application settings remain opaque and visible for review; separate companion configuration and native output migration must be coordinated before installation. Optional display evidence uses a neutral provider contract and scoped raw peer envelope, not a device-specific subscription. No equipment controls or private household policy are included. Do not deploy until the standalone application and rollback are accepted and exact CI/publication scope is approved.

# EDE v0.1.0-alpha.21 - offline review candidate

Optional passive display and owner schedule eligibility remain disabled unless explicitly configured. Existing v1 and mapped peer behavior is unchanged. Display evidence never supplies rule inputs or proves physical airflow. The native control adapter is dormant, with no registered service, scheduler, arm entry point or import from the runtime. No automatic physical commands, manual override changes or deployment approval are included. Owner-reviewed configuration and physical commissioning are separate gates; no existing peer or owner setting is altered by installing alone.

Rollback: restore the previous exact document and explicit peer options before reverting to Alpha20; retain previous packaging and store backup. Never revert a live controller while commands are pending. This build is a review candidate, not approved for CI, release or installation.

# EDE v0.1.0-alpha.20 - unpublished candidate

This candidate combines a narrow raw-wire compatibility correction with explicit typed source transforms and opt-in mapped-peer exchange. The ordinary unmarked peer store remains v1 only. No device service, control adapter, actuator permission or remote management is added. Existing owner-policy snapshot and physical report freshness semantics are unchanged. A receiver-only pilot requires a separately reviewed copy migration and backup; rollback is allowed only while mapped state remains unused.

## Acceptance
Local and hosted gates must complete against the exact immutable archive before release. See the test suite, native Core acceptance and compatibility documentation.

# EDE v0.1.0-alpha.19 - unpublished candidate

Alpha19 is reserved for the small Alpha17-compatible owner-policy snapshot fix;
private Phase2 work has reserved Alpha18 and must merge this fix before a later
public version (Alpha20 or newer). This candidate has no Phase2 mapped protocol,
no actuator dispatcher, and is not published or approved for installation.

Existing configuration v1 and history storage are unchanged. The opt-in tag
`owner_policy_snapshot` applies only to individually reviewed, registry-pinned
`input_number`, `input_boolean`, or `input_select` native owner-configured
helpers. Samples are taken initially, after relevant native changes, and at
most once per minute otherwise; they are configuration evidence rather than
physical delivery. Unknown/restored placeholders and invalid identities are
withheld. No cached physical reading is seeded or refreshed. Existing documents
without the tag behave as before. Never label a physical sensor or template
derived from physical telemetry as an owner configuration source.

Approval and isolated sandbox validation are required before rollout. Preserve
exact previous package, document and native connection state. On rollback,
restore the original document before reverting Alpha17: its parser can retain
the opt-in tag but does not implement its behavior.

---

# EDE v0.1.0-alpha.17 — LAN Connections pilot

This cumulative prerelease includes the Alpha 9–16 registered-input, rule manager, summary, calculated-input, arbitration and Smart AC shadow improvements. Alpha 17 adds admin-owned read-only connections between EDE instances. Existing rules remain observation-only; no device actions are dispatched.

## EDE Connections

- Per-instance random identity and separately paired sender/receiver scopes, one-to-many and many-to-one.
- Explicit private IPv4 network/interface and port; no public discovery, internet or remote administration.
- 90-day scoped credentials, pinned TLS certificates, per-peer input share lists and revocation.
- Received source specification, type, unit, allowed values, source binding revision, source report time, expected cadence (when declared), quality and confidence. Changed specifications require fresh approval. Imported inputs cannot be re-exported.
- Accepted remote inputs appear in the ordinary EDE input registry and can be mapped. A synthetic HA entity with the reserved virtual ID cannot impersonate a peer.
- Connections start disabled on a cold Home Assistant restart. Owner must activate explicitly; after restoring a backup, revoke/re-pair before activation. Certificate renewal is an owner maintenance step and automated rollover is not implemented in this pilot.

## Verification boundaries

See the [project status](docs/PROJECT_STATUS.md) and [installation guide](INSTALLATION.md). The exact build has isolated Core and synthetic TLS evidence, not independent live household deployment. The initial production installation should keep peer connections disabled until the owner selects inputs and separately approves pairing. Existing telemetry and device controls do not change.

## Security review

EDE has no additional manifest package dependencies. The release test dependency inventory still reports four unique orjson advisories and Pillow CVE-2026-137940 in packages pinned by the supported Home Assistant Core baseline. This is an upstream dependency exposure, not an EDE patch or a clean audit. EDE parses peer snapshots with the Python standard library and does not process untrusted images. The CI advisory check is retained. No dependency overrides or advisory suppressions are included.
