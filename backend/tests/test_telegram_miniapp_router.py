import hashlib
import hmac
import json
import math
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

BOT_TOKEN = "123456:TEST-token-for-router-tests"
OWNER_ID = 424242


def signed_init(user_id: int, token: str = BOT_TOKEN) -> str:
    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id, "first_name": "T"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def synthetic_candles(n=320):
    start = datetime(2026, 12, 5, tzinfo=timezone.utc)
    rows, price = [], 100.0
    for i in range(n):
        drift = math.sin(i / 17) * 0.8 + (0.15 if i % 40 < 25 else -0.1)
        o, c = price, price + drift
        rows.append({"time": (start + timedelta(minutes=i)).isoformat(), "open": o, "high": max(o, c) + 0.3,
                     "low": min(o, c) - 0.3, "close": c, "volume": 100 + i % 7})
        price = c
    return rows


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setenv("MINIAPP_OWNER_TELEGRAM_ID", str(OWNER_ID))
    from app import main
    import app.signal_engine as engine

    async def fake_fetch(interval, outputsize=320, symbol="XAUUSD"):
        return synthetic_candles(outputsize)

    monkeypatch.setattr(engine, "fetch_candles", fake_fetch)
    return TestClient(main.app, base_url="http://localhost")


def test_page_is_served_with_no_store(client):
    res = client.get("/miniapp")
    assert res.status_code == 200
    assert "QUANTNEX Mini" in res.text
    assert res.headers["cache-control"] == "no-store"


def test_analyze_requires_signed_init_data(client):
    assert client.get("/api/v1/miniapp/analyze?symbol=BTCUSDT").status_code == 401


def test_analyze_rejects_forged_init_data(client):
    res = client.get("/api/v1/miniapp/analyze?symbol=BTCUSDT",
                     headers={"X-Telegram-Init-Data": signed_init(OWNER_ID, token="999:forged")})
    assert res.status_code == 401


def test_analyze_rejects_non_owner(client):
    res = client.get("/api/v1/miniapp/analyze?symbol=BTCUSDT",
                     headers={"X-Telegram-Init-Data": signed_init(111)})
    assert res.status_code == 401
    assert "not allowed" in res.json()["detail"]


def test_owner_gets_read_only_analysis(client):
    res = client.get("/api/v1/miniapp/analyze?symbol=btcusdt&interval=1m",
                     headers={"X-Telegram-Init-Data": signed_init(OWNER_ID)})
    assert res.status_code == 200
    body = res.json()
    assert body["symbol"] == "BTCUSDT" and body["interval"] == "1m"
    assert body["status"] in {"SIGNAL", "WAIT"}
    assert "strategy_evaluations" not in body


def test_invalid_inputs_are_rejected(client):
    headers = {"X-Telegram-Init-Data": signed_init(OWNER_ID)}
    assert client.get("/api/v1/miniapp/analyze?symbol=BTC-USD!", headers=headers).status_code == 422
    assert client.get("/api/v1/miniapp/analyze?interval=3m", headers=headers).status_code == 422
    assert client.get("/api/v1/miniapp/analyze?min_score=99", headers=headers).status_code == 422


def test_owner_not_configured_fails_closed(monkeypatch, client):
    monkeypatch.delenv("MINIAPP_OWNER_TELEGRAM_ID", raising=False)
    res = client.get("/api/v1/miniapp/analyze?symbol=BTCUSDT", headers={"X-Telegram-Init-Data": signed_init(OWNER_ID)})
    assert res.status_code == 401
