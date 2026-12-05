"""Provider layer for QUANTNEX AI: Gemini adapter, quota-aware error classification, masked key display,
and per-provider usage counters. OpenAI keeps its existing path in ai_assistant.py.

Rules:
- Keys are stored encrypted, returned only masked, and never logged.
- Quota exhaustion is reported as observed from the provider response. We do not guess reset times.
- Gemini is secondary: it is only used when explicitly enabled and never takes over OpenAI's role.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Callable

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Preference
from .security import decrypt_secret, encrypt_secret

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_DEFAULT_MODEL = "gemini-2.5-flash"
MAX_CONCURRENT_AI_CALLS = 4
_ai_slots = asyncio.Semaphore(MAX_CONCURRENT_AI_CALLS)
_client: httpx.AsyncClient | None = None

QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
RATE_LIMITED = "RATE_LIMITED"
AUTH_FAILED = "AUTH_FAILED"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
PROVIDER_ERROR = "PROVIDER_ERROR"
NETWORK_ERROR = "NETWORK_ERROR"


def _http() -> httpx.AsyncClient:
    """One reused client per process; tests can swap the transport via set_transport."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=10.0))
    return _client


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _client
    _client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(45.0, connect=10.0)) if transport else None


def mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "••••"
    return key[:4] + "••••••••" + key[-4:]


def classify_error(provider: str, status_code: int | None, body: Any = None) -> str:
    """Map a provider HTTP status and error body to a stable category.

    Quota is only reported when the provider's own error text says so. A plain 429 is a rate limit.
    """
    text = json.dumps(body).lower() if body is not None else ""
    if status_code is None:
        return NETWORK_ERROR
    if status_code in (401, 403):
        return AUTH_FAILED
    if status_code == 404:
        return MODEL_UNAVAILABLE
    if status_code == 429:
        is_quota = (
            "insufficient_quota" in text
            or "exceeded your current quota" in text
            or ("resource_exhausted" in text and "quota" in text)
        )
        if is_quota:
            return QUOTA_EXHAUSTED
        return RATE_LIMITED
    if status_code >= 500:
        return PROVIDER_ERROR
    return PROVIDER_ERROR


USER_MESSAGES = {
    QUOTA_EXHAUSTED: "The provider reports the quota is used up. Check its billing and usage page for the reset period.",
    RATE_LIMITED: "Too many requests right now. QUANTNEX will wait before trying again.",
    AUTH_FAILED: "The provider rejected this API key. Replace the key in settings.",
    MODEL_UNAVAILABLE: "This model is not available to the configured API project.",
    PROVIDER_ERROR: "The provider returned a server error. Try again later.",
    NETWORK_ERROR: "Could not reach the provider. Check the internet connection.",
}


def _get(db: Session, user_id: int, key: str, default: str = "") -> str:
    row = db.scalar(select(Preference).where(Preference.user_id == user_id, Preference.key == key))
    return row.value if row else default


def _put(db: Session, user_id: int, key: str, value: str) -> None:
    row = db.scalar(select(Preference).where(Preference.user_id == user_id, Preference.key == key))
    if row:
        row.value = value
    else:
        db.add(Preference(user_id=user_id, key=key, value=value))


def get_gemini_config(db: Session, user_id: int) -> dict[str, Any]:
    enc = _get(db, user_id, "gemini_api_key_enc")
    try:
        key = decrypt_secret(enc) if enc else ""
    except Exception:
        key = ""
    return {
        "key": key,
        "model": _get(db, user_id, "gemini_model", GEMINI_DEFAULT_MODEL) or GEMINI_DEFAULT_MODEL,
        "enabled": _get(db, user_id, "gemini_enabled", "false") == "true",
    }


def save_gemini_config(db: Session, user_id: int, *, api_key: str | None = None,
                       model: str | None = None, enabled: bool | None = None) -> None:
    if api_key:
        _put(db, user_id, "gemini_api_key_enc", encrypt_secret(api_key))
    if model:
        _put(db, user_id, "gemini_model", model)
    if enabled is not None:
        _put(db, user_id, "gemini_enabled", "true" if enabled else "false")


def delete_gemini_key(db: Session, user_id: int) -> None:
    row = db.scalar(select(Preference).where(Preference.user_id == user_id, Preference.key == "gemini_api_key_enc"))
    if row:
        db.delete(row)
    _put(db, user_id, "gemini_enabled", "false")


