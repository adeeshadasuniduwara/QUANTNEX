"""QUANTNEX configuration with durable per-user storage outside the source tree."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from dotenv import load_dotenv

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from quantnex_paths import ensure_user_data_layout, get_user_data_dir, get_user_config_file, migrate_legacy_sqlite_database

USER_DATA_DIR = ensure_user_data_layout(get_user_data_dir())
USER_ENV_FILE = get_user_config_file()
LEGACY_ENV_FILE = BACKEND_ROOT / ".env"

# Preserve legacy secrets even when the backend is launched directly without
# the standard bootstrap/launcher path.
if not USER_ENV_FILE.exists() and LEGACY_ENV_FILE.is_file():
    USER_ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LEGACY_ENV_FILE, USER_ENV_FILE)
    if os.name != "nt":
        try:
            USER_ENV_FILE.chmod(0o600)
        except OSError:
            pass

# The user profile copy wins. The old source-folder .env is read only as a
# one-time compatibility fallback for installations upgrading from older builds.
load_dotenv(USER_ENV_FILE, override=False)
load_dotenv(LEGACY_ENV_FILE, override=False)


def _sqlite_url(path: Path) -> str:
    return "sqlite:///" + path.resolve().as_posix()


def _migrate_legacy_database(destination: Path) -> None:
    """Copy a legacy SQLite DB into durable storage and retain the original."""
    candidates = (
        BACKEND_ROOT / "quantnex.db",
        REPOSITORY_ROOT / "quantnex.db",
        REPOSITORY_ROOT / "data" / "quantnex.db",
        BACKEND_ROOT / "data" / "quantnex.db",
    )
    source = migrate_legacy_sqlite_database(destination, candidates)
    if source is not None:
        print(f"[DATA] Migrated legacy workspace database to durable user storage: {destination}", flush=True)
        print(f"[DATA] Original database was retained as a safety copy: {source}", flush=True)


_default_database_values = {"sqlite:///./quantnex.db", "sqlite:///quantnex.db"}
_database_setting = os.getenv("DATABASE_URL", "").strip()
if not _database_setting or _database_setting in _default_database_values:
    DATABASE_PATH = USER_DATA_DIR / "database" / "quantnex.db"
    _migrate_legacy_database(DATABASE_PATH)
    DATABASE_URL = _sqlite_url(DATABASE_PATH)
    os.environ["DATABASE_URL"] = DATABASE_URL
elif _database_setting.startswith("sqlite:///"):
    _configured_path = Path(_database_setting[len("sqlite:///"):].split("?", 1)[0]).expanduser()
    if str(_configured_path) != ":memory:" and not _configured_path.is_absolute():
        _legacy_path = (Path.cwd() / _configured_path).resolve()
        DATABASE_PATH = USER_DATA_DIR / "database" / _legacy_path.name
        migrate_legacy_sqlite_database(DATABASE_PATH, (_legacy_path,))
        DATABASE_URL = _sqlite_url(DATABASE_PATH)
        os.environ["DATABASE_URL"] = DATABASE_URL
    else:
        # Explicit absolute database locations and in-memory test databases are
        # respected; only relative install-bound paths are relocated.
        DATABASE_URL = _database_setting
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
