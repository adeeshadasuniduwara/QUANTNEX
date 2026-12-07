"""Stable per-user QUANTNEX storage paths, independent of install/source location.

Windows default: %LOCALAPPDATA%\\QUANTNEX. This deliberately avoids
ProgramData so one Windows account cannot accidentally share another user's
wallet, bot tokens, settings, journals, or database.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

APP_FOLDER_NAME = "QUANTNEX"


def get_user_data_dir(*, create: bool = False) -> Path:
    """Return the durable per-user data root, honoring an explicit override."""
    override = os.environ.get("QUANTNEX_DATA_DIR", "").strip()
    if override:
        root = Path(override).expanduser()
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        root = (Path(base) if base else Path.home() / "AppData" / "Local") / APP_FOLDER_NAME
    elif os.sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / APP_FOLDER_NAME
    else:
        base = os.environ.get("XDG_DATA_HOME", "").strip()
        root = (Path(base) if base else Path.home() / ".local" / "share") / APP_FOLDER_NAME

    root = root.expanduser().resolve()
    if create:
        ensure_user_data_layout(root)
    return root


def ensure_user_data_layout(root: Path | None = None) -> Path:
    """Create private, predictable directories for durable app data."""
    root = (root or get_user_data_dir()).expanduser().resolve()
    for name in ("database", "config", "backups", "logs", "updates", "exports", "cache"):
        path = root / name
        path.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                path.chmod(0o700)
            except OSError:
                pass
    if os.name != "nt":
        try:
            root.mkdir(parents=True, exist_ok=True)
            root.chmod(0o700)
        except OSError:
            pass
    return root


def get_user_config_file(*, create: bool = False) -> Path:
    root = get_user_data_dir(create=create)
    return root / "config" / ".env"



def migrate_legacy_sqlite_database(destination: Path, candidates: tuple[Path, ...] | list[Path]) -> Path | None:
    """Copy the first valid legacy SQLite database without deleting its source."""
    destination = destination.expanduser().resolve()
    if destination.exists():
        return None
    source = next(
        (Path(item).expanduser().resolve() for item in candidates
         if Path(item).expanduser().is_file()
         and Path(item).expanduser().resolve() != destination),
        None,
    )
    if source is None:
        return None

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".migration-tmp")
    temporary.unlink(missing_ok=True)
    try:
        # SQLite backup() safely captures committed WAL contents too.
        with sqlite3.connect(str(source), timeout=20) as source_db:
            source_db.execute("PRAGMA busy_timeout=20000")
            with sqlite3.connect(str(temporary), timeout=20) as target_db:
                source_db.backup(target_db, pages=256, sleep=0.05)
        with sqlite3.connect(str(temporary), timeout=20) as check_db:
            result = check_db.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError("Legacy QUANTNEX database failed SQLite integrity_check; original data was left untouched.")
        os.replace(temporary, destination)
        return source
    finally:
        temporary.unlink(missing_ok=True)
