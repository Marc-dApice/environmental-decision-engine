# EDE v0.1.0-alpha.1 candidate

The D0 candidate connects EDE's portable source selection, reliability, redundancy, incidents
and diagnostics to Home Assistant. Add an empty instance, configure mappings with the native
selector and use the EDE sidebar to inspect results. The panel supports staged v1 activation,
restoring the previous revision and running separate short fault trials.

The packaging target is Core 2026.12.0. The prepared distribution consists of `ede.zip`,
a recovery ZIP and SHA-256 checksums. No release has been published. Review the
[validation and remaining work](docs/D0_HANDOVER.md) before approving publication.

The alpha observes inputs and publishes read-only output. Rule evaluation and physical
execution are outside the pilot. Incident events and optional persistent notifications
stay in Home Assistant. Keep external EDE consumers observation-only.
