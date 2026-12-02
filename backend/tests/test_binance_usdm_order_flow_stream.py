import pytest
from app.binance_usdm_order_flow import normalize_usdm_depth_update, normalize_usdm_mark_price, normalize_usdm_force_order
from app.binance_usdm_order_flow_stream import BinanceUsdmOrderFlowStream, UsdmStreamError

def _depth(first, last, previous, *, bids=None, asks=None):
    import time
    event_ms=int(time.time()*1000)
    return normalize_usdm_depth_update(
        "BTCUSDT",
        {"U":first,"u":last,"pu":previous,"E":event_ms,
         "b":bids or [],"a":asks or []},
        received_at_ms=event_ms+1,
    )

def test_usdm_stream_requires_snapshot_bridge_then_contiguous_pu_chain():
    stream=BinanceUsdmOrderFlowStream("BTCUSDT")
    stream.snapshot_update_id=100
    stream.last_update_id=None
    assert stream._apply_depth(_depth(99,101,98,bids=[["90000","2"]])) is True
    assert stream.sequence_valid is True
    assert stream.last_update_id==101
    assert stream._apply_depth(_depth(102,104,101,asks=[["90001","3"]])) is True
    assert stream.last_update_id==104
    assert stream.snapshot()["depth_ready"] is True
    assert float(stream.snapshot()["bids"][0]["quantity"])==pytest.approx(2.0)

def test_usdm_stream_discards_old_snapshot_buffer_events_before_bridge():
    stream=BinanceUsdmOrderFlowStream("BTCUSDT")
    stream.snapshot_update_id=100
    stream.last_update_id=None
    assert stream._apply_depth(_depth(90,99,89)) is False
    assert stream.sequence_valid is False
    assert stream._apply_depth(_depth(100,101,99)) is True

def test_usdm_stream_invalidates_book_on_pu_gap():
    stream=BinanceUsdmOrderFlowStream("BTCUSDT")
    stream.snapshot_update_id=100
    stream._apply_depth(_depth(99,101,98))
    with pytest.raises(UsdmStreamError,match="pu sequence gap"):
        stream._apply_depth(_depth(102,105,100))
    assert stream.sequence_valid is False
    assert stream.gap_count==1

def test_usdm_stream_captures_aggressor_side_trade_in_separate_namespace():
    stream=BinanceUsdmOrderFlowStream("BTCUSDT")
    stream._apply_trade({"a":7,"p":"90000.5","q":"0.2","T":1700000000000,"m":False},1700000000001)
    event=stream.capture_events[-1]
    assert event["market_type"]=="BINANCE_USDM_FUTURES"
    assert event["event_type"]=="aggTrade"
    assert event["payload"]["m"] is False
    assert stream.last_trade["buyer_is_maker"] is False

def test_usdm_stream_raw_queue_overflow_fails_closed():
    stream=BinanceUsdmOrderFlowStream("BTCUSDT",max_buffered_events=100)
    stream.sequence_valid=True
    for index in range(100):
        stream.capture_events.append({"event_key":str(index)})
    with pytest.raises(UsdmStreamError,match="queue overflow"):
        stream._queue({"event_key":"overflow"})
    assert stream.sequence_valid is False
    assert stream.dropped_events==1

def test_usdm_stream_exposes_separate_60_second_aggressor_delta_window():
    import time
    stream=BinanceUsdmOrderFlowStream("BTCUSDT")
    stamp=int(time.time()*1000)
    stream._apply_trade({"a":11,"p":"90000","q":"2","T":stamp,"m":False},stamp)
    stream._apply_trade({"a":12,"p":"90001","q":"0.5","T":stamp+1,"m":True},stamp+1)
    flow=stream.snapshot()["trade_flow_60s"]
    assert flow["trade_count"]==2
    assert flow["buy_volume"]==pytest.approx(2.0)
    assert flow["sell_volume"]==pytest.approx(0.5)
    assert flow["delta"]==pytest.approx(1.5)
    assert flow["coverage"]=="OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE"


