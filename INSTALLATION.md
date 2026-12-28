# Install or update EDE

Alpha 17 is an observation-only prerelease. Minimum Home Assistant Core: 2026.12.0. Take a complete backup and keep a copy outside the host before upgrading. Keep EDE connections disabled during the initial upgrade and verify existing inputs, mappings, rules, entity identities and history.

1. Open **Settings → Marketplace** and find Environmental Decision Engine. If needed, add the repository as an integration: https://github.com/Marc-dApice/environmental-decision-engine.
2. Enable prerelease versions, select **v0.1.0-alpha.17**, and verify the offered version before installing. Follow the restart prompt.
3. Open EDE in the sidebar and verify the displayed version, existing mapped entities and monitoring. Take another backup before configuring new features.

## Pilot LAN connections

Use trusted HA admin sessions and the same private IPv4 subnet. Do not expose the dedicated listener through port forwarding or external proxies. Both instances must run compatible Alpha 17. Pairing secrets are scoped EDE credentials, not HA access tokens.

1. On each EDE, open **Settings → EDE Connections** and create its identity. Note the receiver identity and LAN IP.
2. On the receiver enable LAN connections on its own private IP with listen port **0** (receive only).
3. On the sender enable LAN connections on its own private IP with an unused dedicated port (e.g. 8446). Select exactly the raw registered inputs you intend to share, enter the receiver identity/IP and create the pairing.
4. Copy the one-time pairing bundle privately into the receiver; verify the certificate SHA-256 fingerprint directly on the sender, then pair. Clear the bundle once entered. Do not share credentials through chat or support logs.
5. Refresh the receiver Connections page. Review the input specification, expected interval, original observation time and status, then accept each desired input. Map accepted inputs through the existing Input mappings page. Initially use a non-sensitive synthetic reading and verify disconnect/revoke before adopting more data.
6. To change the outbound share set select the connected receiver and save its share list. The receiver must review changed source specifications. To withdraw trust, revoke the relevant peer; old data is withheld. Pairing supports both directions independently.

New listener and polling are explicitly disabled after a cold HA restart. Config-entry reloads preserve intentional activation within the current HA session. Restore of a backup requires revoking/re-pairing and rotating credentials before enabling. Credentials and certificate expire within 90 days. Source age is not refreshed by repeat polling. Do not publish peer storage, configuration exports or credentials. This alpha does not support WAN access, mapped-output sharing or remote management.

## Rollback

Disable peer connections and revoke trust before reverting. Restore the complete matching pre-upgrade backup, including EDE configuration/history, if the new configuration is not backward compatible. See [rollback](ROLLBACK.md). For isolated manual recovery, verify `ede.zip` or the recovery ZIP against `SHA256SUMS`; do not overwrite an active installation without a tested backup.
