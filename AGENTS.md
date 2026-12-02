# Repository instructions for coding agents

These instructions apply throughout this repository.

## Authority and safety boundaries

- Keep the initial release observation-only. Do not add a production physical-command
  dispatcher, call real device actions, or imply that a recommendation caused a device state.
- Do not access production Home Assistant, household networks, live providers, EVChargo
  Connect, automations, or Node-RED unless the owner gives separate explicit authority.
- Use only synthetic entity IDs, fixtures, credentials, and environmental observations in this
  repository.
- Do not create or change a remote repository, push, release, change visibility, select a
  licence, or submit to the Marketplace/HACS without the applicable owner approval.

## Canonical Home Assistant standards

At the start of every Home Assistant-related development session:

1. Resolve the default branch of
   `https://github.com/Marc-dApice/home-assistant-development-skill` to a commit SHA.
2. Read `skills/home-assistant-development/SKILL.md` at that exact SHA.
3. Follow its routing and read only the relevant references from the same SHA.
4. Record the SHA, selected references, target Home Assistant version, and evidence boundaries
   in the session handover or project status.

Never substitute a moving branch URL. A verified cache may be used only with explicit stale
version disclosure as required by the loader skill.

## Architecture and contracts

- `custom_components/ede/core/` is portable Python and must not import `homeassistant`.
- Keep Home Assistant lifecycle, entities, storage, and frontend code outside the portable core.
- Keep observation/decision logic separate from future execution adapters.
- Treat logical input identifiers, reason codes, configuration versions, event schemas, entity
  semantics, and storage migrations as versioned public contracts.
- Preserve unknown and unavailable independently from zero, false, and valid categorical values.
- Prefer immutable decision and observation snapshots; never assume independently updated HA
  states are atomic.
- Validate imported configuration before activation. Do not support arbitrary Python, shell,
  templates, or unrestricted expressions in policies.

## Evidence and handover

- Derive tests from requirements and failure modes. Label unit, mocked, isolated-HA, live API,
  automatically observed device, and owner-observed physical evidence separately.
- Report exact commands, tool/runtime versions, results, skipped checks, and unverified layers.
- Keep `docs/MILESTONES.md` and `docs/PROJECT_STATUS.md` current after material work.
- Do not claim an unimplemented milestone or HACS/Marketplace eligibility from static checks.

