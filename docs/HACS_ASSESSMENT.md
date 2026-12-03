# HACS / Marketplace packaging assessment

Assessment date: 2026-12-02

Current official integration repository requirements were reviewed at:

- <https://www.hacs.xyz/docs/publish/start/>
- <https://www.hacs.xyz/docs/publish/integration/>
- <https://contributors.home-assistant.io/core/integrations/manifest/>

## Prepared

- Exactly one integration directory: `custom_components/ede/`.
- Required runtime foundation files are kept inside that directory.
- Root `hacs.json`, README, manifest, strings, translations, and version metadata exist.
- Manifest domain/name/codeowner/documentation/issue tracker/version fields are present.
- The staged Home Assistant minimum is `2026.12.0`. The isolated secondary target is `2026.11.3`.
- Portable core has no runtime third-party dependencies.
- CI skeleton uses read-only permissions and pinned action commit SHAs.

## Blocking release readiness

- No native config flow or Home Assistant runtime setup exists; `config_flow` is deliberately
  false.
- No isolated Home Assistant install/setup/reload/unload test has been performed.
- No brand `icon.png` exists or has owner-approved redistribution provenance.
- No owner-selected OSI licence exists.
- The proposed repository is not public and was not created or modified in this increment.
- No release ZIP, checksum, exact-artifact install/upgrade/rollback evidence, or observed remote CI
  exists.
- HACS/Marketplace validation has not been run against a remote repository.
- Documentation is foundation-level and does not yet describe a usable integration UI.

Therefore the repository is **not HACS/Marketplace ready and not ready for installation review**.
The Python wheel/sdist build is a development packaging check, not the future integration release
artifact.

## Name/domain collision evidence

At the recorded baseline, `homeassistant/components/ede` returned not found at Home Assistant Core
tag `2026.11.3`; an authenticated public GitHub code search found no `manifest.json` declaring an
exact `ede` domain; and the exact planned repository was absent from the 6,157-entry HACS default
integration list. These checks reduce obvious collision risk but cannot prove absence from private,
unindexed, or newly created repositories. Repeat before the first remote push and before release.