def test_usdm_mark_price_and_force_order_capture_are_separate_and_persistable():
    import time
    stream=BinanceUsdmOrderFlowStream("BTCUSDT")
    stamp=int(time.time()*1000)
    mark={"e":"markPriceUpdate","E":stamp,"s":"BTCUSDT","p":"90001.2","i":"90000.8","r":"0.0001","T":stamp+3_600_000}
    stream._apply_mark_price(mark,stamp+1)
    force={"e":"forceOrder","E":stamp+2,"o":{"s":"BTCUSDT","S":"SELL","o":"LIMIT","f":"IOC",
        "q":"1.5","p":"89900","ap":"89901","X":"FILLED","z":"1.5","T":stamp+2}}
    stream._apply_force_order(force,stamp+3)
    snap=stream.snapshot()
    assert snap["mark_price"]["mark_price"]=="90001.2"
    assert snap["liquidation_flow_60s"]["event_count"]==1
    assert snap["liquidation_flow_60s"]["sell_side_quantity"]==pytest.approx(1.5)
    assert stream.capture_events[-2]["event_type"]=="markPriceUpdate"
    assert stream.capture_events[-1]["event_type"]=="forceOrder"


def test_usdm_mark_price_and_force_order_normalizers_reject_bad_payloads():
    import time
    from app.binance_usdm_order_flow import FuturesOrderFlowError
    stamp=int(time.time()*1000)
    with pytest.raises(FuturesOrderFlowError):
        normalize_usdm_mark_price("BTCUSDT",{"e":"markPriceUpdate","E":stamp,"s":"ETHUSDT","p":"1","i":"1","r":"0","T":stamp+1},received_at_ms=stamp+1)
    with pytest.raises(FuturesOrderFlowError):
        normalize_usdm_force_order("BTCUSDT",{"e":"forceOrder","E":stamp,"o":{"s":"BTCUSDT","S":"UNKNOWN","o":"LIMIT","q":"1","p":"1","ap":"1","z":"1","T":stamp}},received_at_ms=stamp+1)


def test_usdm_stream_subscribes_to_symbol_scoped_mark_and_force_order_channels():
    stream=BinanceUsdmOrderFlowStream("BTCUSDT")
    assert "btcusdt@markPrice@1s" in stream.stream_url
    assert "btcusdt@forceOrder" in stream.stream_url


def test_usdm_stream_snapshot_preserves_provider_http_status():
    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    stream.last_error = "HTTP 451 restricted provider"
    stream.last_error_status_code = 451
    snapshot = stream.snapshot()
    assert snapshot["last_error_status_code"] == 451
    assert snapshot["last_error"] == "HTTP 451 restricted provider"


def test_usdm_stream_archives_rest_snapshot_before_depth_diffs_with_session_scoped_identity():
    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    snapshot = {
        "lastUpdateId": 100,
        "bids": [["90000", "2"], ["89999", "1"]],
        "asks": [["90001", "3"], ["90002", "1"]],
    }
    first = stream._apply_snapshot(snapshot, 1700000000000)
    assert first["event_type"] == "depthSnapshot"
    assert first["source"] == "REST_SNAPSHOT"
    assert first["event_key"] == f"{stream.session_id}:100"
    assert stream.sequence_valid is False
    stream._apply_depth(_depth(99, 101, 98))
    assert stream.capture_events[0]["event_type"] == "depthSnapshot"
    assert stream.capture_events[1]["event_type"] == "depthUpdate"
    assert stream.capture_events[1]["event_key"] == f"{stream.session_id}:101"

    prior_key = first["event_key"]
    stream.session_id = "abcdef0123456789abcdef0123456789"
    second = stream._apply_snapshot(snapshot, 1700000001000)
    assert second["payload"]["lastUpdateId"] == 100
    assert second["event_key"] != prior_key
    assert second["event_key"] == f"{stream.session_id}:100"