def _usage_key(provider: str) -> str:
    return f"ai_usage_{provider.lower()}"


def get_usage(db: Session, user_id: int, provider: str) -> dict[str, Any]:
    raw = _get(db, user_id, _usage_key(provider), "{}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = {}
    return {"requests": int(data.get("requests", 0)), "errors": int(data.get("errors", 0)),
            "last_error_kind": data.get("last_error_kind"), "last_error_at": data.get("last_error_at"),
            "quota_exhausted_at": data.get("quota_exhausted_at"), "last_ok_at": data.get("last_ok_at")}


def record_usage(db: Session, user_id: int, provider: str, *, ok: bool, error_kind: str | None = None,
                 tokens: int | None = None) -> None:
    usage = get_usage(db, user_id, provider)
    now = datetime.now(timezone.utc).isoformat()
    usage["requests"] += 1
    if tokens:
        usage["tokens"] = usage.get("tokens", 0) + int(tokens)
    if ok:
        usage["last_ok_at"] = now
    else:
        usage["errors"] += 1
        usage["last_error_kind"] = error_kind
        usage["last_error_at"] = now
        if error_kind == QUOTA_EXHAUSTED:
            usage["quota_exhausted_at"] = now
    _put(db, user_id, _usage_key(provider), json.dumps(usage))


async def _call(method: str, url: str, key: str, body: dict | None = None) -> httpx.Response:
    async with _ai_slots:
        return await _http().request(method, url, headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                                     json=body)


async def gemini_verify(key: str, model: str) -> dict[str, Any]:
    """Check the key and model with a metadata call only. No generation tokens are spent."""
    try:
        response = await _call("GET", f"{GEMINI_BASE}/models/{model}", key)
    except httpx.HTTPError:
        return {"ok": False, "error_kind": NETWORK_ERROR, "message": USER_MESSAGES[NETWORK_ERROR]}
    if response.status_code == 200:
        return {"ok": True, "message": "Gemini key and model access verified."}
    try:
        body = response.json()
    except ValueError:
        body = None
    kind = classify_error("gemini", response.status_code, body)
    return {"ok": False, "error_kind": kind, "message": USER_MESSAGES[kind]}


async def gemini_generate(key: str, model: str, prompt: str, max_output_tokens: int = 800) -> dict[str, Any]:
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_output_tokens}}
    try:
        response = await _call("POST", f"{GEMINI_BASE}/models/{model}:generateContent", key, body)
    except httpx.HTTPError:
        return {"ok": False, "error_kind": NETWORK_ERROR, "message": USER_MESSAGES[NETWORK_ERROR]}
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status_code != 200:
        kind = classify_error("gemini", response.status_code, data)
        return {"ok": False, "error_kind": kind, "message": USER_MESSAGES[kind]}
    text = ""
    for candidate in (data or {}).get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            if isinstance(part.get("text"), str):
                text += part["text"]
    tokens = ((data or {}).get("usageMetadata") or {}).get("totalTokenCount")
    if not text.strip():
        return {"ok": False, "error_kind": PROVIDER_ERROR, "message": "Gemini returned an empty response."}
    return {"ok": True, "text": text.strip(), "tokens": tokens, "model": model}


def provider_status(db: Session, user_id: int, openai_configured: bool, openai_key_saved: bool,
                    openai_model: str) -> dict[str, Any]:
    gemini = get_gemini_config(db, user_id)
    return {
        "openai": {
            "role": "PRIMARY",
            "configured": openai_configured,
            "api_key_saved": openai_key_saved,
            "model": openai_model,
            "usage": get_usage(db, user_id, "openai"),
        },
        "gemini": {
            "role": "SECONDARY (optional, only when enabled)",
            "configured": bool(gemini["key"]),
            "enabled": gemini["enabled"],
            "api_key_masked": mask_key(gemini["key"]),
            "model": gemini["model"],
            "usage": get_usage(db, user_id, "gemini"),
        },
        "policy": {
            "gemini_takes_over_openai": False,
            "quota_reset_assumed": False,
            "note": "Free API access depends on provider eligibility, quotas and billing. No unlimited usage is promised.",
        },
    }
