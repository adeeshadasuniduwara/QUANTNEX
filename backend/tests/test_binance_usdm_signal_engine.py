from datetime import datetime, timedelta, timezone
import asyncio

import pytest

from app import binance_usdm_signal_engine as engine


def candles(count=220, age_seconds=60):
    now = datetime.now(timezone.utc)
    interval_seconds = engine.INTERVAL_SECONDS["15m"]
    last_stamp = now - timedelta(seconds=age_seconds)
    start = last_stamp - timedelta(seconds=interval_seconds * (count - 1))
    rows = []
    for index in range(count):
        stamp = start + timedelta(seconds=interval_seconds * index)
        price = 100 + index * 0.1
        rows.append({
            "time": stamp.isoformat(), "open": price - 0.02,
            "high": price + 0.10, "low": price - 0.10,
            "close": price, "volume": 100.0,
        })
    return rows




def flow_snapshot(symbol="BTCUSDT", side="BUY", *, signal_ready=True, trade_age=1.0, depth_age=0.5,
                  spread_ticks=0.02, depth_scale=1.0):
    if side == "BUY":
        buy, sell = 800.0, 200.0
        bids = [{"price": "100.00", "quantity": str(200 * depth_scale)},
                {"price": "99.99", "quantity": str(200 * depth_scale)}]
        asks = [{"price": "100.02", "quantity": str(100 * depth_scale)},
                {"price": "100.03", "quantity": str(100 * depth_scale)}]
    else:
        buy, sell = 200.0, 800.0
        bids = [{"price": "100.00", "quantity": str(100 * depth_scale)},
                {"price": "99.99", "quantity": str(100 * depth_scale)}]
        asks = [{"price": "100.02", "quantity": str(200 * depth_scale)},
                {"price": "100.03", "quantity": str(200 * depth_scale)}]
    total = buy + sell
    return {
        "market_type": "BINANCE_USDM_FUTURES", "symbol": symbol, "status": "LIVE",
        "signal_ready": signal_ready, "sequence_valid": True, "depth_ready": True,
        "trade_age_seconds": trade_age, "depth_age_seconds": depth_age,
        "trade_flow_60s": {"trade_count": 25, "buy_volume": buy, "sell_volume": sell,
                           "total_volume": total, "delta": buy - sell,
                           "delta_ratio": (buy - sell) / total,
                           "coverage": "OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE"},
        "bids": bids, "asks": asks,
        "mark_price": {"mark_price": "100.01", "index_price": "100.00",
                       "funding_rate": "0.0001", "next_funding_time_ms": 1900000000000},
        "mark_price_age_seconds": 1.0,
        "liquidation_flow_60s": {"event_count": 0, "coverage": "OBSERVED_FORCE_ORDER_STREAM_SAMPLE_NOT_TOTAL_MARKET_LIQUIDATIONS"},
        "last_error": None,
    }


def futures_symbol_info():
    return {
        "symbol": "BTCUSDT", "quote_asset": "USDT", "order_types": ["LIMIT", "MARKET"],
        "status": "TRADING", "contract_type": "PERPETUAL", "underlying_type": "COIN",
        "filters": {
            "PRICE_FILTER": {"tickSize": "0.01", "minPrice": "0.01", "maxPrice": "1000000"},
            "LOT_SIZE": {"stepSize": "0.001", "minQty": "0.001"},
            "MARKET_LOT_SIZE": {"stepSize": "0.01", "minQty": "0.01"},
            "MIN_NOTIONAL": {"notional": "5"},
        },
    }


