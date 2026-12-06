import base64

from fastapi.testclient import TestClient

from app import main as main_module
from tests.test_telegram_connection import FakeTelegramClient, FakeTelegramResponse, _bot, _connect

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
PNG_B64 = base64.b64encode(PNG).decode()


def _payload(**overrides):
    body = {"png_base64": PNG_B64, "caption": "QUANTNEX · XAUUSD LONG\nEntry 3050 · SL 3020", "dedupe_key": "XAUUSD:LONG:3050:1"}
    body.update(overrides)
    return body


def test_chart_signal_requires_connection():
    client = TestClient(main_module.app)
    client.delete("/api/v1/telegram/connect")
    response = client.post("/api/v1/telegram/chart-signal", json=_payload())
    assert response.status_code == 409


def test_chart_signal_rejects_non_png_and_bad_caption():
    client = TestClient(main_module.app)
    not_png = base64.b64encode(b"GIF89a....").decode()
    assert client.post("/api/v1/telegram/chart-signal", json=_payload(png_base64=not_png)).status_code == 422
    assert client.post("/api/v1/telegram/chart-signal", json=_payload(caption="")).status_code == 422
    assert client.post("/api/v1/telegram/chart-signal", json=_payload(dedupe_key="")).status_code == 422


def test_chart_signal_sends_once_then_dedupes(monkeypatch):
    client = TestClient(main_module.app)
    responses = {"getMe": _bot(), "getChat": FakeTelegramResponse({"ok": True, "result": {"id": 222, "type": "private"}}),
                 "getChatMember": FakeTelegramResponse({"ok": True, "result": {"status": "administrator"}})}
    _connect(client, monkeypatch, responses)
    sent = []

    class Sender(FakeTelegramClient):
        async def post(self, url, data=None, files=None, json=None):
            sent.append((url.rsplit("/", 1)[-1], data))
            return FakeTelegramResponse({"ok": True, "result": {"message_id": 9}})

    fake = Sender(responses)
    monkeypatch.setattr(main_module.httpx, "AsyncClient", lambda **_k: fake)
    monkeypatch.setattr(main_module, "_chart_signal_limiter", None)
    first = client.post("/api/v1/telegram/chart-signal", json=_payload(dedupe_key="unique-A"))
    assert first.status_code == 200 and first.json()["sent"] is True
    assert sent and sent[0][0] == "sendPhoto"
    second = client.post("/api/v1/telegram/chart-signal", json=_payload(dedupe_key="unique-A"))
    assert second.json()["reason"] == "duplicate"
    assert len(sent) == 1
