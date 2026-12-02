from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import OrderFlowMarketEvent
from app.binance_usdm_order_flow_replay import replay_usdm_order_flow_events
from app.order_flow_usdm_recorder import (
    MARKET_TYPE,
    UsdmRawEventError,
    _validate_event,
    load_usdm_market_events_by_receive_time,
    record_usdm_market_events,
)

@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()

def _event(**overrides):
    row={
        "market_type":MARKET_TYPE,"symbol":"BTCUSDT","event_type":"aggTrade",
        "event_key":"123","event_time_ms":1700000000000,"received_at_ms":1700000000001,
        "source":"WEBSOCKET","stream_session_id":"0123456789abcdef0123456789abcdef",
        "payload":{"a":123,"p":"90000","q":"0.1","T":1700000000000,"m":False},
    }
    row.update(overrides)
    return row

def test_usdm_recorder_accepts_normalized_futures_trade():
    validated=_validate_event(_event())
    assert validated[0]=="BTCUSDT"
    assert validated[1]=="aggTrade"
    assert validated[2]=="123"

def test_usdm_recorder_rejects_spot_and_unknown_event_namespaces():
    with pytest.raises(UsdmRawEventError,match="Only normalized"):
        _validate_event(_event(market_type="BINANCE_SPOT"))
    with pytest.raises(UsdmRawEventError,match="Unsupported"):
        _validate_event(_event(event_type="unknownDepth"))

def test_usdm_recorder_rejects_invalid_sequence_and_session_identity():
    with pytest.raises(UsdmRawEventError,match="sequence range"):
        _validate_event(_event(event_type="depthUpdate",
            sequence_first=201,sequence_last=200,event_key="0123456789abcdef0123456789abcdef:200",payload={"U":201,"u":200,"pu":199,"E":1700000000000,"b":[],"a":[]}))
    with pytest.raises(UsdmRawEventError,match="source or stream session"):
        _validate_event(_event(stream_session_id="not-a-session"))


def test_usdm_recorder_accepts_mark_price_and_force_order_events():
    mark=_event(event_type="markPriceUpdate",event_key="1700000000000",
        payload={"e":"markPriceUpdate","s":"BTCUSDT","E":1700000000000,"p":"90000","i":"89999","r":"0.0001","T":1700003600000})
    force=_event(event_type="forceOrder",event_key="abcdef1234567890",
        payload={"e":"forceOrder","E":1700000000000,"o":{"s":"BTCUSDT","S":"SELL","o":"LIMIT","f":"IOC",
            "q":"2","p":"90000","ap":"90001","X":"FILLED","z":"2","T":1700000000000}})
    assert _validate_event(mark)[1]=="markPriceUpdate"
    assert _validate_event(force)[1]=="forceOrder"


def test_usdm_recorder_rejects_malformed_derivatives_events():
    bad_mark=_event(event_type="markPriceUpdate",event_key="1700000000000",
        payload={"e":"markPriceUpdate","s":"BTCUSDT","E":1700000000000,"p":"NaN","i":"90000","r":"0","T":1700003600000})
    bad_force=_event(event_type="forceOrder",event_key="bad",
        payload={"e":"forceOrder","E":1700000000000,"o":{"s":"BTCUSDT","S":"SELL","q":"1","p":"1","ap":"1","z":"2","T":1700000000000}})
    with pytest.raises(UsdmRawEventError,match="mark-price"):
        _validate_event(bad_mark)
    with pytest.raises(UsdmRawEventError,match="force-order"):
        _validate_event(bad_force)


def test_usdm_recorder_accepts_session_scoped_rest_depth_snapshot_and_gap_backfill():
    session = "0123456789abcdef0123456789abcdef"
    received = 1700000000001
    snapshot = _event(
        event_type="depthSnapshot",
        event_key=f"{session}:100",
        event_time_ms=received,
        received_at_ms=received,
        source="REST_SNAPSHOT",
        sequence_first=100,
        sequence_last=100,
        payload={
            "lastUpdateId": 100,
            "bids": [["90000", "2"], ["89999", "1"]],
            "asks": [["90001", "3"], ["90002", "1"]],
        },
    )
    backfill = _event(source="REST_GAP_BACKFILL")
    assert _validate_event(snapshot)[1] == "depthSnapshot"
    assert _validate_event(backfill)[1] == "aggTrade"


def test_usdm_recorder_rejects_unscoped_or_invalid_depth_snapshot_events():
    session = "0123456789abcdef0123456789abcdef"
    received = 1700000000001
    base = _event(
        event_type="depthSnapshot",
        event_key="100",
        event_time_ms=received,
        received_at_ms=received,
        source="REST_SNAPSHOT",
        sequence_first=100,
        sequence_last=100,
        payload={
            "lastUpdateId": 100,
            "bids": [["90001", "2"]],
            "asks": [["90000", "3"]],
        },
    )
    with pytest.raises(UsdmRawEventError, match="identity or sequence"):
        _validate_event(base)
    crossed = {
        **base,
        "event_key": f"{session}:100",
        "payload": {
            "lastUpdateId": 100,
            "bids": [["90001", "2"]],
            "asks": [["90000", "3"]],
        },
    }
    with pytest.raises(UsdmRawEventError, match="crossed or locked"):
        _validate_event(crossed)


