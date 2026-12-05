"""Telegram Mini App authentication.

Telegram signs the `initData` string it hands to a Mini App with a key derived from the bot token.
We verify that signature on the server before trusting any user identity, then allow only the
owner's Telegram user id. Spec: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any
from urllib.parse import parse_qsl

DEFAULT_MAX_AGE_SECONDS = 300


class MiniAppAuthError(PermissionError):
    """Raised when initData is missing, forged, expired, or belongs to someone other than the owner."""


def _data_check_string(pairs: list[tuple[str, str]]) -> str:
    return "\n".join(f"{key}={value}" for key, value in sorted(pairs))


def verify_init_data(init_data: str, bot_token: str, *, now: int,
                     max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS) -> dict[str, Any]:
    """Return the verified Telegram user dict, or raise MiniAppAuthError."""
    if not init_data or not bot_token:
        raise MiniAppAuthError("Missing Telegram init data or bot token.")
    if len(init_data) > 4096:
        raise MiniAppAuthError("Telegram init data is too large.")
    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    received = [(k, v) for k, v in pairs if k != "hash"]
    received_hash = dict(pairs).get("hash", "")
    if not received_hash:
        raise MiniAppAuthError("Telegram init data is not signed.")

    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected = hmac.new(secret_key, _data_check_string(received).encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash.lower()):
        raise MiniAppAuthError("Telegram init data signature is invalid.")

    fields = dict(received)
    try:
        auth_date = int(fields.get("auth_date", "0"))
    except ValueError as exc:
        raise MiniAppAuthError("Telegram init data has an invalid auth_date.") from exc
    if auth_date <= 0 or now - auth_date > max_age_seconds or auth_date - now > 60:
        raise MiniAppAuthError("Telegram init data has expired. Reopen the Mini App.")

    try:
        user = json.loads(fields.get("user", ""))
    except json.JSONDecodeError as exc:
        raise MiniAppAuthError("Telegram init data has no valid user.") from exc
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        raise MiniAppAuthError("Telegram init data has no valid user id.")
    return user


def require_owner(user: dict[str, Any], owner_telegram_id: int | None) -> None:
    """Fail closed: with no owner configured, nobody gets in."""
    if owner_telegram_id is None:
        raise MiniAppAuthError("Mini App owner is not configured on this server.")
    if int(user["id"]) != int(owner_telegram_id):
        raise MiniAppAuthError("This Telegram account is not allowed to use this Mini App.")