def test_futures_engine_uses_validated_candles_and_live_order_flow(monkeypatch):
    rows = candles()

    async def fake_fetch(symbol, interval, limit):
        assert (symbol, interval, limit) == ("BTCUSDT", "15m", 1000)
        return rows

    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    from app import quantnex_view_intelligence, binance_usdm_order_flow_manager, binance_usdm_market_data

    def fake_analyze(candle_rows, symbol, interval, min_score):
        return {
            "symbol": symbol, "interval": interval,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "SIGNAL",
            "signal": {"symbol": symbol, "side": "BUY", "entry": 100,
                       "stop_loss": 99, "tp1": 101, "tp2": 102, "tp3": 103,
                       "risk_distance": 1, "score": 8},
            "confluence_score": 8, "score_out_of": 20, "eligible_setups": 2,
        }

    class FakeManager:
        async def get_signal_snapshot(self, symbol, *, wait_seconds):
            assert symbol == "BTCUSDT"
            assert wait_seconds == 2.0
            return flow_snapshot(symbol, "BUY")

    monkeypatch.setattr(quantnex_view_intelligence, "analyze_candles", fake_analyze)
    monkeypatch.setattr(binance_usdm_order_flow_manager, "get_binance_usdm_order_flow_manager", lambda: FakeManager())
    async def fake_info():
        return {"BTCUSDT": futures_symbol_info()}
    monkeypatch.setattr(binance_usdm_market_data, "get_binance_usdm_symbol_info", fake_info)

    result = asyncio.run(engine.analyze_usdm_futures_signal("btcusdt", "15m", 6))
    assert result["market_type"] == "BINANCE_USDM_FUTURES"
    assert result["provider"] == "Binance USDⓈ-M Futures"
    assert result["signal_engine"] == "QUANTNEX_USDM_CANDLE_ORDERFLOW_MARKET_V1"
    assert result["signal"]["symbol"] == "BTCUSDT.P"
    assert result["signal"]["exchange_symbol"] == "BTCUSDT"
    assert result["signal"]["market_type"] == "BINANCE_USDM_FUTURES"
    assert result["signal"]["entry_type"] == "MARKET"
    assert result["signal"]["entry"] == 100.02
    assert result["signal"]["stop_loss"] == 99.0
    assert result["signal"]["execution_quality"]["accepted"] is True
    assert result["signal"]["execution_quality"]["step_size"] == "0.01"
    assert result["signal"]["execution_quality"]["min_quantity"] == "0.01"
    assert result["order_flow"]["accepted"] is True
    assert result["order_flow"]["cvd_status"] == "UNAVAILABLE_NOT_RETAINED_BY_CURRENT_USDM_STREAM"
    assert result["execution_enabled"] is False
    assert result["order_flow_enabled"] is True


def test_futures_engine_returns_wait_when_live_order_flow_is_unavailable(monkeypatch):
    rows = candles()

    async def fake_fetch(*_args):
        return rows

    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    from app import quantnex_view_intelligence, binance_usdm_order_flow_manager

    def fake_analyze(*_args):
        return {"status": "SIGNAL", "signal": {
            "symbol": "BTCUSDT", "side": "BUY", "entry": 100, "stop_loss": 99,
            "tp1": 101, "tp2": 102, "tp3": 103, "risk_distance": 1,
        }, "confluence_score": 8}

    class NotReadyManager:
        async def get_signal_snapshot(self, *_args, **_kwargs):
            return {"market_type": "BINANCE_USDM_FUTURES", "symbol": "BTCUSDT",
                    "status": "RECONNECTING", "signal_ready": False,
                    "sequence_valid": False, "depth_ready": False,
                    "signal_not_ready_reason": "HTTP 451 provider restriction"}

    monkeypatch.setattr(quantnex_view_intelligence, "analyze_candles", fake_analyze)
    monkeypatch.setattr(binance_usdm_order_flow_manager, "get_binance_usdm_order_flow_manager", lambda: NotReadyManager())
    result = asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "15m", 6))
    assert result["status"] == "WAIT"
    assert result["signal"] is None
    assert "HTTP 451" in result["message"]
    assert result["order_flow"]["accepted"] is False


def test_usdm_order_flow_confirmation_accepts_aligned_long_and_short():
    long_result = engine.evaluate_usdm_order_flow_confirmation(flow_snapshot(side="BUY"), "BTCUSDT", "BUY")
    short_result = engine.evaluate_usdm_order_flow_confirmation(flow_snapshot(side="SELL"), "BTCUSDT", "SELL")
    assert long_result["accepted"] is True
    assert long_result["delta_supports_direction"] is True
    assert long_result["depth_supports_direction"] is True
    assert short_result["accepted"] is True
    assert short_result["delta_supports_direction"] is True
    assert short_result["depth_supports_direction"] is True


@pytest.mark.parametrize("snapshot,side,reason", [
    (flow_snapshot(side="BUY", trade_age=20), "BUY", "stale"),
    (flow_snapshot(side="BUY", depth_age=8), "BUY", "stale"),
    (flow_snapshot(side="BUY", signal_ready=False), "BUY", "not ready"),
    (flow_snapshot(side="BUY", depth_scale=0.01), "BUY", "depth"),
    (flow_snapshot(side="BUY"), "SELL", "direction"),
])
def test_usdm_order_flow_confirmation_rejects_stale_or_weak_evidence(snapshot, side, reason):
    if reason == "direction":
        snapshot = flow_snapshot(side="BUY")
    result = engine.evaluate_usdm_order_flow_confirmation(snapshot, "BTCUSDT", side)
    assert result["accepted"] is False
    assert reason.lower() in result["reason"].lower()