def test_usdm_recorder_rejects_rest_gap_backfill_for_non_trade_events():
    with pytest.raises(UsdmRawEventError, match="depth event requires"):
        _validate_event(_event(
            source="REST_GAP_BACKFILL",
            event_type="depthUpdate",
            event_key="0123456789abcdef0123456789abcdef:200",
            sequence_first=200,
            sequence_last=200,
            payload={"U": 200, "u": 200, "pu": 199, "E": 1700000000000, "b": [], "a": []},
        ))



def _archived_trade(trade_id, price, quantity, *, event_time, received, maker, source, session):
    return {
        "market_type": MARKET_TYPE,
        "symbol": "BTCUSDT",
        "event_type": "aggTrade",
        "event_key": str(trade_id),
        "event_time_ms": event_time,
        "received_at_ms": received,
        "source": source,
        "stream_session_id": session,
        "payload": {
            "a": trade_id,
            "p": str(price),
            "q": str(quantity),
            "T": event_time,
            "m": maker,
        },
    }


def test_usdm_receive_time_archive_replays_late_backfill_across_reconnects_and_utc_rollover(db):
    day_one = int(datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    day_two = int(datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    session_a = "0123456789abcdef0123456789abcdef"
    session_b = "abcdef0123456789abcdef0123456789"
    session_c = "fedcba9876543210fedcba9876543210"

    events = [
        # The live successor arrives before the REST gap row; exchange time and
        # receive time therefore have intentionally different orderings.
        _archived_trade(
            101, "101", "1", event_time=day_one + 86_399_000,
            received=day_two + 2_000, maker=True, source="WEBSOCKET", session=session_a,
        ),
        _archived_trade(
            100, "100", "2", event_time=day_one + 1_000,
            received=day_two + 5_000, maker=False, source="REST_GAP_BACKFILL", session=session_a,
        ),
        _archived_trade(
            102, "102", "3", event_time=day_two + 1_000,
            received=day_two + 6_000, maker=False, source="WEBSOCKET", session=session_b,
        ),
        _archived_trade(
            103, "99", "4", event_time=day_two + 2_000,
            received=day_two + 7_000, maker=True, source="WEBSOCKET", session=session_c,
        ),
    ]
    now = datetime.fromtimestamp((day_two + 8_000) / 1000, timezone.utc)
    stored = record_usdm_market_events(db, events, now=now)
    assert stored["stored"] == 4
    assert stored["duplicates"] == 0
    assert db.query(OrderFlowMarketEvent).count() == 4

    loaded = load_usdm_market_events_by_receive_time(
        db, "BTCUSDT", day_two + 1_000, day_two + 8_000, limit=10
    )
    assert loaded["time_basis"] == "RECEIVED_AT_MS"
    assert loaded["truncated"] is False
    assert loaded["total_count"] == loaded["returned_count"] == 4
    assert [row["payload"]["a"] for row in loaded["events"]] == [101, 100, 102, 103]
    assert loaded["events"][1]["event_time_ms"] < loaded["events"][0]["event_time_ms"]
    assert loaded["events"][1]["source"] == "REST_GAP_BACKFILL"

    replay = replay_usdm_order_flow_events(
        "BTCUSDT",
        loaded["events"],
        session_start_trade_id=100,
        session_date_utc=date(2026, 12, 1),
    )
    assert replay["cvd_value"] == pytest.approx(0.0)
    assert replay["observed_quote_delta"] == pytest.approx(9.0)
    assert replay["last_agg_trade_id"] == 103
    assert replay["trade_gap_detected"] is False
    assert replay["backfill_recoveries"] == 1
    assert replay["stream_session_count"] == 3
    assert replay["session_date_utc"] == "2026-12-02"
    assert replay["session_delta"] is None
    assert replay["session_delta_coverage_complete"] is False
    assert replay["data_provenance"]["ohlcv_volume_used_for_delta"] is False

    bounded = load_usdm_market_events_by_receive_time(
        db, "BTCUSDT", day_two + 1_000, day_two + 8_000, limit=2
    )
    assert bounded["total_count"] == 4
    assert bounded["returned_count"] == 2
    assert bounded["truncated"] is True
    assert [row["payload"]["a"] for row in bounded["events"]] == [102, 103]


@pytest.mark.parametrize(
    ("symbol", "start_ms", "end_ms", "limit"),
    [
        ("BTC/USDT", 1, 2, 10),
        ("BTCUSDT", True, 2, 10),
        ("BTCUSDT", 2, 1, 10),
        ("BTCUSDT", 1, 2, 5001),
    ],
)
def test_usdm_receive_time_archive_loader_rejects_invalid_bounds(db, symbol, start_ms, end_ms, limit):
    with pytest.raises(ValueError):
        load_usdm_market_events_by_receive_time(db, symbol, start_ms, end_ms, limit=limit)
