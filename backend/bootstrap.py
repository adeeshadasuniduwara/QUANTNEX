"""QUANTNEX first-run setup using a durable per-user config/data directory."""
from __future__ import annotations

from pathlib import Path
import secrets
import shutil
import sys

from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parent
REPOSITORY_ROOT = ROOT.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from quantnex_paths import ensure_user_data_layout, get_user_config_file, get_user_data_dir

USER_DATA_DIR = ensure_user_data_layout(get_user_data_dir())
ENV_FILE = get_user_config_file()
LEGACY_ENV_FILE = ROOT / ".env"
EXAMPLE_FILE = ROOT / ".env.example"


def _legacy_database_exists() -> bool:
    return any(path.is_file() for path in (
        ROOT / "quantnex.db",
        REPOSITORY_ROOT / "quantnex.db",
        REPOSITORY_ROOT / "data" / "quantnex.db",
        ROOT / "data" / "quantnex.db",
    ))


def prepare_environment() -> None:
    """Keep secrets outside the install folder and preserve an existing key."""
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not ENV_FILE.exists():
        if LEGACY_ENV_FILE.is_file():
            shutil.copy2(LEGACY_ENV_FILE, ENV_FILE)
            print(f"[DATA] Preserved existing backend/.env in {ENV_FILE}", flush=True)
        elif EXAMPLE_FILE.exists():
            shutil.copy2(EXAMPLE_FILE, ENV_FILE)
        else:
            raise RuntimeError("backend/.env.example is missing; cannot create local configuration.")

    values = dotenv_values(ENV_FILE)
    current = (values.get("QUANTNEX_SECRET_KEY") or "").strip()
    if not current or current == "local-development-only-change-me" or current.startswith("replace-with-"):
        # Older manual launches could create encrypted preferences using the
        # historical fallback key without ever running bootstrap. Preserve
        # decryptability when an old database exists but no old .env was found.
        if _legacy_database_exists():
            # If an old database exists, keep the exact old key value (including
            # a historical placeholder) rather than invalidating encrypted bot/API credentials.
            new_key = current or "local-development-only-change-me"
            print("[DATA] Preserving the existing encryption key for the legacy workspace database.", flush=True)
        else:
            new_key = secrets.token_urlsafe(48)
            print("[DATA] Created a strong QUANTNEX secret key in the per-user config directory.", flush=True)

        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
        replaced = False
        output = []
        for line in lines:
            if line.strip().startswith("QUANTNEX_SECRET_KEY="):
                output.append("QUANTNEX_SECRET_KEY=" + new_key)
                replaced = True
            else:
                output.append(line)
        if not replaced:
            output.append("QUANTNEX_SECRET_KEY=" + new_key)
        temporary = ENV_FILE.with_suffix(".tmp")
        temporary.write_text("\n".join(output) + "\n", encoding="utf-8")
        temporary.replace(ENV_FILE)

    if sys.platform != "win32":
        try:
            ENV_FILE.chmod(0o600)
        except OSError:
            pass
    load_dotenv(ENV_FILE, override=True)
    print("[DATA] QUANTNEX persistent user data: " + str(USER_DATA_DIR), flush=True)
    print("[DATA] Database, backups, settings and secrets are stored outside the source folder.", flush=True)


def main() -> int:
    try:
        prepare_environment()
        import fastapi
        import sqlalchemy
        import uvicorn
        import cryptography
        from app.models import Base, User, Trade, Preference, WalletTransaction
        from app.main import app
        from app.config import DATABASE_URL, USER_DATA_DIR

        print(f"Python {sys.version.split()[0]} preflight: OK", flush=True)
        print(f"FastAPI {fastapi.__version__} · SQLAlchemy {sqlalchemy.__version__} · Uvicorn {uvicorn.__version__}", flush=True)
        print(f"ORM models loaded: {len(Base.metadata.tables)} tables", flush=True)
        print(f"Database: {DATABASE_URL}", flush=True)
        print(f"QUANTNEX user data: {USER_DATA_DIR}", flush=True)
        print(f"QUANTNEX API import/database initialization: OK ({app.version})", flush=True)
        return 0
    except Exception as exc:
        print("\nQUANTNEX STARTUP DIAGNOSTIC FAILED", file=sys.stderr, flush=True)
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        print("The API was not started. The original database/config files are retained.", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