def test_usdm_order_flow_confirmation_rejects_wrong_market_and_wide_spread():
    wrong_market = flow_snapshot()
    wrong_market["market_type"] = "BINANCE_SPOT"
    assert not engine.evaluate_usdm_order_flow_confirmation(wrong_market, "BTCUSDT", "BUY")["accepted"]

    wide = flow_snapshot()
    wide["asks"][0]["price"] = "101.00"
    assert not engine.evaluate_usdm_order_flow_confirmation(wide, "BTCUSDT", "BUY")["accepted"]



@pytest.mark.parametrize("field,value", [
    ("status", "SETTLING"),
    ("contract_type", "CURRENT_QUARTER"),
    ("underlying_type", "INDEX"),
    ("underlying_type", "PREMARKET"),
    ("quote_asset", "USD1"),
])
def test_usdm_market_entry_rejects_unsupported_contract_metadata(field, value):
    info = futures_symbol_info()
    info[field] = value
    selected, decision = engine.select_usdm_market_entry(
        {"side": "BUY", "stop_loss": 99, "tp1": 101, "tp2": 102, "tp3": 103},
        engine.evaluate_usdm_order_flow_confirmation(flow_snapshot(), "BTCUSDT", "BUY"),
        info,
    )
    assert selected is None
    assert decision["accepted"] is False


def test_usdm_market_entry_rejects_contract_without_market_order_support():
    info = futures_symbol_info()
    info["order_types"] = ["LIMIT"]
    selected, decision = engine.select_usdm_market_entry(
        {"side": "BUY", "stop_loss": 99, "tp1": 101, "tp2": 102, "tp3": 103},
        engine.evaluate_usdm_order_flow_confirmation(flow_snapshot(), "BTCUSDT", "BUY"),
        info,
    )
    assert selected is None
    assert decision["accepted"] is False
    assert "MARKET" in decision["rejection_reason"]


@pytest.mark.parametrize("symbol,interval,min_score", [
    ("BTC-USDT", "15m", 6), ("BTCUSDT", "2m", 6), ("BTCUSDT", "15m", 3),
])
def test_futures_engine_rejects_invalid_inputs(symbol, interval, min_score):
    with pytest.raises(engine.BinanceUsdMSignalError):
        asyncio.run(engine.analyze_usdm_futures_signal(symbol, interval, min_score))


def test_futures_engine_fails_closed_on_short_history(monkeypatch):
    async def fake_fetch(*_args):
        return candles(100)
    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    with pytest.raises(engine.BinanceUsdMSignalError, match="210"):
        asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "15m", 6))


def test_futures_engine_fails_closed_on_stale_history(monkeypatch):
    async def fake_fetch(*_args):
        return candles(220, age_seconds=4000)
    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    with pytest.raises(engine.BinanceUsdMSignalError, match="stale"):
        asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "15m", 6))


def test_futures_engine_rejects_non_chronological_or_malformed_candles(monkeypatch):
    rows = candles()
    rows[-1]["time"] = rows[-2]["time"]
    async def fake_fetch(*_args):
        return rows
    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    with pytest.raises(engine.BinanceUsdMSignalError, match="validation"):
        asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "15m", 6))



def test_futures_engine_rejects_missing_candle_intervals(monkeypatch):
    rows = candles()
    rows[-1]["time"] = (datetime.fromisoformat(rows[-1]["time"]) + timedelta(minutes=15)).isoformat()
    async def fake_fetch(*_args):
        return rows
    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    with pytest.raises(engine.BinanceUsdMSignalError, match="ordering validation"):
        asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "15m", 6))


def test_futures_engine_rejects_future_candle_timestamp(monkeypatch):
    rows = candles()
    for row in rows:
        row["time"] = (datetime.fromisoformat(row["time"]) + timedelta(minutes=2)).isoformat()
    async def fake_fetch(*_args):
        return rows
    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    with pytest.raises(engine.BinanceUsdMSignalError, match="future"):
        asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "15m", 6))


