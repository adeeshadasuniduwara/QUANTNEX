"""Telegram Mini App routes for one laptop: the page, a read-only analysis API, and a local-only setup flow.

Two rules keep this safe:
1. Requests that arrive through a public tunnel (any non-local Host header) can reach ONLY the Mini App
   page and its analysis endpoint. Everything else returns 404, so the rest of the backend stays private.
2. The setup flow only works from this machine (local Host, no forwarding headers). It never returns the token.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from . import telegram_miniapp_config as cfg
from .telegram_miniapp_auth import MiniAppAuthError, require_owner, verify_init_data

router = APIRouter()

APPS = Path(__file__).resolve().parents[2] / "apps" / "miniapp"
PAGE = APPS / "index.html"
SETUP_PAGE = APPS / "setup.html"
ALLOWED_INTERVALS = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h", "4h": "4h"}
SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")
FORWARD_HEADERS = ("x-forwarded-for", "x-forwarded-host", "cf-connecting-ip", "forwarded", "x-real-ip")
PUBLIC_PREFIXES = ("/api/v1/miniapp/analyze",)
PUBLIC_EXACT = ("/miniapp",)


def _is_local(request: Request) -> bool:
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if host not in {"127.0.0.1", "localhost", "testserver"}:
        return False
    return not any(h in request.headers for h in FORWARD_HEADERS)


async def tunnel_surface_guard(request: Request, call_next):
    """Fail closed: traffic that did not arrive on a local Host may only reach the Mini App page and analysis."""
    if _is_local(request):
        return await call_next(request)
    path = request.url.path
    allowed = path in PUBLIC_EXACT or any(path.startswith(p) for p in PUBLIC_PREFIXES)
    if not allowed or path.startswith("/miniapp/setup"):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    return await call_next(request)


def _authorise(init_data: str | None) -> dict:
    try:
        user = verify_init_data(init_data or "", cfg.get_bot_token(), now=int(time.time()))
        require_owner(user, cfg.get_owner_id())
    except MiniAppAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    return user


@router.get("/miniapp", include_in_schema=False)
def miniapp_page() -> FileResponse:
    if not PAGE.is_file():
        raise HTTPException(status_code=404, detail="Mini App page is missing.")
    return FileResponse(PAGE, media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/api/v1/miniapp/analyze")
async def miniapp_analyze(
    symbol: str = Query("BTCUSDT", max_length=20),
    interval: str = Query("1m"),
    min_score: int = Query(6, ge=4, le=20),
    x_telegram_init_data: str | None = Header(default=None),
) -> dict:
    _authorise(x_telegram_init_data)
    symbol = symbol.upper()
    if not SYMBOL_RE.match(symbol):
        raise HTTPException(status_code=422, detail="Choose a valid symbol.")
    if interval not in ALLOWED_INTERVALS:
        raise HTTPException(status_code=422, detail="Choose a supported timeframe.")

    from .quantnex_view_intelligence import analyze_candles
    from .signal_engine import MarketDataError, fetch_candles

    try:
        candles = await fetch_candles(ALLOWED_INTERVALS[interval], 320, symbol)
        result = analyze_candles(candles, symbol, interval, min_score)
    except MarketDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    result.pop("strategy_evaluations", None)
    return result


# ---------- Local-only setup ----------

def _local_only(request: Request) -> None:
    if not _is_local(request):
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/miniapp/setup", include_in_schema=False)
def setup_page(request: Request) -> Response:
    _local_only(request)
    return FileResponse(SETUP_PAGE, media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/api/v1/miniapp/setup/status")
def setup_status(request: Request) -> dict:
    _local_only(request)
    return {"bot_configured": cfg.has_bot_token(), "owner_configured": cfg.get_owner_id() is not None,
            "public_host": cfg.get_public_host()}


@router.post("/api/v1/miniapp/setup/token")
def setup_token(request: Request, payload: dict) -> dict:
    _local_only(request)
    token = str(payload.get("token", "")).strip()
    if not re.match(r"^\d{6,12}:[A-Za-z0-9_-]{20,80}$", token):
        raise HTTPException(status_code=422, detail="That does not look like a Telegram bot token.")
    check = cfg.telegram_get(token, "getMe")
    if not (isinstance(check, dict) and check.get("ok")):
        raise HTTPException(status_code=422, detail="Telegram rejected this token.")
    cfg.save_bot_token(token)
    return {"ok": True, "bot_username": (check.get("result") or {}).get("username", "")}


@router.post("/api/v1/miniapp/setup/detect-owner")
def setup_detect_owner(request: Request) -> dict:
    _local_only(request)
    token = cfg.get_bot_token()
    if not token:
        raise HTTPException(status_code=409, detail="Save the bot token first.")
    owner = cfg.detect_owner_from_updates(token)
    if owner is None:
        raise HTTPException(status_code=404, detail="Open your bot in Telegram and send /start, then try again.")
    cfg.save_owner_id(owner)
    return {"ok": True, "owner_configured": True}


@router.post("/api/v1/miniapp/setup/public-host")
def setup_public_host(request: Request, payload: dict) -> dict:
    _local_only(request)
    host = str(payload.get("host", "")).strip().lower()
    if not re.match(r"^[a-z0-9.-]{3,253}$", host):
        raise HTTPException(status_code=422, detail="Enter only the hostname, for example mini.example.ts.net.")
    cfg.save_public_host(host)
    return {"ok": True, "public_host": host, "note": "Restart the backend so the new host is allowed."}
