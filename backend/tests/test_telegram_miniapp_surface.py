import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import telegram_miniapp_config as cfg
from app import telegram_miniapp_router as router_mod

GOOD_TOKEN = "123456789:AAFakeTokenForUnitTestsOnly_12345"


@pytest.fixture
def tunnel_app(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "CONFIG_PATH", tmp_path / "miniapp_config.json")
    monkeypatch.setattr(router_mod, "PAGE", tmp_path / "index.html")
    (tmp_path / "index.html").write_text("<html>mini</html>", encoding="utf-8")
    app = FastAPI()
    app.middleware("http")(router_mod.tunnel_surface_guard)
    app.include_router(router_mod.router)

    @app.get("/api/v1/quantnex-view/analyze")
    def private_route():
        return {"secret": True}

    return app


def test_tunnel_can_reach_only_the_page_and_analysis(tunnel_app):
    public = TestClient(tunnel_app, base_url="http://mini.example.com")
    assert public.get("/miniapp").status_code == 200
    assert public.get("/api/v1/quantnex-view/analyze").status_code == 404
    assert public.get("/miniapp/setup").status_code == 404
    assert public.get("/api/v1/miniapp/setup/status").status_code == 404
    assert public.post("/api/v1/miniapp/setup/token", json={"token": "x"}).status_code == 404


def test_forwarded_headers_mark_traffic_as_tunnel(tunnel_app):
    local_host_but_forwarded = TestClient(tunnel_app, base_url="http://localhost")
    res = local_host_but_forwarded.get("/api/v1/quantnex-view/analyze", headers={"CF-Connecting-IP": "1.2.3.4"})
    assert res.status_code == 404


def test_local_can_reach_private_routes_and_setup(tunnel_app):
    local = TestClient(tunnel_app, base_url="http://localhost")
    assert local.get("/api/v1/quantnex-view/analyze").json() == {"secret": True}
    setup = local.get("/miniapp/setup")
    assert setup.status_code == 200 and "Setup" in setup.text
    assert TestClient(tunnel_app, base_url="http://mini.example.com").get("/miniapp/setup").status_code == 404


def test_setup_is_local_only(tunnel_app, monkeypatch):
    public = TestClient(tunnel_app, base_url="http://mini.example.com")
    assert public.get("/api/v1/miniapp/setup/status").status_code == 404
    local = TestClient(tunnel_app, base_url="http://localhost")
    assert local.get("/api/v1/miniapp/setup/status").json()["bot_configured"] is False


def test_token_is_encrypted_at_rest_and_never_returned(tunnel_app, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setattr(cfg, "telegram_get", lambda token, method, params=None: {"ok": True, "result": {"username": "mybot"}})
    local = TestClient(tunnel_app, base_url="http://localhost")
    res = local.post("/api/v1/miniapp/setup/token", json={"token": GOOD_TOKEN})
    assert res.status_code == 200
    assert GOOD_TOKEN not in res.text
    on_disk = cfg.CONFIG_PATH.read_text(encoding="utf-8")
    assert GOOD_TOKEN not in on_disk and "bot_token_enc" in on_disk
    assert cfg.get_bot_token() == GOOD_TOKEN
    status = local.get("/api/v1/miniapp/setup/status").json()
    assert status["bot_configured"] is True and GOOD_TOKEN not in json.dumps(status)


def test_bad_token_format_and_rejected_token(tunnel_app, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    local = TestClient(tunnel_app, base_url="http://localhost")
    assert local.post("/api/v1/miniapp/setup/token", json={"token": "nope"}).status_code == 422
    monkeypatch.setattr(cfg, "telegram_get", lambda *a, **k: {"ok": False})
    assert local.post("/api/v1/miniapp/setup/token", json={"token": GOOD_TOKEN}).status_code == 422
    assert not cfg.CONFIG_PATH.exists()


def test_owner_detection_from_start_message(tunnel_app, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("MINIAPP_OWNER_TELEGRAM_ID", raising=False)
    cfg.save_bot_token(GOOD_TOKEN)
    updates = {"ok": True, "result": [
        {"message": {"text": "hello", "from": {"id": 111}}},
        {"message": {"text": "/start", "from": {"id": 424242}}},
    ]}
    monkeypatch.setattr(cfg, "telegram_get", lambda *a, **k: updates)
    local = TestClient(tunnel_app, base_url="http://localhost")
    assert local.post("/api/v1/miniapp/setup/detect-owner").json()["owner_configured"] is True
    assert cfg.get_owner_id() == 424242


def test_owner_detection_without_start_is_clear(tunnel_app, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    cfg.save_bot_token(GOOD_TOKEN)
    monkeypatch.setattr(cfg, "telegram_get", lambda *a, **k: {"ok": True, "result": []})
    local = TestClient(tunnel_app, base_url="http://localhost")
    res = local.post("/api/v1/miniapp/setup/detect-owner")
    assert res.status_code == 404 and "/start" in res.json()["detail"]


def test_public_host_rejects_urls(tunnel_app):
    local = TestClient(tunnel_app, base_url="http://localhost")
    assert local.post("/api/v1/miniapp/setup/public-host", json={"host": "https://evil.com/x"}).status_code == 422
    assert local.post("/api/v1/miniapp/setup/public-host", json={"host": "mini.example.ts.net"}).status_code == 200
    assert cfg.get_public_host() == "mini.example.ts.net"
