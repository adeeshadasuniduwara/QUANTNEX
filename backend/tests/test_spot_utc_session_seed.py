from datetime import datetime, timezone

import pytest

from app.binance_order_flow_stream import BinanceSpotOrderFlowStream


def _trade(trade_id: int, timestamp_ms: int, *, maker: bool = False) -> dict:
    return {
        "a": trade_id,
        "p": "100",
        "q": "2",
        "T": timestamp_ms,
        "m": maker,
        "s": "BTCUSDT",
    }


@pytest.mark.asyncio
async def test_spot_stream_seeds_full_utc_session_when_prefix_fits_one_page(monkeypatch):
    stream = BinanceSpotOrderFlowStream("BTCUSDT", "0.01")
    midnight = int(datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp() * 1000)
    rows = [
        _trade(100, midnight + 1_000),
        _trade(101, midnight + 2_000, maker=True),
        _trade(102, midnight + 3_000),
    ]
    calls = []

    async def fake_fetch(client, path, params):
        calls.append(dict(params))
        if "startTime" in params:
            return [rows[0]], "fixture"
        return rows, "fixture"

    monkeypatch.setattr(stream, "_fetch_public", fake_fetch)
    seeded = await stream._try_seed_utc_session(
        object(),
        latest_trade_id=102,
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc),
    )

    assert seeded is True
    assert calls == [
        {"symbol": "BTCUSDT", "startTime": midnight, "limit": 1},
        {"symbol": "BTCUSDT", "fromId": 100, "limit": 3},
    ]
    snapshot = stream.trade_state.snapshot()
    # +2 aggressive buy - 2 aggressive sell + 2 aggressive buy.
    assert snapshot["cvd_value"] == 2.0
    assert snapshot["session_delta"] == 2.0
    assert snapshot["session_delta_coverage_complete"] is True
    assert snapshot["session_date_utc"] == "2026-12-10"


@pytest.mark.asyncio
async def test_spot_stream_refuses_partial_utc_session_when_prefix_exceeds_limit(monkeypatch):
    stream = BinanceSpotOrderFlowStream("BTCUSDT", "0.01")
    midnight = int(datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp() * 1000)
    calls = []

    async def fake_fetch(client, path, params):
        calls.append(dict(params))
        return [_trade(100, midnight + 1_000)], "fixture"

    monkeypatch.setattr(stream, "_fetch_public", fake_fetch)
    seeded = await stream._try_seed_utc_session(
        object(),
        latest_trade_id=1_100,
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc),
    )

    assert seeded is False
    assert len(calls) == 1
    assert stream.trade_state.snapshot()["session_delta"] is None
    assert stream.trade_state.snapshot()["session_delta_coverage_complete"] is False


@pytest.mark.asyncio
async def test_spot_stream_rejects_non_contiguous_utc_session_prefix_before_mutation(monkeypatch):
    stream = BinanceSpotOrderFlowStream("BTCUSDT", "0.01")
    midnight = int(datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp() * 1000)
    rows = [_trade(100, midnight + 1_000), _trade(102, midnight + 2_000)]

    async def fake_fetch(client, path, params):
        if "startTime" in params:
            return [rows[0]], "fixture"
        return rows, "fixture"

    monkeypatch.setattr(stream, "_fetch_public", fake_fetch)
    seeded = await stream._try_seed_utc_session(
        object(),
        latest_trade_id=101,
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc),
    )

    assert seeded is False
    snapshot = stream.trade_state.snapshot()
    assert snapshot["cvd_value"] is None
    assert snapshot["session_delta"] is None
    assert snapshot["last_agg_trade_id"] is None
