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

1. In Marketplace, open EDE and use version selection or re-download to select a compatible
   version. Restart Core.
2. If no compatible version is available or storage changed incompatibly, stop Core and
   restore the pre-upgrade backup together with its corresponding runtime.
3. Verify configured inputs, entity IDs, recent history, incidents and genuine new reports.

Version rollback alone leaves database and configuration versions in place. The first
published alpha cannot exercise a previous Marketplace version until another release exists.
The panel can independently preview and restore the previous mapping revision.
