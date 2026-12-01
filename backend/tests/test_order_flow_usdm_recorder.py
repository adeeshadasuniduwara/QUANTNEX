from datetime import datetime, timezone

import pytest
from app.order_flow_usdm_recorder import MARKET_TYPE, UsdmRawEventError, _validate_event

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


def _session_anchor_event(*, session="0123456789abcdef0123456789abcdef", trade_id=500):
    session_date = "2026-11-30"
    start_ms = int(datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    first_trade_ms = start_ms + 1_000
    return {
        "market_type": MARKET_TYPE,
        "symbol": "BTCUSDT",
        "event_type": "sessionAnchor",
        "event_key": f"{session}:{session_date}",
        "event_time_ms": first_trade_ms,
        "received_at_ms": first_trade_ms + 1_000,
        "source": "REST_SESSION_ANCHOR",
        "stream_session_id": session,
        "sequence_first": trade_id,
        "sequence_last": trade_id,
        "payload": {
            "market_type": MARKET_TYPE,
            "symbol": "BTCUSDT",
            "session_timezone": "UTC",
            "session_date_utc": session_date,
            "session_start_ms": start_ms,
            "session_start_trade_id": trade_id,
            "first_trade_time_ms": first_trade_ms,
            "source": "BINANCE_USDM_PUBLIC_AGGTRADES_STARTTIME",
            "coverage": "ANCHOR_ONLY_NOT_FULL_SESSION",
        },
    }


def test_usdm_recorder_accepts_explicit_utc_session_anchor_metadata():
    validated = _validate_event(_session_anchor_event())
    assert validated[0] == "BTCUSDT"
    assert validated[1] == "sessionAnchor"
    assert validated[2] == "0123456789abcdef0123456789abcdef:2026-11-30"


def test_usdm_recorder_rejects_mismatched_utc_session_anchor_sequence_and_date():
    anchor = _session_anchor_event()
    anchor["sequence_first"] = 499
    with pytest.raises(UsdmRawEventError, match="identity, date, sequence"):
        _validate_event(anchor)

    anchor = _session_anchor_event()
    anchor["payload"]["first_trade_time_ms"] -= 86_400_000
    anchor["event_time_ms"] -= 86_400_000
    with pytest.raises(UsdmRawEventError, match="identity, date, sequence"):
        _validate_event(anchor)