def test_futures_analysis_api_records_a_separate_futures_source(monkeypatch):
    from app import main, signal_lifecycle
    signal = {"symbol": "BTCUSDT.P", "side": "BUY", "timeframe": "15m", "entry_type": "MARKET",
              "entry": 100.0, "stop_loss": 99.0, "tp1": 101.0, "tp2": 102.0, "tp3": 103.0,
              "signal_time": datetime.now(timezone.utc).isoformat()}
    async def fake_analyze(*_args):
        return {"symbol": "BTCUSDT.P", "market_type": "BINANCE_USDM_FUTURES",
                "status": "SIGNAL", "signal": signal, "eligible_setups": 1}
    class FakeTrade:
        id = 42
        symbol = "BTCUSDT.P"
    class FakeDb:
        committed = False
        def commit(self): self.committed = True
    class FakeUser:
        id = 7
    published = []
    monkeypatch.setattr(engine, "analyze_usdm_futures_signal", fake_analyze)
    monkeypatch.setattr(signal_lifecycle, "record_signal", lambda db, user_id, value, source: (FakeTrade(), True))
    monkeypatch.setattr(main.event_hub, "publish", lambda *args: published.append(args))
    db = FakeDb()
    result = asyncio.run(main.quantnex_view_analyze_futures("BTCUSDT", "15m", 6, FakeUser(), db))
    assert result["market_type"] == "BINANCE_USDM_FUTURES"
    assert db.committed is True
    assert published and published[0][-1]["symbol"] == "BTCUSDT.P"



def test_futures_signal_error_preserves_provider_http_status(monkeypatch):
    async def blocked(*_args, **_kwargs):
        from app.binance_usdm_market_data import BinanceUsdMDataError
        raise BinanceUsdMDataError("provider unavailable (451)", status_code=451)

    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", blocked)
    with pytest.raises(engine.BinanceUsdMSignalError, match="451") as caught:
        asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "5m", 6))
    assert caught.value.status_code == 451


def test_futures_order_flow_http_451_is_a_provider_error_not_wait(monkeypatch):
    rows = candles()

    async def fake_fetch(*_args):
        return rows

    monkeypatch.setattr(engine, "fetch_binance_usdm_candles", fake_fetch)
    from app import quantnex_view_intelligence, binance_usdm_order_flow_manager

    def fake_analyze(*_args):
        return {"status": "SIGNAL", "signal": {
            "symbol": "BTCUSDT", "side": "BUY", "entry": 100, "stop_loss": 99,
            "tp1": 101, "tp2": 102, "tp3": 103, "risk_distance": 1,
        }, "confluence_score": 8}

    class RestrictedManager:
        async def get_signal_snapshot(self, *_args, **_kwargs):
            return {
                "market_type": "BINANCE_USDM_FUTURES", "symbol": "BTCUSDT",
                "status": "RECONNECTING", "signal_ready": False,
                "sequence_valid": False, "depth_ready": False,
                "last_error": "HTTP 451 restricted provider",
                "last_error_status_code": 451,
                "signal_not_ready_reason": "HTTP 451 restricted provider",
            }

    monkeypatch.setattr(quantnex_view_intelligence, "analyze_candles", fake_analyze)
    monkeypatch.setattr(binance_usdm_order_flow_manager, "get_binance_usdm_order_flow_manager", lambda: RestrictedManager())
    with pytest.raises(engine.BinanceUsdMSignalError, match="HTTP 451") as caught:
        asyncio.run(engine.analyze_usdm_futures_signal("BTCUSDT", "15m", 6))
    assert caught.value.status_code == 451


def test_usdm_order_flow_confirmation_rejects_incomplete_trade_id_coverage():
    snapshot = flow_snapshot(side="BUY")
    snapshot["trade_flow_60s"]["coverage"] = "INCOMPLETE_TRADE_ID_GAP"
    result = engine.evaluate_usdm_order_flow_confirmation(snapshot, "BTCUSDT", "BUY")
    assert result["accepted"] is False
    assert "provenance is missing or unsupported" in result["reason"]


def test_usdm_order_flow_confirmation_rejects_out_of_order_trade_ids():
    snapshot = flow_snapshot(side="BUY")
    snapshot["trade_flow_60s"]["coverage"] = "OUT_OF_ORDER_TRADE_ID"
    result = engine.evaluate_usdm_order_flow_confirmation(snapshot, "BTCUSDT", "BUY")
    assert result["accepted"] is False
    assert "provenance is missing or unsupported" in result["reason"]
