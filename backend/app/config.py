"""QUANTNEX configuration with durable per-user storage outside the source tree."""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from pathlib import Path
from dotenv import load_dotenv

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from quantnex_paths import ensure_user_data_layout, get_user_data_dir, get_user_config_file

USER_DATA_DIR = ensure_user_data_layout(get_user_data_dir())
USER_ENV_FILE = get_user_config_file()
LEGACY_ENV_FILE = BACKEND_ROOT / ".env"

# The user profile copy wins. The old source-folder .env is read only as a
# one-time compatibility fallback for installations upgrading from older builds.
load_dotenv(USER_ENV_FILE, override=False)
load_dotenv(LEGACY_ENV_FILE, override=False)


def _sqlite_url(path: Path) -> str:
    return "sqlite:///" + path.resolve().as_posix()


def _migrate_legacy_database(destination: Path) -> None:
    """Copy (never move) a legacy SQLite DB into durable storage exactly once."""
    if destination.exists():
        return
    candidates = (
        BACKEND_ROOT / "quantnex.db",
        REPOSITORY_ROOT / "quantnex.db",
        REPOSITORY_ROOT / "data" / "quantnex.db",
        BACKEND_ROOT / "data" / "quantnex.db",
    )
    source = next((item for item in candidates if item.is_file() and item.resolve() != destination.resolve()), None)
    if source is None:
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".migration-tmp")
    temporary.unlink(missing_ok=True)
    try:
        # SQLite backup() includes committed WAL contents and is safer than a
        # plain copy when a previous app exit left -wal/-shm sidecar files.
        with sqlite3.connect(str(source), timeout=20) as source_db:
            source_db.execute("PRAGMA busy_timeout=20000")
            with sqlite3.connect(str(temporary), timeout=20) as target_db:
                source_db.backup(target_db, pages=256, sleep=0.05)
        with sqlite3.connect(str(temporary), timeout=20) as check_db:
            result = check_db.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError("Legacy QUANTNEX database failed SQLite integrity_check; original data was left untouched.")
        temporary.replace(destination)
        print(f"[DATA] Migrated legacy workspace database to durable user storage: {destination}", flush=True)
        print(f"[DATA] Original database was retained as a safety copy: {source}", flush=True)
    finally:
        temporary.unlink(missing_ok=True)


_default_database_values = {"sqlite:///./quantnex.db", "sqlite:///quantnex.db"}
_database_setting = os.getenv("DATABASE_URL", "").strip()
if not _database_setting or _database_setting in _default_database_values:
    DATABASE_PATH = USER_DATA_DIR / "database" / "quantnex.db"
    _migrate_legacy_database(DATABASE_PATH)
    DATABASE_URL = _sqlite_url(DATABASE_PATH)
    os.environ["DATABASE_URL"] = DATABASE_URL
else:
    DATABASE_URL = _database_setting

ENVIRONMENT = os.getenv("QUANTNEX_ENV", "development").lower()
SECRET_KEY = os.getenv("QUANTNEX_SECRET_KEY", "local-development-only-change-me")
CORS_ORIGINS = ["http://127.0.0.1:5500", "http://localhost:5500"]
AI_BASE_URL = os.getenv("AI_BASE_URL", "").rstrip("/")
AI_API_KEY = os.getenv("AI_API_KEY", "")
AI_MODEL = os.getenv("AI_MODEL", "")
TWELVE_DATA_API_KEY = os.getenv("TWELVE_DATA_API_KEY", "").strip()
FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "").strip()
QUANTNEX_MT5_ENABLED = os.getenv("QUANTNEX_MT5_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
QUANTNEX_MT5_GOLD_SYMBOL = os.getenv("QUANTNEX_MT5_GOLD_SYMBOL", "XAUUSD").strip() or "XAUUSD"

if ENVIRONMENT == "production" and SECRET_KEY == "local-development-only-change-me":
    raise ValueError("Set a strong QUANTNEX_SECRET_KEY in the per-user QUANTNEX config file.")