def test_usdm_stream_rebuilds_cvd_from_a_complete_utc_session_prefix(monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from app import binance_usdm_order_flow_backfill as backfill_module

    base = int(datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    stamp = base + 2_000
    # Keep this historical-session fixture deterministic and inside the
    # collector's documented 48-hour public aggTrade anchor window.
    monkeypatch.setattr(backfill_module.time, "time", lambda: (stamp + 1_000) / 1000)
    monkeypatch.setattr(backfill_module, "MIN_REQUEST_INTERVAL_SECONDS", 0.0)
    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    stream._apply_trade(
        {"a": 501, "p": "101", "q": "1", "T": stamp, "m": True},
        stamp + 1,
    )
    stream.sequence_valid = True

    class Response:
        status_code = 200
        headers = {}
        def __init__(self, payload):
            self.payload = payload
        def json(self):
            return self.payload
        def raise_for_status(self):
            return None

    class Client:
        async def get(self, url, params=None):
            if "startTime" in (params or {}):
                assert params == {"symbol": "BTCUSDT", "startTime": base, "limit": 1}
                return Response([{"a": 500, "p": "100", "q": "2", "T": base + 1_000, "m": False}])
            assert params == {"symbol": "BTCUSDT", "fromId": 500, "limit": 2}
            return Response([
                {"a": 500, "p": "100", "q": "2", "T": base + 1_000, "m": False},
                {"a": 501, "p": "101", "q": "1", "T": stamp, "m": True},
            ])

    asyncio.run(stream._attempt_utc_session_anchor(Client()))
    snapshot = stream.snapshot()
    assert snapshot["session_anchor_status"] == "COMPLETE_UTC_SESSION_PREFIX"
    assert snapshot["cvd"]["cvd_value"] == pytest.approx(1.0)
    assert snapshot["cvd"]["cvd_scope"] == "SINCE_UTC_SESSION_START"
    assert snapshot["trade_flow_60s"]["session_delta"] == pytest.approx(1.0)
    assert snapshot["trade_flow_60s"]["session_delta_coverage_complete"] is True


def test_usdm_stream_recovers_live_trade_id_gap_with_bounded_rest_backfill():
    import asyncio
    from datetime import datetime, timezone

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    rows = {
        101: {"a": 101, "p": "100", "q": "2", "T": now_ms - 1_000, "m": True},
    }

    class Response:
        status_code = 200
        headers = {}

        def json(self):
            return [rows[101]]

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self):
            self.calls = []

        async def get(self, url, params=None):
            self.calls.append(dict(params or {}))
            return Response()

    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    client = Client()

    async def run():
        await stream._apply_market_event(
            "aggTrade",
            {"a": 100, "p": "100", "q": "1", "T": now_ms - 2_000, "m": False},
            now_ms - 1_999,
            client,
        )
        await stream._apply_market_event(
            "aggTrade",
            {"a": 102, "p": "101", "q": "3", "T": now_ms, "m": False},
            now_ms,
            client,
        )

    asyncio.run(run())

    snapshot = stream.snapshot()
    assert client.calls == [{"symbol": "BTCUSDT", "fromId": 101, "limit": 1}]
    assert snapshot["cvd"]["last_agg_trade_id"] == 102
    assert snapshot["cvd"]["cvd_value"] == pytest.approx(2.0)
    assert snapshot["cvd"]["gap_detected"] is False
    assert snapshot["trade_integrity_status"] == "CONTIGUOUS_AFTER_REST_BACKFILL"
    assert snapshot["trade_flow_60s"]["trade_count"] == 3
    assert snapshot["trade_flow_60s"]["coverage"] == "OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE"
    assert [row["agg_trade_id"] for row in stream.recent_trades] == [100, 101, 102]
    assert stream.capture_events[-1]["source"] == "REST_GAP_BACKFILL"
    assert stream.capture_events[-1]["payload"]["a"] == 101


def test_usdm_stream_keeps_trade_flow_ineligible_when_gap_backfill_is_rate_limited():
    import asyncio
    import time
    from datetime import datetime, timezone

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    class Response:
        status_code = 429
        headers = {"Retry-After": "7", "X-MBX-USED-WEIGHT-1M": "2390"}

    class Client:
        async def get(self, url, params=None):
            return Response()

    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    client = Client()

    async def run():
        await stream._apply_market_event(
            "aggTrade",
            {"a": 200, "p": "100", "q": "1", "T": now_ms - 1_000, "m": False},
            now_ms - 999,
            client,
        )
        await stream._apply_market_event(
            "aggTrade",
            {"a": 202, "p": "101", "q": "1", "T": now_ms, "m": False},
            now_ms,
            client,
        )

    asyncio.run(run())

    snapshot = stream.snapshot()
    assert snapshot["cvd"]["gap_detected"] is True
    assert snapshot["cvd"]["cvd_value"] is None
    assert snapshot["trade_flow_60s"]["coverage"] == "INCOMPLETE_TRADE_ID_GAP"
    assert snapshot["trade_integrity_status"] == "RATE_LIMITED"
    assert snapshot["last_trade_backfill_error"]["status_code"] == 429
    assert snapshot["last_trade_backfill_error"]["retry_after_seconds"] == 7.0
    assert stream._gap_retry_not_before > time.monotonic()


def test_usdm_stream_clears_previous_session_anchor_metadata_on_utc_rollover():
    from datetime import datetime, timezone

    previous_ms = int(datetime(2026, 11, 30, 23, 59, 59, 900000, tzinfo=timezone.utc).timestamp() * 1000)
    next_ms = int(datetime(2026, 12, 1, 0, 0, 0, 100000, tzinfo=timezone.utc).timestamp() * 1000)
    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    stream.session_anchor_attempted = True
    stream.session_anchor_status = "COMPLETE_UTC_SESSION_PREFIX"
    stream.session_start_trade_id = 90
    stream.session_date_utc = "2026-11-30"

    stream._apply_trade(
        {"a": 100, "p": "100", "q": "1", "T": previous_ms, "m": False},
        previous_ms + 1,
    )
    stream._apply_trade(
        {"a": 101, "p": "101", "q": "1", "T": next_ms, "m": False},
        next_ms + 1,
    )

    snapshot = stream.snapshot()
    assert stream.session_anchor_attempted is False
    assert snapshot["session_anchor_status"] == "UTC_SESSION_ROLLOVER_REANCHOR_PENDING"
    assert snapshot["session_start_trade_id"] is None
    assert snapshot["session_date_utc"] == "2026-12-01"
    assert snapshot["cvd"]["session_delta"] is None
    assert snapshot["cvd"]["session_delta_coverage_complete"] is False


def test_usdm_live_stream_cvd_matches_causal_replay_after_session_anchor_and_gap_backfill(monkeypatch):
    import asyncio
    from datetime import date, datetime, timezone

    from app import binance_usdm_order_flow_backfill as backfill_module
    from app.binance_usdm_order_flow_replay import replay_usdm_order_flow_events

    session_date = date(2026, 12, 1)
    base_ms = int(datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    receive_ms = base_ms + 6_000
    monkeypatch.setattr(backfill_module.time, "time", lambda: receive_ms / 1000)
    monkeypatch.setattr(backfill_module, "MIN_REQUEST_INTERVAL_SECONDS", 0.0)

    rows = {
        100: {"a": 100, "p": "100", "q": "2", "T": base_ms + 100, "m": False},
        101: {"a": 101, "p": "101", "q": "1", "T": base_ms + 200, "m": True},
        102: {"a": 102, "p": "99", "q": "3", "T": base_ms + 4_000, "m": True},
        103: {"a": 103, "p": "102", "q": "4", "T": base_ms + 5_000, "m": False},
    }

    class Response:
        status_code = 200
        headers = {}

        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self):
            self.calls = []

        async def get(self, _url, params=None):
            params = dict(params or {})
            self.calls.append(params)
            if "startTime" in params:
                assert params == {
                    "symbol": "BTCUSDT",
                    "startTime": base_ms,
                    "limit": 1,
                }
                return Response([rows[100]])
            if params.get("fromId") == 100:
                assert params == {"symbol": "BTCUSDT", "fromId": 100, "limit": 2}
                return Response([rows[100], rows[101]])
            if params.get("fromId") == 102:
                assert params == {"symbol": "BTCUSDT", "fromId": 102, "limit": 1}
                return Response([rows[102]])
            raise AssertionError(f"Unexpected aggTrade request: {params}")

    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    stream.sequence_valid = True
    client = Client()

    async def run_stream():
        # The first observed event is later than the UTC session anchor.
        await stream._apply_market_event(
            "aggTrade", rows[101], base_ms + 300, client
        )
        # Skip ID 102 on the live stream; the bounded REST collector recovers it.
        await stream._apply_market_event(
            "aggTrade", rows[103], receive_ms, client
        )

    asyncio.run(run_stream())

    assert stream.session_anchor_status == "COMPLETE_UTC_SESSION_PREFIX"
    assert stream.session_start_trade_id == 100
    assert stream.trade_integrity_status == "CONTIGUOUS_AFTER_REST_BACKFILL"
    assert client.calls == [
        {"symbol": "BTCUSDT", "startTime": base_ms, "limit": 1},
        {"symbol": "BTCUSDT", "fromId": 100, "limit": 2},
        {"symbol": "BTCUSDT", "fromId": 102, "limit": 1},
    ]

    live = stream.cvd_state.snapshot()
    replay = replay_usdm_order_flow_events(
        "BTCUSDT",
        list(stream.capture_events),
        session_start_trade_id=100,
        session_date_utc=session_date,
    )

    # +2 aggressive buy -1 aggressive sell -3 aggressive sell +4 aggressive buy.
    assert live["cvd_value"] == pytest.approx(2.0)
    assert live["session_delta"] == pytest.approx(2.0)
    assert live["session_delta_coverage_complete"] is True
    assert replay["cvd_value"] == pytest.approx(live["cvd_value"])
    assert replay["session_delta"] == pytest.approx(live["session_delta"])
    assert replay["session_delta_coverage_complete"] is True
    assert replay["last_agg_trade_id"] == live["last_agg_trade_id"] == 103
    assert replay["observed_quote_delta"] == pytest.approx(210.0)
    assert replay["duplicate_trade_count"] == 1
    assert replay["backfill_recoveries"] == 2
    assert replay["data_provenance"]["ohlcv_volume_used_for_delta"] is False



@pytest.mark.parametrize(
    ("new_session_anchor_mode", "expected_anchor_status"),
    [
        ("rate_limited", "RATE_LIMITED"),
        ("empty", "NO_TRADE_AFTER_UTC_SESSION_START"),
    ],
)
def test_usdm_live_stream_reconnect_rollover_matches_replay_and_never_reuses_old_session_anchor(
    monkeypatch, new_session_anchor_mode, expected_anchor_status
):
    """C39: preserve symbol-global CVD across reconnects but fail closed at UTC rollover."""
    import asyncio
    from datetime import date, datetime, timezone

    from app import binance_usdm_order_flow_backfill as backfill_module
    from app.binance_usdm_order_flow_replay import replay_usdm_order_flow_events

    session_one = date(2026, 12, 1)
    session_two = date(2026, 12, 2)
    day_one_ms = int(datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    day_two_ms = int(datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    now_ms = day_two_ms + 5_000
    monkeypatch.setattr(backfill_module.time, "time", lambda: now_ms / 1000)
    monkeypatch.setattr(backfill_module, "MIN_REQUEST_INTERVAL_SECONDS", 0.0)

    rows = {
        100: {"a": 100, "p": "100", "q": "2", "T": day_one_ms + 1_000, "m": False},
        101: {"a": 101, "p": "101", "q": "1", "T": day_one_ms + 86_399_000, "m": True},
        102: {"a": 102, "p": "102", "q": "3", "T": day_two_ms + 1_000, "m": False},
        103: {"a": 103, "p": "99", "q": "4", "T": day_two_ms + 2_000, "m": True},
    }

    class Response:
        def __init__(self, payload, *, status_code=200, headers=None):
            self.payload = payload
            self.status_code = status_code
            self.headers = headers or {}

        def json(self):
            return self.payload

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self):
            self.calls = []

        async def get(self, _url, params=None):
            params = dict(params or {})
            self.calls.append(params)
            if params == {"symbol": "BTCUSDT", "startTime": day_one_ms, "limit": 1}:
                return Response([rows[100]])
            if params == {"symbol": "BTCUSDT", "fromId": 100, "limit": 2}:
                return Response([rows[100], rows[101]])
            if params == {"symbol": "BTCUSDT", "startTime": day_two_ms, "limit": 1}:
                if new_session_anchor_mode == "rate_limited":
                    return Response(
                        None,
                        status_code=429,
                        headers={"Retry-After": "7", "X-MBX-USED-WEIGHT-1M": "2390"},
                    )
                return Response([])
            raise AssertionError(f"Unexpected aggTrade request: {params}")

    stream = BinanceUsdmOrderFlowStream("BTCUSDT")
    client = Client()
    session_ids = [
        "0123456789abcdef0123456789abcdef",
        "abcdef0123456789abcdef0123456789",
        "fedcba9876543210fedcba9876543210",
    ]

    async def apply_trade(session_id, trade_id, received_at_ms):
        # Mirrors the state reset performed by run() after each successful reconnect.
        stream.session_id = session_id
        stream.recent_trades.clear()
        stream.last_trade = None
        stream.last_trade_at = None
        stream.last_mark_price = None
        stream.last_mark_price_at = None
        stream.recent_liquidations.clear()
        # A valid depth bootstrap has completed for this simulated stream session.
        stream.sequence_valid = True
        await stream._apply_market_event(
            "aggTrade", rows[trade_id], received_at_ms, client
        )

    async def scenario():
        # First stream session: seed from a late-day trade, then prove the complete
        # UTC-day prefix through the bounded REST anchor and contiguous ID fetch.
        await apply_trade(session_ids[0], 101, day_two_ms + 2_000)
        assert stream.session_anchor_status == "COMPLETE_UTC_SESSION_PREFIX"
        assert stream.session_start_trade_id == 100
        assert stream.cvd_state.snapshot()["session_delta_coverage_complete"] is True

        # First reconnect crosses UTC midnight. The old session anchor must be
        # invalidated before the new-day anchor request is attempted.
        await apply_trade(session_ids[1], 102, day_two_ms + 6_000)
        assert stream.session_anchor_status == expected_anchor_status
        assert stream.session_start_trade_id is None
        assert stream.session_date_utc == session_two.isoformat()
        assert stream.cvd_state.snapshot()["session_start_trade_id"] is None
        assert stream.cvd_state.snapshot()["session_delta"] is None
        assert stream.cvd_state.snapshot()["session_delta_coverage_complete"] is False

        # A second reconnect on the same UTC date must not resurrect the previous
        # day's anchor or hammer a provider that is blocked / has no anchor row.
        await apply_trade(session_ids[2], 103, day_two_ms + 7_000)
        assert stream.session_start_trade_id is None
        assert stream.session_date_utc == session_two.isoformat()
        assert stream.session_anchor_status == expected_anchor_status
        assert stream.cvd_state.snapshot()["session_delta"] is None

    asyncio.run(scenario())

    assert client.calls == [
        {"symbol": "BTCUSDT", "startTime": day_one_ms, "limit": 1},
        {"symbol": "BTCUSDT", "fromId": 100, "limit": 2},
        {"symbol": "BTCUSDT", "startTime": day_two_ms, "limit": 1},
    ]

    live = stream.cvd_state.snapshot()
    replay = replay_usdm_order_flow_events(
        "BTCUSDT",
        list(stream.capture_events),
        session_start_trade_id=100,
        session_date_utc=session_one,
    )

    # +2 -1 +3 -4 = 0 base quantity; quote delta is +200 -101 +306 -396 = +9.
    assert live["cvd_value"] == pytest.approx(0.0)
    assert live["coverage_complete"] is True
    assert live["session_date_utc"] == session_two.isoformat()
    assert live["session_delta"] is None
    assert live["session_delta_coverage_complete"] is False
    assert replay["cvd_value"] == pytest.approx(live["cvd_value"])
    assert replay["last_agg_trade_id"] == live["last_agg_trade_id"] == 103
    assert replay["observed_quote_delta"] == pytest.approx(9.0)
    assert replay["session_date_utc"] == session_two.isoformat()
    assert replay["session_delta"] is None
    assert replay["session_delta_coverage_complete"] is False
    assert replay["duplicate_trade_count"] == 1
    assert replay["stream_session_count"] == 3
    assert replay["data_provenance"]["ohlcv_volume_used_for_delta"] is False
