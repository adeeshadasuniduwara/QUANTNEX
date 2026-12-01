"""Read-only Binance USDⓈ-M crypto perpetual market data for QUANTNEX.

The supported universe is exchangeInfo status=TRADING, contractType=PERPETUAL,
underlyingType=COIN, quoteAsset in {USDT, USDC}, with valid alphanumeric
symbols. Index/premarket contracts, other quote assets, dated contracts and
COIN-M are excluded from this signal adapter. This adapter supplies metadata
and closed candles; it does not place orders.
"""
from __future__ import annotations

import asyncio
import math
import time
from weakref import WeakKeyDictionary
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Any

import httpx

BASES = (
    "https://fapi.binance.com",
    "https://fapi1.binance.com",
    "https://fapi2.binance.com",
    "https://fapi3.binance.com",
    "https://fapi4.binance.com",
)
INTERVALS = {"1m", "5m", "15m", "30m", "1h", "4h"}
_CACHE: tuple[float, dict[str, dict[str, Any]]] | None = None
_CACHE_TTL = 300.0
_LOCKS: WeakKeyDictionary = WeakKeyDictionary()


@asynccontextmanager
async def _cache_guard():
    loop = asyncio.get_running_loop()
    lock = _LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[loop] = lock
    async with lock:
        yield


