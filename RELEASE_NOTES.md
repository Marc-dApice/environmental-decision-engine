# EDE v0.1.0-alpha.2 — Setup and temperature statistics

This focused update makes the monitoring pilot easier to find and configure. Add EDE from
**Settings → Devices & services**, then open the administrator-only **EDE** sidebar panel. The
Input mappings view explains the workflow, shows an existing logical input's primary and backup
sources in priority order, and lets an administrator select another Home Assistant entity as a
fallback. Before saving, EDE identifies whether the resolved sensor is new or existing and shows
its name and entity ID.

Eligible instantaneous temperature outputs now carry Home Assistant's temperature device class
and measurement state class. The alpha.1 migration preserves configuration keys, registry
identity, user-assigned names and entity IDs, and existing Recorder history. It does not infer
metadata for unknown, accumulated or unit-incompatible inputs.

The corrected candidate also migrates the preserved `custom.external_temprature` contract found
in the released alpha.1 sandbox fixture and in entries already processed by the initial alpha.2
minor-v2 build. It retains that public misspelling and advances the entry to minor version 3 only
after compatible output and source units, descriptive temperature evidence and non-conflicting
publication metadata are established.

The managed package still declares Home Assistant Core 2026.12.0 as its minimum. Isolated
acceptance uses the exact released alpha.1 ZIP as the upgrade baseline and the exact candidate
ZIP for fresh-install and browser tests. The distribution includes `ede.zip`, a recovery ZIP,
SHA-256 checksums and Apache-2.0 notices.

EDE remains observation-only: it contains no generic service dispatcher or physical-command
path. External Home Assistant automations that consume EDE entities can independently have
physical consequences, so the pilot should use observation-only consumers.

Follow the [installation guide](INSTALLATION.md) only after the candidate is published. Take a
complete backup before [upgrading or restoring](ROLLBACK.md), then follow the
[pilot acceptance plan](PILOT_TEST_PLAN.md). Marketplace acceptance, sustained hardware use and
household acceptance remain separate evidence gates. See the [D0 handover](docs/D0_HANDOVER.md).
