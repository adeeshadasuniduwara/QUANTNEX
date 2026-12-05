"""Local Mini App configuration: bot token (encrypted at rest), owner Telegram ID, public host.

Each laptop has its own bot and its own owner. Environment variables still win if set, so
server deployments keep working. The token never leaves this machine and is never returned by any API.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

from .security import decrypt_secret, encrypt_secret

CONFIG_PATH = Path(__file__).resolve().parents[2] / "data" / "miniapp_config.json"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def _read() -> dict[str, Any]:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write(data: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(CONFIG_PATH)


def get_bot_token() -> str:
    env = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if env:
        return env
    stored = _read().get("bot_token_enc", "")
    try:
        return decrypt_secret(stored) if stored else ""
    except Exception:
        return ""


def has_bot_token() -> bool:
    return bool(get_bot_token())


def get_owner_id() -> int | None:
    env = os.environ.get("MINIAPP_OWNER_TELEGRAM_ID", "").strip()
    if env.isdigit():
        return int(env)
    value = _read().get("owner_telegram_id")
    return int(value) if isinstance(value, int) else None


def get_public_host() -> str:
    env = os.environ.get("MINIAPP_PUBLIC_HOST", "").strip().lower()
    return env or str(_read().get("public_host", "")).strip().lower()


def save_bot_token(token: str) -> None:
    data = _read()
    data["bot_token_enc"] = encrypt_secret(token)
    data.pop("owner_telegram_id", None)  # a new bot needs a new owner
    _write(data)


def save_owner_id(owner_id: int) -> None:
    data = _read()
    data["owner_telegram_id"] = int(owner_id)
    _write(data)


def save_public_host(host: str) -> None:
    data = _read()
    data["public_host"] = host.strip().lower()
    _write(data)


def telegram_get(token: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Single choke point for Telegram Bot API calls made by the setup flow (tests replace this)."""
    response = httpx.get(f"https://api.telegram.org/bot{token}/{method}", params=params or {}, timeout=10)
    return response.json()


def detect_owner_from_updates(token: str) -> int | None:
    """Find the most recent /start sender. The user must message the bot /start first."""
    payload = telegram_get(token, "getUpdates", {"limit": 50})
    owner = None
    for update in payload.get("result", []) if isinstance(payload, dict) else []:
        message = update.get("message") or {}
        text = str(message.get("text", "")).strip()
        sender = message.get("from") or {}
        if text.startswith("/start") and isinstance(sender.get("id"), int):
            owner = sender["id"]
    return owner
