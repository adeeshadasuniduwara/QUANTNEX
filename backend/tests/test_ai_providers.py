import json

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import ai_providers as ap
from app.models import Base, Preference

FAKE_GEMINI_KEY = "AIzaFakeKeyForUnitTestsOnly123456"


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    ap.set_transport(None)


def use_responses(handler):
    ap.set_transport(httpx.MockTransport(handler))


def test_key_is_encrypted_masked_and_never_plaintext_in_db(db):
    ap.save_gemini_config(db, 1, api_key=FAKE_GEMINI_KEY, model="gemini-2.5-flash", enabled=True)
    db.commit()
    stored = db.scalar(select(Preference.value).where(Preference.key == "gemini_api_key_enc"))
    assert FAKE_GEMINI_KEY not in stored
    assert ap.get_gemini_config(db, 1)["key"] == FAKE_GEMINI_KEY
    status = ap.provider_status(db, 1, openai_configured=False, openai_key_saved=False, openai_model="gpt-5.5")
    assert FAKE_GEMINI_KEY not in json.dumps(status)
    assert status["gemini"]["api_key_masked"].startswith("AIza") and status["gemini"]["api_key_masked"].endswith("3456")


def test_gemini_is_secondary_and_never_takes_over(db):
    status = ap.provider_status(db, 1, openai_configured=True, openai_key_saved=True, openai_model="gpt-5.5")
    assert status["openai"]["role"] == "PRIMARY"
    assert status["policy"]["gemini_takes_over_openai"] is False
    assert status["gemini"]["enabled"] is False


def test_disable_and_delete_key(db):
    ap.save_gemini_config(db, 1, api_key=FAKE_GEMINI_KEY, enabled=True)
    ap.delete_gemini_key(db, 1)
    db.commit()
    config = ap.get_gemini_config(db, 1)
    assert config["key"] == "" and config["enabled"] is False


def test_verify_uses_metadata_call_and_header_auth(db):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key_header"] = request.headers.get("x-goog-api-key")
        return httpx.Response(200, json={"name": "models/gemini-2.5-flash"})

    use_responses(handler)
    import asyncio
    result = asyncio.run(ap.gemini_verify(FAKE_GEMINI_KEY, "gemini-2.5-flash"))
    assert result["ok"] is True
    assert seen["key_header"] == FAKE_GEMINI_KEY
    assert "key=" not in seen["url"]  # never put the key in the URL


def test_quota_exhaustion_is_reported_not_guessed(db):
    body = {"error": {"status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota"}}
    use_responses(lambda request: httpx.Response(429, json=body))
    import asyncio
    result = asyncio.run(ap.gemini_generate(FAKE_GEMINI_KEY, "gemini-2.5-flash", "hi"))
    assert result["ok"] is False and result["error_kind"] == "QUOTA_EXHAUSTED"
    ap.record_usage(db, 1, "gemini", ok=False, error_kind=result["error_kind"])
    usage = ap.get_usage(db, 1, "gemini")
    assert usage["errors"] == 1 and usage["quota_exhausted_at"] and usage["last_error_kind"] == "QUOTA_EXHAUSTED"


def test_rate_limit_is_not_treated_as_quota(db):
    body = {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Please retry in 30s"}}
    use_responses(lambda request: httpx.Response(429, json=body))
    import asyncio
    result = asyncio.run(ap.gemini_generate(FAKE_GEMINI_KEY, "gemini-2.5-flash", "hi"))
    assert result["error_kind"] == "RATE_LIMITED"


def test_bad_key_and_network_failures(db):
    use_responses(lambda request: httpx.Response(403, json={"error": {"message": "API key not valid"}}))
    import asyncio
    assert asyncio.run(ap.gemini_verify(FAKE_GEMINI_KEY, "gemini-2.5-flash"))["error_kind"] == "AUTH_FAILED"

    def boom(request):
        raise httpx.ConnectError("down")

    use_responses(boom)
    assert asyncio.run(ap.gemini_verify(FAKE_GEMINI_KEY, "gemini-2.5-flash"))["error_kind"] == "NETWORK_ERROR"


def test_successful_generation_returns_text_and_tokens(db):
    payload = {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}], "usageMetadata": {"totalTokenCount": 12}}
    use_responses(lambda request: httpx.Response(200, json=payload))
    import asyncio
    result = asyncio.run(ap.gemini_generate(FAKE_GEMINI_KEY, "gemini-2.5-flash", "hi"))
    assert result == {"ok": True, "text": "Hello", "tokens": 12, "model": "gemini-2.5-flash"}


def test_error_text_never_contains_the_key(db):
    use_responses(lambda request: httpx.Response(500, text="boom"))
    import asyncio
    result = asyncio.run(ap.gemini_generate(FAKE_GEMINI_KEY, "gemini-2.5-flash", "hi"))
    assert FAKE_GEMINI_KEY not in json.dumps(result)
