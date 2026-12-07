# QUANTNEX persistent user data

QUANTNEX source files and personal workspace data are deliberately stored separately.

## Default locations

- Windows: `%LOCALAPPDATA%\QUANTNEX` (normally `C:\Users\<user>\AppData\Local\QUANTNEX`)
- macOS: `~/Library/Application Support/QUANTNEX`
- Linux: `$XDG_DATA_HOME/QUANTNEX`, or `~/.local/share/QUANTNEX`
- Optional override: set `QUANTNEX_DATA_DIR` before launching QUANTNEX.

The Windows location is per Windows account. QUANTNEX does not use the shared `C:\ProgramData` directory for personal wallets, bot credentials, or private settings.

## Stored data

- `database/quantnex.db`: workspace database (wallet ledger, trade journal, goals, Telegram connection/preferences, saved strategies and other backend records).
- `config/.env`: local provider configuration and the encryption key used for stored integration secrets.
- `backups/`: verified SQLite backups and SHA-256 manifests.
- `logs/`: launcher diagnostics.
- `updates/`: updater state, update requests/status and cached GitHub metadata.
- `exports/` and `cache/`: reserved for user exports and local cache data.

Browser-only state such as chart display preferences and the journal's recovery copy may also remain in the browser profile. Core journal records are synchronized to the local database; price alerts are synchronized to the database while retaining a browser recovery copy.

## Upgrade and reinstall behavior

On first startup after this change, QUANTNEX checks the previous install's default SQLite locations and copies a legacy database into the per-user directory using SQLite's backup API. It checks database integrity before accepting the copy and never deletes the original database. Existing `backend/.env` is copied into the per-user config directory when no newer per-user config exists, preserving the existing encryption key and provider settings. Existing in-installation database backups are copied into the new backup directory.

The launcher, local Web server, backend, and source updater all resolve the same per-user directory, so changing the source folder or reinstalling the source does not change the data location. The updater excludes data/config/backup directories and environment files from source replacement.

## Important

Do not manually delete `%LOCALAPPDATA%\QUANTNEX` if you want to keep the workspace. Uninstalling or deleting the source folder does not intentionally delete this directory. To move data to another computer, use a verified QUANTNEX database backup and separately transfer the local config/secret key securely; encrypted integration credentials cannot be decrypted without the original key.
