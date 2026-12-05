import hashlib
import hmac
import json
from urllib.parse import urlencode

import pytest

from app.telegram_miniapp_auth import MiniAppAuthError, require_owner, verify_init_data

BOT_TOKEN = "123456:TEST-token-for-unit-tests"
NOW = 1_800_000_000
OWNER_ID = 987654321


def sign(fields: dict[str, str], token: str = BOT_TOKEN) -> str:
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    digest = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": digest})


def make_init(user_id: int = OWNER_ID, auth_date: int = NOW - 10, token: str = BOT_TOKEN) -> str:
    fields = {"auth_date": str(auth_date), "query_id": "AAH", "user": json.dumps({"id": user_id, "first_name": "Owner"})}
    return sign(fields, token)


def test_valid_signature_returns_user():
    user = verify_init_data(make_init(), BOT_TOKEN, now=NOW)
    assert user["id"] == OWNER_ID


def test_tampered_user_is_rejected():
    init = make_init(user_id=111)
    tampered = init.replace("111", str(OWNER_ID))
    with pytest.raises(MiniAppAuthError, match="signature"):
        verify_init_data(tampered, BOT_TOKEN, now=NOW)


def test_wrong_bot_token_is_rejected():
    with pytest.raises(MiniAppAuthError, match="signature"):
        verify_init_data(make_init(token="999:other"), BOT_TOKEN, now=NOW)


def test_unsigned_or_missing_input_is_rejected():
    with pytest.raises(MiniAppAuthError):
        verify_init_data("", BOT_TOKEN, now=NOW)
    with pytest.raises(MiniAppAuthError, match="not signed"):
        verify_init_data("auth_date=1&user=%7B%7D", BOT_TOKEN, now=NOW)
    with pytest.raises(MiniAppAuthError):
        verify_init_data(make_init(), "", now=NOW)


def test_stale_auth_date_is_rejected():
    with pytest.raises(MiniAppAuthError, match="expired"):
        verify_init_data(make_init(auth_date=NOW - 3600), BOT_TOKEN, now=NOW)


def test_future_auth_date_is_rejected():
    with pytest.raises(MiniAppAuthError, match="expired"):
        verify_init_data(make_init(auth_date=NOW + 3600), BOT_TOKEN, now=NOW)


def test_owner_is_allowed_and_others_are_not():
    user = verify_init_data(make_init(), BOT_TOKEN, now=NOW)
    require_owner(user, OWNER_ID)
    with pytest.raises(MiniAppAuthError, match="not allowed"):
        require_owner({"id": 555}, OWNER_ID)


def test_no_owner_configured_fails_closed():
    with pytest.raises(MiniAppAuthError, match="not configured"):
        require_owner({"id": OWNER_ID}, None)
