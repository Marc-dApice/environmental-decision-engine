# Project status

## Alpha 17 — EDE Connections (28 December 2026)

The native LAN pilot implements persistent identities, explicit per-peer registered-input export/acceptance, pinned HTTPS, source specification revision checks, expiry and revocation. The local address must be an enabled private IPv4 interface; the peer must use the selected subnet. A dedicated authenticated read-only endpoint is disabled until an administrator explicitly enables it. Import pathways use virtual inputs and cannot be forged through ordinary HA state reports. No remote administration or physical command support.

Evidence: portable core regression suite, asynchronous native TLS tests and separate persistent loopback reference tests (multiple peers, different share permissions, revocation). Isolated HA Core 2026.12.0 acceptance uses two real config entries, actual HTTPS, SQLite and admin WebSocket, synthetic raw source and mapped value, source impersonation protection, config reload, revoke and cleanup. The physical LAN boundary and HA client session are isolated fixture inputs. Alpha 8 package-to-Alpha 17 upgrade verified original source registration, mapping, registry UID and fresh source; listener remains disabled. Actual distinct-host and household trial are not yet verified. The release is not a claim of production installation or Marketplace discovery.

Canonical development standards: 9c6e836204daa8c6b483e9d3c8082b0f7c9f3da2. Python 3.14.11, HA Core 2026.12.0, frontend 20261125.4. Independent application release, managed download and live installation checkpoints remain separate.

Dependency scan: nine advisory rows in two HA-pinned packages (four unique orjson advisories and Pillow CVE-2026-137940). No EDE manifest package dependencies, no suppression, no claim of advisory-free CI. EDE uses stdlib JSON for peer payloads and does not process untrusted images. Upstream remediation remains independent of this integration update.
