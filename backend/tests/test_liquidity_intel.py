"""Unit tests on small hand-written fixtures. These fixtures exist only in tests, never in production paths."""
from app import liquidity_intel as li


def _book(bids, asks):
    return {"bids": [{"price": str(p), "quantity": str(q)} for p, q in bids],
            "asks": [{"price": str(p), "quantity": str(q)} for p, q in asks]}


def _flat_book(n=12, size=1.0):
    return _book([(100 - i * 0.1, size) for i in range(n)], [(100.1 + i * 0.1, size) for i in range(n)])


def test_heatmap_marks_extreme_wall_and_refuses_thin_books():
    book = _flat_book(n=20)
    book["bids"][3] = {"price": "99.7", "quantity": "500"}
    result = li.heatmap_tiers(book)
    assert result["status"] == "OK"
    extreme = [l for l in result["levels"] if l["tier"] == "EXTREME"]
    assert extreme and extreme[0]["price"] == 99.7 and extreme[0]["side"] == "BUY"
    assert li.heatmap_tiers(_flat_book(n=2))["status"] == "INSUFFICIENT_BOOK_DEPTH"


def test_imbalance_and_walls():
    book = _book([(99, 10), (98, 5)], [(101, 2), (102, 1)])
    imb = li.book_imbalance(book)
    assert imb["imbalance"] == round((15 - 3) / 18, 4)
    walls = li.largest_walls(book)
    assert walls["largest_buy_wall"]["price"] == 99.0 and walls["largest_sell_wall"]["price"] == 101.0


def test_new_large_order_then_pulled_without_trades():
    prev = _flat_book(n=12, size=1.0)
    curr = _flat_book(n=12, size=1.0)
    curr["bids"][0] = {"price": "100.0", "quantity": "50"}
    events = li.large_order_events(prev, curr, recent_trades=[])
    assert any(e["event"] == "NEW_LARGE_ORDER" and e["side"] == "BUY" for e in events)
    gone = _flat_book(n=12, size=1.0)
    gone["bids"] = gone["bids"][1:] + [{"price": "98.9", "quantity": "1"}]  # the 100.0 level disappears
    back = li.large_order_events(curr, gone, recent_trades=[])
    removed = [e for e in back if e["event"] == "LARGE_ORDER_REMOVED"]
    assert removed and removed[0]["explanation"] == "PULLED_OR_CANCELLED"


def test_removed_with_trade_at_level_is_not_called_pulled():
    big = _flat_book(n=12, size=1.0)
    big["asks"][0] = {"price": "100.1", "quantity": "60"}
    after = _flat_book(n=12, size=1.0)
    after["asks"] = after["asks"][1:] + [{"price": "101.5", "quantity": "1"}]  # the 100.1 level disappears
    events = li.large_order_events(big, after, recent_trades=[{"price": "100.1"}])
    removed = [e for e in events if e["event"] == "LARGE_ORDER_REMOVED"]
    assert removed and removed[0]["explanation"] == "TRADED_AT_LEVEL"


def test_spoof_flag_is_labelled_suspicious_not_confirmed():
    history = [{"event": "LARGE_ORDER_REMOVED", "explanation": "PULLED_OR_CANCELLED", "side": "SELL", "price": 101.0}] * 2
    flags = li.spoof_flags(history)
    assert flags and flags[0]["label"].startswith("SUSPICIOUS_PATTERN")


def test_equal_lows_and_previous_day_levels():
    base = 1767225600  # 2026-01-01 00:00 UTC
    candles = []
    lows = [105, 100.00, 105, 105, 100.02, 105]  # two swing lows within 0.02%
    for i, low in enumerate(lows):
        candles.append({"time": base + i * 3600, "open": 106, "high": 107, "low": low, "close": 106})
    eq = li.equal_levels(candles, tolerance_pct=0.05)
    assert eq["status"] == "OK" and eq["equal_lows"] and abs(eq["equal_lows"][0]["price"] - 100.01) < 0.02
    prev = li.previous_day_levels(candles + [{"time": base + 86400, "open": 1, "high": 2, "low": 1.5, "close": 1.8}], now_utc_day="2026-01-02")
    assert prev["status"] == "OK" and prev["date_utc"] == "2026-01-01" and prev["low"] == 100.0


def test_sweep_requires_wick_through_and_close_back():
    candles = [{"high": 102, "low": 99.5, "close": 100.6}]
    assert li.liquidity_sweeps(candles, [{"price": 100.0, "kind": "SSL"}])[0]["kind"] == "SSL_SWEEP"
    assert li.liquidity_sweeps([{"high": 102, "low": 99.5, "close": 99.8}], [{"price": 100.0, "kind": "SSL"}]) == []


def test_absorption_needs_enough_trades_and_liquidity():
    now = 10_000_000
    trades = [{"event_time_ms": now - 1000 + i * 10, "price": "100.00", "quantity": "2", "buyer_is_maker": True} for i in range(6)]
    book = _book([(100.0, 50)], [(100.1, 1)])
    out = li.absorption(trades, book, window_ms=60_000, now_ms=now, price=100.0)
    assert out["signal"] == "BULLISH_ABSORPTION"
    assert li.absorption(trades[:2], book, 60_000, now, 100.0)["status"] == "INSUFFICIENT_TRADES"


def test_scalp_setup_needs_four_confirmations_and_rr():
    candles = [{"open": 100.5, "high": 101, "low": 99.0, "close": 100.6}] * 4
    candles[-1] = {"open": 99.9, "high": 100.8, "low": 98.9, "close": 100.6}  # sweeps 99.5 SSL and closes back above
    zones = {"ssl": [{"price": 99.5}], "bsl": [{"price": 104.0}, {"price": 106.0}]}
    absorb = {"signal": "BULLISH_ABSORPTION"}
    out = li.scalp_setup(candles, zones, absorb, delta=5.0, price=100.6, proximity_pct=5.0)
    assert out["status"] == "CANDIDATE"
    setup = out["setups"][0]
    assert setup["side"] == "BUY" and setup["confirmations"] >= 4
    assert setup["stop_loss"] < 98.9 and setup["risk_reward_tp1"] >= 1.5
    assert "Not a trade instruction" in setup["label"]


def test_scalp_setup_refuses_on_weak_confirmation():
    candles = [{"open": 100.5, "high": 101, "low": 100.2, "close": 100.6}] * 5
    zones = {"ssl": [{"price": 99.5}], "bsl": [{"price": 102.0}]}
    out = li.scalp_setup(candles, zones, {"signal": None}, delta=-1.0, price=100.6, proximity_pct=0.3)
    assert out["status"] == "NO_SETUP"


def test_previous_day_accepts_iso_candle_times_from_the_market_feed():
    candles = [
        {"time": "2026-01-01T00:00:00+00:00", "high": 110.0, "low": 100.0},
        {"time": "2026-01-01T12:00:00+00:00", "high": 111.0, "low": 99.5},
        {"time": "2026-01-02T00:00:00+00:00", "high": 112.0, "low": 101.0},
    ]
    prev = li.previous_day_levels(candles, now_utc_day="2026-01-02")
    assert prev["date_utc"] == "2026-01-01" and prev["high"] == 111.0 and prev["low"] == 99.5
