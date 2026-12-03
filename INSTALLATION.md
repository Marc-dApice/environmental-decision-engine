# Install or update EDE

The intended pilot is `v0.1.0-alpha.1` on Core 2026.12.0. Follow these steps after publication
and separate managed download acceptance. The intended household also runs Supervisor
2026.11.0 and HA OS 18.5 on a Raspberry Pi 5. EDE depends on Core and its built-in integrations.

1. Take a complete Home Assistant backup and keep a copy outside the host.
2. In **Settings → Marketplace**, enable custom repositories and connect GitHub if prompted.
3. Add `https://github.com/Marc-dApice/environmental-decision-engine` as a custom **Integration**
   repository. The repository must be public during managed retrieval.
4. Open EDE in Marketplace, enable pre-release versions and select `v0.1.0-alpha.1`.
   Verify the displayed version before proceeding. Confirm actual labels and whether the
   alpha-only repository appears after publication.
5. Install EDE, restart, and use **Settings → Devices & services → Add integration →
   Environmental Decision Engine**. Name the instance and finish empty setup.
6. In **Configure → Add a source mapping**, select an existing entity. Set the input ID,
   type, measurement scope, units, freshness and the expected cadence where known.
   Check semantic verification only when the source measures the declared input.
7. Open **EDE → Resolved entities** and copy the resolved ID into an ordinary read-only dashboard.
   Add a suitable fallback using the same logical input, scope and type. A lower priority number
   makes a mapping preferred.
8. Use Marketplace for upgrades and reinstallation. Keep a pre-update backup and review
   storage compatibility before restarting. See [rollback](ROLLBACK.md).

Core 2026.11 and later use the built-in successor to HACS. See the official
[integration guide](https://contributors.home-assistant.io/marketplace/guides/integrations/)
and [version guide](https://contributors.home-assistant.io/marketplace/guides/releases/).

The full configuration export under **Settings** is private. **Diagnostics** offers separate
redacted JSON and text reports. Keep external consumers observation-only.

## Recovery ZIP

Use the recovery ZIP for isolated validation or recovery. Verify its SHA-256 against
`SHA256SUMS`. With Core stopped, extract `custom_components/ede/` into the configuration root.
Keep `.storage` outside the integration directory. Use Marketplace for normal installation.
