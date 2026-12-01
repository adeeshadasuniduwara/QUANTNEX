"""Bounded, read-only USDⓈ-M aggregate-trade recovery.

The Futures aggTrades endpoint is used only for explicit ID ranges and UTC
session-start anchoring. Every returned row keeps Binance's buyer-is-maker
flag and is marked REST_GAP_BACKFILL. Rate limits are never bypassed by
rotating hosts; incomplete ranges raise and must not be treated as recovered.
"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import date, datetime, timedelta, timezone
from weakref import WeakKeyDictionary
from typing import Any

from .binance_usdm_market_data import BinanceUsdMDataError, _request_json
from .binance_usdm_order_flow import normalize_usdm_agg_trade

ENDPOINT = "/fapi/v1/aggTrades"
MAX_PAGE_SIZE = 1000
MAX_BACKFILL_TRADES = 5000
MAX_BACKFILL_PAGES = 5
MAX_SESSION_AGE = timedelta(hours=48)
MIN_REQUEST_INTERVAL_SECONDS = 1.0

_REQUEST_LOCKS: WeakKeyDictionary = WeakKeyDictionary()
_LAST_REQUEST_AT: WeakKeyDictionary = WeakKeyDictionary()
_GLOBAL_BLOCKED_UNTIL: WeakKeyDictionary = WeakKeyDictionary()
DEFAULT_PROVIDER_BACKOFF_SECONDS = 60.0


class UsdmAggTradeBackfillError(RuntimeError):
    """A bounded Futures aggTrade request or completeness failure."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "BACKFILL_FAILED",
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
        used_weight_1m: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.used_weight_1m = used_weight_1m


def _symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{5,25}", symbol):
        raise UsdmAggTradeBackfillError("A valid USDⓈ-M Futures symbol is required.", code="INVALID_SYMBOL")
    return symbol