class BinanceUsdMDataError(RuntimeError):
    """USDⓈ-M provider/data failure with rate-limit diagnostics when available."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
        used_weight_1m: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.used_weight_1m = used_weight_1m


async def _request_json(client: httpx.AsyncClient, path: str,
                        params: dict[str, Any] | None = None) -> Any:
    errors: list[str] = []
    for base in BASES:
        try:
            response = await client.get(base + path, params=params)
            if response.status_code in {418, 429, 403, 451}:
                headers = getattr(response, "headers", {}) or {}
                raw_retry_after = headers.get("Retry-After")
                try:
                    retry_after = float(raw_retry_after) if raw_retry_after is not None else None
                    if retry_after is not None and (not math.isfinite(retry_after) or retry_after < 0):
                        retry_after = None
                except (TypeError, ValueError, OverflowError):
                    retry_after = None
                raw_used_weight = headers.get("X-MBX-USED-WEIGHT-1M")
                try:
                    used_weight = int(raw_used_weight) if raw_used_weight is not None else None
                    if used_weight is not None and used_weight < 0:
                        used_weight = None
                except (TypeError, ValueError, OverflowError):
                    used_weight = None
                raise BinanceUsdMDataError(
                    f"Binance USDⓈ-M public endpoint blocked or rate-limited ({response.status_code}); retry later.",
                    status_code=response.status_code,
                    retry_after_seconds=retry_after,
                    used_weight_1m=used_weight,
                )
            if 400 <= response.status_code < 500 and response.status_code not in {408, 425}:
                raise BinanceUsdMDataError(
                    f"Binance USDⓈ-M rejected the request ({response.status_code}).",
                    status_code=response.status_code,
                )
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict) and payload.get("code", 0) not in (0, None):
                raise BinanceUsdMDataError(
                    f"Binance USDⓈ-M API error {payload.get('code')}: {payload.get('msg', 'unknown')}"
                )
            return payload
        except BinanceUsdMDataError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            errors.append(f"{base}: {exc}")
    raise BinanceUsdMDataError("Binance USDⓈ-M public endpoints unavailable: " + " | ".join(errors))


async def get_binance_usdm_symbol_info(force_refresh: bool = False) -> dict[str, dict[str, Any]]:
    global _CACHE
    cached = _CACHE
    if not force_refresh and cached and time.monotonic() - cached[0] < _CACHE_TTL:
        return cached[1]
    async with _cache_guard():
        cached = _CACHE
        if not force_refresh and cached and time.monotonic() - cached[0] < _CACHE_TTL:
            return cached[1]
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=4)) as client:
                payload = await _request_json(client, "/fapi/v1/exchangeInfo")
        except BinanceUsdMDataError as exc:
            raise BinanceUsdMDataError(
                f"Could not retrieve USDⓈ-M exchangeInfo: {exc}",
                status_code=exc.status_code,
                retry_after_seconds=exc.retry_after_seconds,
                used_weight_1m=exc.used_weight_1m,
            ) from exc
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise BinanceUsdMDataError(f"Could not retrieve USDⓈ-M exchangeInfo: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
            raise BinanceUsdMDataError("Binance returned invalid USDⓈ-M exchange metadata.")
        symbols: dict[str, dict[str, Any]] = {}
        for row in payload["symbols"]:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "").upper()
            underlying_type = str(row.get("underlyingType") or "").upper()
            quote_asset = str(row.get("quoteAsset") or "").upper()
            if (
                row.get("status") != "TRADING"
                or row.get("contractType") != "PERPETUAL"
                or underlying_type != "COIN"
                or quote_asset not in {"USDT", "USDC"}
                or not symbol.isalnum()
                or not row.get("baseAsset")
            ):
                continue
            filters = {
                str(f.get("filterType")): f
                for f in (row.get("filters") or [])
                if isinstance(f, dict) and f.get("filterType")
            }
            symbols[symbol] = {
                "symbol": symbol,
                "base_asset": str(row.get("baseAsset") or "").upper(),
                "margin_asset": str(row.get("marginAsset") or "").upper(),
                "quote_asset": quote_asset,
                "status": row.get("status"),
                "contract_type": row.get("contractType"),
                "underlying_type": underlying_type,
                "underlying_sub_type": list(row.get("underlyingSubType") or []),
                "price_precision": row.get("pricePrecision"),
                "quantity_precision": row.get("quantityPrecision"),
                "base_asset_precision": row.get("baseAssetPrecision"),
                "quote_asset_precision": row.get("quoteAssetPrecision"),
                "quote_precision": row.get("quotePrecision"),
                "order_types": list(row.get("orderTypes") or []),
                "filters": filters,
            }
        if not symbols:
            raise BinanceUsdMDataError("No active USDⓈ-M perpetual contracts were returned.")
        _CACHE = (time.monotonic(), symbols)
        return symbols


async def get_binance_usdm_symbols(force_refresh: bool = False) -> list[str]:
    return sorted((await get_binance_usdm_symbol_info(force_refresh)).keys())


async def fetch_binance_usdm_candles(symbol: str, interval: str, limit: int = 1000) -> list[dict[str, Any]]:
    normalized = str(symbol or "").strip().upper()
    if interval not in INTERVALS:
        raise BinanceUsdMDataError("Unsupported USDⓈ-M chart timeframe.")
    if not 210 <= int(limit) <= 1000:
        raise BinanceUsdMDataError("Choose between 210 and 1,000 Futures candles.")
    info = await get_binance_usdm_symbol_info()
    if normalized not in info:
        raise BinanceUsdMDataError(f"{normalized} is not an active USDⓈ-M perpetual contract.")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as client:
            payload = await _request_json(client, "/fapi/v1/klines", {
                "symbol": normalized, "interval": interval, "limit": int(limit)
            })
    except BinanceUsdMDataError as exc:
        raise BinanceUsdMDataError(
            f"Could not load {normalized} USDⓈ-M candles: {exc}",
            status_code=exc.status_code,
            retry_after_seconds=exc.retry_after_seconds,
            used_weight_1m=exc.used_weight_1m,
        ) from exc
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise BinanceUsdMDataError(f"Could not load {normalized} USDⓈ-M candles: {exc}") from exc
    if not isinstance(payload, list):
        raise BinanceUsdMDataError("Binance returned invalid USDⓈ-M kline data.")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    rows: list[dict[str, Any]] = []
    for row in payload:
        try:
            if not isinstance(row, list) or len(row) < 7 or int(row[6]) >= now_ms:
                continue
            stamp = datetime.fromtimestamp(int(row[0]) / 1000, timezone.utc).isoformat()
            op, high, low, close, volume = (float(row[i]) for i in (1, 2, 3, 4, 5))
            if not all(math.isfinite(x) for x in (op, high, low, close, volume)):
                continue
            if min(op, high, low, close) <= 0 or volume < 0 or high < max(op, close, low) or low > min(op, close, high):
                continue
            rows.append({"time": stamp, "open": op, "high": high, "low": low,
                         "close": close, "volume": volume})
        except (IndexError, TypeError, ValueError, OverflowError):
            continue
    rows.sort(key=lambda x: x["time"])
    if not rows:
        raise BinanceUsdMDataError(f"No closed valid {normalized} Futures candles were returned.")
    return rows[-int(limit):]
