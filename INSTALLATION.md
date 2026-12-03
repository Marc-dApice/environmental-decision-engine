# Install or update EDE

The intended pilot is `v0.1.0-alpha.1` on Core 2026.12.0. Follow these steps after publication
and separate managed download acceptance. The intended household also runs Supervisor
2026.11.0 and HA OS 18.5 on a Raspberry Pi 5. EDE depends on Core and its built-in integrations.

1. Take a complete Home Assistant backup and keep a copy outside the host.
2. As a Home Assistant administrator, open **Settings → Marketplace → Add from link**.
   Connect GitHub through its device sign-in prompt to add the repository and receive updates.
3. Enter `https://github.com/Marc-dApice/environmental-decision-engine` and select **Add**.
   If Marketplace asks for the content type, select **Integration**. The repository must
   be public during managed retrieval.
4. Open EDE in Marketplace, turn on **Pre-release**, then select and verify
   `v0.1.0-alpha.1` in the install dialog. Confirm the actual alpha-only listing after publication.
5. Install EDE and follow any restart prompt in **Settings → System → Repairs**. Complete the
   setup page when it opens. If it is closed, use **Settings → Devices & services → Add
   integration → Environmental Decision Engine**. Name the instance and finish empty setup.
6. In **Configure → Add a source mapping**, select an existing entity. Set the input ID,
   type, measurement scope, units, freshness and the expected cadence where known.
   Check semantic verification only when the source measures the declared input.
7. Open **EDE → Resolved entities** and copy the resolved ID into an ordinary read-only dashboard.
   Add a suitable fallback using the same logical input, scope and type. A lower priority number
   makes a mapping preferred.
8. Use Marketplace for upgrades and reinstallation. Keep a pre-update backup and review
   storage compatibility before restarting. See [rollback](ROLLBACK.md).

Core 2026.11 and later use the built-in successor to HACS. See the official
[Marketplace instructions](https://www.home-assistant.io/integrations/marketplace/),
[integration guide](https://contributors.home-assistant.io/marketplace/guides/integrations/)
and [version guide](https://contributors.home-assistant.io/marketplace/guides/releases/).

The full configuration export under **Settings** is private. **Diagnostics** offers separate
redacted JSON and text reports. Keep external consumers observation-only.

## Recovery ZIP

Use the recovery ZIP for isolated validation or recovery. Verify its SHA-256 against
`SHA256SUMS`. With Core stopped, extract `custom_components/ede/` into the configuration root.
Keep `.storage` outside the integration directory. Use Marketplace for normal installation.
