# EDE v0.1.0-alpha.1 — Monitoring pilot

The D0 candidate connects EDE's portable source selection, reliability, redundancy, incidents
and diagnostics to Home Assistant. Add an empty instance, configure mappings with the native
selector and use the EDE sidebar to inspect results. The panel supports staged v1 activation,
restoring the previous revision and running separate short fault trials.

The managed package declares Home Assistant Core 2026.12.0 as its minimum. That version
passed the packaged workflow. Core 2026.11.3 passed secondary isolated testing. The
distribution includes `ede.zip`, a recovery ZIP, SHA-256 checksums and Apache-2.0 notices.

The alpha observes inputs and publishes read-only output. Rule evaluation and physical
execution are outside the pilot. Incident events and optional persistent notifications
stay in Home Assistant. Keep external EDE consumers observation-only.

Follow the [Marketplace installation guide](INSTALLATION.md) after publication. Take a
complete backup before [upgrading or restoring](ROLLBACK.md), then follow the
[pilot acceptance plan](PILOT_TEST_PLAN.md). Managed download, automation-editor
coverage, long-term statistics and sustained hardware testing remain open. See the
[D0 handover](docs/D0_HANDOVER.md).
