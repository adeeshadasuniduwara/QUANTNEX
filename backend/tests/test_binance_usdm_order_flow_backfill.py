from datetime import date, datetime, timezone

import pytest

from app.binance_usdm_order_flow_backfill import (
    BinanceUsdmAggTradeBackfill,
    UsdmAggTradeBackfillError,
)

SESSION = "0123456789abcdef0123456789abcdef"
BASE = int(datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)


class FakeResponse:
    def __init__(self, payload, *, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            request = httpx.Request("GET", "https://fapi.binance.com/fapi/v1/aggTrades")
            response = httpx.Response(self.status_code, request=request, headers=self.headers)
            raise httpx.HTTPStatusError("HTTP failure", request=request, response=response)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def get(self, url, params=None):
        self.calls.append((url, dict(params or {})))
        if not self.responses:
            raise AssertionError("Unexpected additional HTTP request")
        return self.responses.pop(0)


def _row(trade_id, *, stamp, maker=False, quantity="1"):
    return {"a": trade_id, "p": "100", "q": quantity, "T": stamp, "m": maker}


def test_fetch_range_returns_contiguous_session_scoped_rest_events():
    client = FakeClient([
        FakeResponse([_row(100, stamp=BASE + 100), _row(101, stamp=BASE + 200, maker=True)]),
    ])
    collector = BinanceUsdmAggTradeBackfill(
        client, "BTCUSDT", SESSION, page_size=2, max_trades=2, max_pages=1
    )

    events = __import__("asyncio").run(
        collector.fetch_range(100, 101, received_at_ms=BASE + 1000)
    )

    assert [event["payload"]["a"] for event in events] == [100, 101]
    assert events[1]["payload"]["m"] is True
    assert all(event["source"] == "REST_GAP_BACKFILL" for event in events)
    assert all(event["stream_session_id"] == SESSION for event in events)
    assert client.calls[0][1] == {"symbol": "BTCUSDT", "fromId": 100, "limit": 2}


def test_fetch_range_pages_but_stops_at_the_exact_requested_id():
    client = FakeClient([
        FakeResponse([_row(200, stamp=BASE + 100)]),
        FakeResponse([_row(201, stamp=BASE + 200)]),
    ])
    collector = BinanceUsdmAggTradeBackfill(
        client, "ETHUSDT", SESSION, page_size=1, max_trades=2, max_pages=2
    )

    events = __import__("asyncio").run(
        collector.fetch_range(200, 201, received_at_ms=BASE + 1000)
    )

    assert [event["payload"]["a"] for event in events] == [200, 201]
    assert [call[1]["fromId"] for call in client.calls] == [200, 201]


def test_fetch_range_fails_closed_on_missing_or_noncontiguous_id():
    client = FakeClient([FakeResponse([_row(302, stamp=BASE + 100)])])
    collector = BinanceUsdmAggTradeBackfill(client, "BTCUSDT", SESSION)

    with pytest.raises(UsdmAggTradeBackfillError, match="not contiguous"):
        __import__("asyncio").run(
            collector.fetch_range(300, 301, received_at_ms=BASE + 1000)
        )


def test_fetch_range_rejects_large_gap_before_network_request():
    client = FakeClient([])
    collector = BinanceUsdmAggTradeBackfill(client, "BTCUSDT", SESSION)

    with pytest.raises(UsdmAggTradeBackfillError) as error:
        __import__("asyncio").run(collector.fetch_range(1, 6000))

    assert error.value.code == "BACKFILL_CAP_EXCEEDED"
    assert client.calls == []


def test_utc_session_anchor_uses_midnight_utc_and_marks_anchor_only():
    client = FakeClient([
        FakeResponse([_row(500, stamp=BASE + 1_000)]),
    ])
    collector = BinanceUsdmAggTradeBackfill(client, "BTCUSDT", SESSION)

    anchor = __import__("asyncio").run(
        collector.fetch_utc_session_anchor(
            date(2026, 11, 30),
            now_ms=BASE + 60_000,
            received_at_ms=BASE + 60_000,
        )
    )

    assert anchor["session_timezone"] == "UTC"
    assert anchor["session_date_utc"] == "2026-11-30"
    assert anchor["session_start_ms"] == BASE
    assert anchor["session_start_trade_id"] == 500
    assert anchor["coverage"] == "ANCHOR_ONLY_NOT_FULL_SESSION"
    assert client.calls[0][1] == {"symbol": "BTCUSDT", "startTime": BASE, "limit": 1}


def test_session_prefix_backfills_only_when_full_utc_prefix_fits_cap():
    client = FakeClient([
        FakeResponse([_row(600, stamp=BASE + 100)]),
        FakeResponse([_row(600, stamp=BASE + 100), _row(601, stamp=BASE + 200)]),
    ])
    collector = BinanceUsdmAggTradeBackfill(
        client, "BTCUSDT", SESSION, page_size=2, max_trades=2, max_pages=1
    )

    result = __import__("asyncio").run(
        collector.fetch_session_prefix(
            date(2026, 11, 30), 601, max_session_trades=2,
            now_ms=BASE + 60_000, received_at_ms=BASE + 60_000,
        )
    )

    assert result["complete"] is True
    assert result["anchor"]["session_start_trade_id"] == 600
    assert [event["payload"]["a"] for event in result["events"]] == [600, 601]


def test_session_prefix_reports_cap_without_fetching_partial_data():
    client = FakeClient([
        FakeResponse([_row(100, stamp=BASE + 100)]),
    ])
    collector = BinanceUsdmAggTradeBackfill(client, "BTCUSDT", SESSION)

    result = __import__("asyncio").run(
        collector.fetch_session_prefix(
            date(2026, 11, 30), 6000, max_session_trades=1000,
            now_ms=BASE + 60_000, received_at_ms=BASE + 60_000,
        )
    )

    assert result["complete"] is False
    assert result["reason"] == "SESSION_ANCHOR_EXCEEDS_BACKFILL_CAP"
    assert result["events"] == []
    assert len(client.calls) == 1


def test_utc_session_anchor_rejects_out_of_range_dates_before_network():
    client = FakeClient([])
    collector = BinanceUsdmAggTradeBackfill(client, "BTCUSDT", SESSION)

    with pytest.raises(UsdmAggTradeBackfillError, match="48-hour"):
        __import__("asyncio").run(
            collector.fetch_utc_session_anchor(
                date(2026, 11, 27),
                now_ms=BASE + 60_000,
                received_at_ms=BASE + 60_000,
            )
        )

    assert client.calls == []


def test_rate_limit_response_preserves_retry_after_and_does_not_rotate_hosts():
    client = FakeClient([
        FakeResponse({"code": -1003, "msg": "Too many requests"}, status_code=429,
                     headers={"Retry-After": "7", "X-MBX-USED-WEIGHT-1M": "2390"}),
    ])
    collector = BinanceUsdmAggTradeBackfill(client, "BTCUSDT", SESSION)

    with pytest.raises(UsdmAggTradeBackfillError) as error:
        __import__("asyncio").run(
            collector.fetch_range(700, 700, received_at_ms=BASE + 1000)
        )

    assert error.value.code == "RATE_LIMITED"
    assert error.value.status_code == 429
    assert error.value.retry_after_seconds == 7.0
    assert error.value.used_weight_1m == 2390
    assert len(client.calls) == 1


def test_http_451_is_provider_blocked_not_a_market_wait():
    client = FakeClient([
        FakeResponse({"code": -1003, "msg": "restricted"}, status_code=451),
    ])
    collector = BinanceUsdmAggTradeBackfill(client, "BTCUSDT", SESSION)

    with pytest.raises(UsdmAggTradeBackfillError) as error:
        __import__("asyncio").run(
            collector.fetch_range(800, 800, received_at_ms=BASE + 1000)
        )

    assert error.value.code == "PROVIDER_BLOCKED"
    assert error.value.status_code == 451


def test_fetch_range_rejects_non_monotonic_exchange_timestamps():
    client = FakeClient([
        FakeResponse([
            _row(900, stamp=BASE + 200),
            _row(901, stamp=BASE + 100),
        ]),
    ])
    collector = BinanceUsdmAggTradeBackfill(
        client, "BTCUSDT", SESSION, page_size=2, max_trades=2, max_pages=1
    )

    with pytest.raises(UsdmAggTradeBackfillError) as error:
        __import__("asyncio").run(
            collector.fetch_range(900, 901, received_at_ms=BASE + 1000)
        )

    assert error.value.code == "NON_MONOTONIC_TRADE_TIME"


def test_retry_after_cooldown_is_shared_across_futures_symbols():
    import asyncio
    import time
    from app import binance_usdm_order_flow_backfill as backfill_module

    limited_client = FakeClient([
        FakeResponse(
            {"code": -1003, "msg": "Too many requests"},
            status_code=429,
            headers={"Retry-After": "0.05", "X-MBX-USED-WEIGHT-1M": "2390"},
        ),
    ])
    allowed_client = FakeClient([
        FakeResponse([_row(2, stamp=BASE + 200)]),
    ])
    first = BinanceUsdmAggTradeBackfill(limited_client, "BTCUSDT", SESSION)
    second = BinanceUsdmAggTradeBackfill(allowed_client, "ETHUSDT", SESSION)

    async def run():
        with pytest.raises(UsdmAggTradeBackfillError) as error:
            await first.fetch_range(1, 1, received_at_ms=BASE + 1000)
        assert error.value.retry_after_seconds == 0.05

        loop = asyncio.get_running_loop()
        # Isolate the provider cooldown from the independent 1 req/s pacing.
        backfill_module._LAST_REQUEST_AT[loop] = time.monotonic() - 2.0
        started = time.monotonic()
        events = await second.fetch_range(2, 2, received_at_ms=BASE + 1000)
        elapsed = time.monotonic() - started
        assert elapsed >= 0.04
        assert [event["payload"]["a"] for event in events] == [2]

    asyncio.run(run())


def test_session_prefix_preserves_anchor_when_trade_prefix_is_rate_limited():
    client = FakeClient([
        FakeResponse([_row(700, stamp=BASE + 100)]),
        FakeResponse(
            {"code": -1003, "msg": "Too many requests"},
            status_code=429,
            headers={"Retry-After": "9", "X-MBX-USED-WEIGHT-1M": "2390"},
        ),
    ])
    collector = BinanceUsdmAggTradeBackfill(
        client, "BTCUSDT", SESSION, page_size=2, max_trades=2, max_pages=1
    )

    result = __import__("asyncio").run(
        collector.fetch_session_prefix(
            date(2026, 11, 30), 701, max_session_trades=2,
            now_ms=BASE + 60_000, received_at_ms=BASE + 60_000,
        )
    )

    assert result["complete"] is False
    assert result["reason"] == "RATE_LIMITED"
    assert result["anchor"]["session_start_trade_id"] == 700
    assert result["events"] == []
    assert result["error"]["status_code"] == 429
    assert result["error"]["retry_after_seconds"] == 9.0
    assert len(client.calls) == 2
