# HACS / Marketplace packaging assessment

Assessment date: 2026-12-03

Current official integration repository requirements were reviewed at:

- <https://www.hacs.xyz/docs/publish/start/>
- <https://www.hacs.xyz/docs/publish/integration/>
- <https://contributors.home-assistant.io/core/integrations/manifest/>
- <https://contributors.home-assistant.io/marketplace/reference/repository-structure/>
- <https://contributors.home-assistant.io/marketplace/guides/releases/>

## Prepared

- Exactly one integration directory: `custom_components/ede/`.
- Required runtime foundation files are kept inside that directory.
- Root `hacs.json`, README, manifest, strings, translations, version metadata, a local
  brand icon and an integrated panel asset are present.
- Manifest domain/name/codeowner/documentation/issue tracker/version fields are present.
- The staged Home Assistant minimum is `2026.12.0`. The isolated secondary target is `2026.11.3`.
- Portable core has no runtime third-party dependencies.
- CI uses read-only permissions and pinned action commits. Local ZIPs pass extracted-package
  runtime checks on Core 2026.12.0. The distribution ZIP root contains integration files.

## Publication and actual managed acceptance

Core 2026.12.0 uses the built-in Marketplace for HACS-managed integrations. The package metadata
names the commit-produced `ede.zip`. Enable pre-releases when selecting the intended alpha.
The candidate is available for engineering review. Apache-2.0 is applied. Public visibility
awaits historical disclosure clearance, repository validation and release approval. See the
[D0 handover](D0_HANDOVER.md) and [installation guide](../INSTALLATION.md).

The authenticated owner listing confirmed the destination was available before it was
created privately.
Marketplace retrieval requires a public repository. Returning to private leaves previously
downloaded copies in circulation and blocks new retrievals.

## Name/domain collision evidence

At the recorded baseline, `homeassistant/components/ede` returned not found at Home Assistant Core
tag `2026.11.3`; an authenticated public GitHub code search found no `manifest.json` declaring an
exact `ede` domain; and the exact planned repository was absent from the 6,157-entry HACS default
integration list. These checks reduce obvious collision risk but cannot prove absence from private,
unindexed, or newly created repositories. Repeat before the first remote push and before release.