def _trade_id(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise UsdmAggTradeBackfillError(f"{label} must be an integer.", code="INVALID_RANGE")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        raise UsdmAggTradeBackfillError(f"{label} must be an integer.", code="INVALID_RANGE") from None
    if str(value).strip() != str(parsed) or parsed < 0:
        raise UsdmAggTradeBackfillError(f"{label} is outside valid bounds.", code="INVALID_RANGE")
    return parsed


def _utc_date(value: date | str) -> date:
    if isinstance(value, datetime):
        raise UsdmAggTradeBackfillError("UTC session anchor must be a date, not datetime.", code="INVALID_SESSION_DATE")
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise UsdmAggTradeBackfillError("UTC session date must use YYYY-MM-DD.", code="INVALID_SESSION_DATE") from None


class BinanceUsdmAggTradeBackfill:
    """One-symbol bounded REST collector; callers supply their active stream session."""

    def __init__(
        self,
        client: Any,
        symbol: str,
        stream_session_id: str,
        *,
        page_size: int = MAX_PAGE_SIZE,
        max_trades: int = MAX_BACKFILL_TRADES,
        max_pages: int = MAX_BACKFILL_PAGES,
    ) -> None:
        self.client = client
        self.symbol = _symbol(symbol)
        self.stream_session_id = str(stream_session_id or "")
        if not re.fullmatch(r"[a-f0-9]{32}", self.stream_session_id):
            raise UsdmAggTradeBackfillError("A valid stream-session ID is required.", code="INVALID_SESSION")
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise UsdmAggTradeBackfillError("Backfill page size must be from 1 to 1,000.", code="INVALID_LIMIT")
        if isinstance(max_trades, bool) or not isinstance(max_trades, int) or not 1 <= max_trades <= MAX_BACKFILL_TRADES:
            raise UsdmAggTradeBackfillError("Backfill trade cap must be from 1 to 5,000.", code="INVALID_LIMIT")
        if isinstance(max_pages, bool) or not isinstance(max_pages, int) or not 1 <= max_pages <= MAX_BACKFILL_PAGES:
            raise UsdmAggTradeBackfillError("Backfill page cap must be from 1 to 5.", code="INVALID_LIMIT")
        self.page_size = page_size
        self.max_trades = max_trades
        self.max_pages = max_pages
        self.request_count = 0

    async def _request(self, params: dict[str, Any]) -> Any:
        loop = asyncio.get_running_loop()
        lock = _REQUEST_LOCKS.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            _REQUEST_LOCKS[loop] = lock
        async with lock:
            now = time.monotonic()
            previous = _LAST_REQUEST_AT.get(loop)
            blocked_until = _GLOBAL_BLOCKED_UNTIL.get(loop, 0.0)
            interval_delay = (
                MIN_REQUEST_INTERVAL_SECONDS - (now - previous)
                if previous is not None else 0.0
            )
            provider_delay = blocked_until - now
            delay = max(interval_delay, provider_delay, 0.0)
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                payload = await _request_json(self.client, ENDPOINT, params)
                self.request_count += 1
                return payload
            except BinanceUsdMDataError as exc:
                self.request_count += 1
                if exc.status_code in {403, 418, 429, 451}:
                    retry_after = getattr(exc, "retry_after_seconds", None)
                    cooldown = (
                        max(float(retry_after), 0.0)
                        if retry_after is not None
                        else DEFAULT_PROVIDER_BACKOFF_SECONDS
                    )
                    _GLOBAL_BLOCKED_UNTIL[loop] = max(
                        _GLOBAL_BLOCKED_UNTIL.get(loop, 0.0),
                        time.monotonic() + cooldown,
                    )
                raise UsdmAggTradeBackfillError(
                    str(exc),
                    code="RATE_LIMITED" if exc.status_code in {418, 429} else "PROVIDER_BLOCKED" if exc.status_code in {403, 451} else "PROVIDER_ERROR",
                    status_code=exc.status_code,
                    retry_after_seconds=getattr(exc, "retry_after_seconds", None),
                    used_weight_1m=getattr(exc, "used_weight_1m", None),
                ) from exc
            finally:
                _LAST_REQUEST_AT[loop] = time.monotonic()

    def _normalize_page(
        self,
        rows: Any,
        *,
        expected_start: int,
        expected_end: int,
        received_at_ms: int,
        expected_session_date: date | None = None,
    ) -> list[dict[str, Any]]:
        if not isinstance(rows, list) or not rows:
            raise UsdmAggTradeBackfillError("Binance returned an empty or malformed aggTrade page.", code="INCOMPLETE_RANGE")
        if len(rows) > expected_end - expected_start + 1:
            raise UsdmAggTradeBackfillError("Binance returned more aggTrades than the requested ID range.", code="INVALID_RESPONSE")
        events: list[dict[str, Any]] = []
        expected = expected_start
        previous_event_time_ms: int | None = None
        for row in rows:
            if not isinstance(row, dict):
                raise UsdmAggTradeBackfillError("Binance aggTrade row must be an object.", code="INVALID_RESPONSE")
            try:
                row_id = _trade_id(row.get("a"), "Aggregate trade ID")
            except UsdmAggTradeBackfillError:
                raise
            if row_id != expected or row_id > expected_end:
                raise UsdmAggTradeBackfillError(
                    f"aggTrade ID coverage is not contiguous: expected {expected}, received {row_id}.",
                    code="INCOMPLETE_RANGE",
                )
            event = normalize_usdm_agg_trade(
                self.symbol, row, received_at_ms=received_at_ms
            )
            if previous_event_time_ms is not None and event["event_time_ms"] < previous_event_time_ms:
                raise UsdmAggTradeBackfillError(
                    "aggTrade event timestamps move backwards within the requested ID range.",
                    code="NON_MONOTONIC_TRADE_TIME",
                )
            previous_event_time_ms = event["event_time_ms"]
            if expected_session_date is not None:
                event_date = datetime.fromtimestamp(
                    event["event_time_ms"] / 1000, timezone.utc
                ).date()
                if event_date != expected_session_date:
                    raise UsdmAggTradeBackfillError(
                        "UTC session backfill contains a trade outside the requested session date.",
                        code="SESSION_DATE_MISMATCH",
                    )
            event.update({
                "source": "REST_GAP_BACKFILL",
                "stream_session_id": self.stream_session_id,
            })
            events.append(event)
            expected += 1
        return events

    async def fetch_range(
        self,
        first_trade_id: int,
        last_trade_id: int,
        *,
        received_at_ms: int | None = None,
        expected_session_date: date | str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch an inclusive ID range; reject any gap, truncation or cap overflow."""
        first = _trade_id(first_trade_id, "First aggregate trade ID")
        last = _trade_id(last_trade_id, "Last aggregate trade ID")
        if last < first:
            return []
        count = last - first + 1
        page_count = (count + self.page_size - 1) // self.page_size
        if count > self.max_trades or page_count > self.max_pages:
            raise UsdmAggTradeBackfillError(
                f"Requested aggTrade range contains {count} IDs; bounded cap is {self.max_trades}.",
                code="BACKFILL_CAP_EXCEEDED",
            )
        received = int(received_at_ms if received_at_ms is not None else time.time() * 1000)
        session_date = _utc_date(expected_session_date) if expected_session_date is not None else None
        events: list[dict[str, Any]] = []
        expected = first
        while expected <= last:
            limit = min(self.page_size, last - expected + 1)
            payload = await self._request({
                "symbol": self.symbol,
                "fromId": expected,
                "limit": limit,
            })
            page = self._normalize_page(
                payload,
                expected_start=expected,
                expected_end=expected + limit - 1,
                received_at_ms=received,
                expected_session_date=session_date,
            )
            if events and page and page[0]["event_time_ms"] < events[-1]["event_time_ms"]:
                raise UsdmAggTradeBackfillError(
                    "aggTrade event timestamps move backwards between REST pages.",
                    code="NON_MONOTONIC_TRADE_TIME",
                )
            events.extend(page)
            expected += len(page)
            if expected <= last and len(page) < limit:
                raise UsdmAggTradeBackfillError(
                    "Binance aggTrade page ended before the requested ID range was complete.",
                    code="INCOMPLETE_RANGE",
                )
        if expected != last + 1:
            raise UsdmAggTradeBackfillError("aggTrade range did not reach its requested final ID.", code="INCOMPLETE_RANGE")
        return events

    async def fetch_utc_session_anchor(
        self,
        session_date_utc: date | str,
        *,
        now_ms: int | None = None,
        received_at_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """Find the first aggTrade at/after UTC midnight; this alone is not session coverage."""
        session_date = _utc_date(session_date_utc)
        start = datetime.combine(session_date, datetime.min.time(), tzinfo=timezone.utc)
        start_ms = int(start.timestamp() * 1000)
        current_ms = int(now_ms if now_ms is not None else time.time() * 1000)
        if start_ms > current_ms or current_ms - start_ms > int(MAX_SESSION_AGE.total_seconds() * 1000):
            raise UsdmAggTradeBackfillError(
                "USDⓈ-M aggTrade session anchor is outside the conservative 48-hour REST history window.",
                code="SESSION_ANCHOR_OUT_OF_RANGE",
            )
        received = int(received_at_ms if received_at_ms is not None else current_ms)
        payload = await self._request({
            "symbol": self.symbol,
            "startTime": start_ms,
            "limit": 1,
        })
        if not isinstance(payload, list):
            raise UsdmAggTradeBackfillError("Binance returned invalid UTC session anchor data.", code="INVALID_RESPONSE")
        if not payload:
            return None
        if len(payload) != 1 or not isinstance(payload[0], dict):
            raise UsdmAggTradeBackfillError("Binance returned an invalid UTC session anchor row.", code="INVALID_RESPONSE")
        event = normalize_usdm_agg_trade(self.symbol, payload[0], received_at_ms=received)
        event_date = datetime.fromtimestamp(event["event_time_ms"] / 1000, timezone.utc).date()
        if event_date != session_date or event["event_time_ms"] < start_ms:
            raise UsdmAggTradeBackfillError("First aggTrade does not belong to the requested UTC session.", code="SESSION_DATE_MISMATCH")
        return {
            "market_type": "BINANCE_USDM_FUTURES",
            "symbol": self.symbol,
            "session_timezone": "UTC",
            "session_date_utc": session_date.isoformat(),
            "session_start_ms": start_ms,
            "session_start_trade_id": int(event["payload"]["a"]),
            "first_trade_time_ms": event["event_time_ms"],
            "source": "BINANCE_USDM_PUBLIC_AGGTRADES_STARTTIME",
            "coverage": "ANCHOR_ONLY_NOT_FULL_SESSION",
        }

    async def fetch_session_prefix(
        self,
        session_date_utc: date | str,
        last_trade_id: int,
        *,
        max_session_trades: int = 1000,
        now_ms: int | None = None,
        received_at_ms: int | None = None,
    ) -> dict[str, Any]:
        """Backfill from the UTC anchor only when the entire prefix fits a strict cap."""
        session_date = _utc_date(session_date_utc)
        last = _trade_id(last_trade_id, "Last aggregate trade ID")
        if isinstance(max_session_trades, bool) or not isinstance(max_session_trades, int) or not 1 <= max_session_trades <= self.max_trades:
            raise UsdmAggTradeBackfillError("UTC session bootstrap cap is invalid.", code="INVALID_LIMIT")
        anchor = await self.fetch_utc_session_anchor(
            session_date, now_ms=now_ms, received_at_ms=received_at_ms
        )
        if anchor is None:
            return {
                "complete": False,
                "reason": "NO_TRADE_AFTER_UTC_SESSION_START",
                "anchor": None,
                "events": [],
            }
        first = int(anchor["session_start_trade_id"])
        if last < first:
            raise UsdmAggTradeBackfillError("Latest stream trade precedes the UTC session anchor.", code="INVALID_RANGE")
        count = last - first + 1
        if count > max_session_trades:
            return {
                "complete": False,
                "reason": "SESSION_ANCHOR_EXCEEDS_BACKFILL_CAP",
                "anchor": anchor,
                "events": [],
            }
        try:
            events = await self.fetch_range(
                first, last,
                received_at_ms=received_at_ms,
                expected_session_date=session_date,
            )
        except UsdmAggTradeBackfillError as exc:
            return {
                "complete": False,
                "reason": exc.code,
                "anchor": anchor,
                "events": [],
                "error": {
                    "code": exc.code,
                    "status_code": exc.status_code,
                    "retry_after_seconds": exc.retry_after_seconds,
                    "used_weight_1m": exc.used_weight_1m,
                },
            }
        return {
            "complete": True,
            "reason": "COMPLETE_UTC_SESSION_PREFIX",
            "anchor": anchor,
            "events": events,
        }
