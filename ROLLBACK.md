# Rollback and history recovery

Take a complete Home Assistant backup before changing the runtime. Verify the backup contains
`.storage/core.config_entries`, the entity registry and `.storage/ede_history/`. EDE keeps
configuration, its previous confirmed revision and compatibility signatures in the config entry.
The serial SQLite worker stores evidence under `.storage/ede_history/<entry_id>.sqlite3`.
The portable SQLite backup API is independently tested.

Use a Core-stopped backup for manual copying. Keep the database and any journal files together.
Keep the config entry identity with its database and registry to preserve user names. If
storage reports corruption, retain the original file and restore from a known good backup.
EDE surfaces the storage error instead of silently starting a replacement database.

1. If an update needs to be rolled back, restore the complete pre-upgrade Home Assistant
   backup, including the matching EDE runtime and storage. Follow the
   [Marketplace rollback guidance](https://www.home-assistant.io/integrations/marketplace/#installing-another-version).
2. For manual recovery, stop Core and restore the backup together with its corresponding
   runtime. Start Core after restoring the matching data and registry.
3. Verify configured inputs, entity IDs, recent history, incidents and genuine new reports.

Marketplace's **Install another version** is for selecting an available version during
installation. Alpha.2 advances the config-entry minor version. An in-place runtime downgrade
to alpha.1 is not an accepted rollback path; restore the complete pre-upgrade backup so the
runtime, config entry, registry and Recorder database remain a matched set. The panel can
independently preview and restore the previous mapping revision, but that is not a software
rollback.
