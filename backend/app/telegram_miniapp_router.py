"""Owner-only Telegram Mini App routes: the page itself and a read-only analysis endpoint.

Every API call must carry a valid, signed Telegram `initData` for the owner. Nothing here places
orders or writes to the database; the Mini App only reads analysis.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import FileResponse

from .telegram_miniapp_auth import MiniAppAuthError, require_owner, verify_init_data

router = APIRouter()

PAGE = Path(__file__).resolve().parents[2] / "apps" / "miniapp" / "index.html"
ALLOWED_INTERVALS = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h", "4h": "4h"}
SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")


def _owner_id() -> int | None:
    raw = os.environ.get("MINIAPP_OWNER_TELEGRAM_ID", "").strip()
    return int(raw) if raw.isdigit() else None


def _authorise(init_data: str | None) -> dict:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    try:
        user = verify_init_data(init_data or "", token, now=int(time.time()))
        require_owner(user, _owner_id())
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
    # The Mini App never persists or executes signals; it only displays the analysis.
    result.pop("strategy_evaluations", None)
    return result
