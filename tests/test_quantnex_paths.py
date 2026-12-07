from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from quantnex_paths import get_user_data_dir, migrate_legacy_sqlite_database


def test_user_data_dir_honors_per_user_override(tmp_path, monkeypatch):
    configured = tmp_path / "private-user-data"
    monkeypatch.setenv("QUANTNEX_DATA_DIR", str(configured))

    result = get_user_data_dir(create=True)

    assert result == configured.resolve()
    for folder in ("database", "config", "backups", "logs", "updates", "exports", "cache"):
        assert (result / folder).is_dir()


def test_legacy_sqlite_migration_copies_data_and_keeps_original(tmp_path):
    legacy = tmp_path / "old-install" / "quantnex.db"
    destination = tmp_path / "profile" / "database" / "quantnex.db"
    legacy.parent.mkdir(parents=True)
    with sqlite3.connect(legacy) as connection:
        connection.execute("CREATE TABLE user_records (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO user_records(value) VALUES ('wallet-and-settings')")

    migrated_from = migrate_legacy_sqlite_database(destination, [legacy])

    assert migrated_from == legacy.resolve()
    assert legacy.is_file(), "migration must retain the original as a recovery copy"
    with sqlite3.connect(destination) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT value FROM user_records").fetchone()[0] == "wallet-and-settings"

    # A later launch must not overwrite a newer profile database with the old copy.
    with sqlite3.connect(destination) as connection:
        connection.execute("INSERT INTO user_records(value) VALUES ('newer-profile-data')")
    assert migrate_legacy_sqlite_database(destination, [legacy]) is None
    with sqlite3.connect(destination) as connection:
        values = [row[0] for row in connection.execute("SELECT value FROM user_records ORDER BY id")]
    assert values == ["wallet-and-settings", "newer-profile-data"]


def test_legacy_migration_does_nothing_without_a_source(tmp_path):
    destination = tmp_path / "profile" / "database" / "quantnex.db"
    assert migrate_legacy_sqlite_database(destination, [tmp_path / "missing.db"]) is None
    assert not destination.exists()
