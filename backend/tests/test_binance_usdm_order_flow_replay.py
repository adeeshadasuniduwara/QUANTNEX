from datetime import date, datetime, timezone

import pytest

from app.binance_usdm_order_flow_replay import (
    UsdmOrderFlowReplayError,
    replay_usdm_order_flow_events,
)
from app.binance_usdm_order_flow import MARKET_TYPE


SESSION_A = "0123456789abcdef0123456789abcdef"
SESSION_B = "abcdef0123456789abcdef0123456789"
BASE_UTC_MS = 1795910400000  # 2026-11-29T00:00:00Z


def _trade(trade_id, quantity, *, received, maker=False, session=SESSION_A, price="100"):
    event_time = received - 1
    return {
        "market_type": MARKET_TYPE,
        "symbol": "BTCUSDT",
        "event_type": "aggTrade",
        "event_key": str(trade_id),
        "event_time_ms": event_time,
        "received_at_ms": received,
        "source": "WEBSOCKET",
        "stream_session_id": session,
        "payload": {
            "a": trade_id, "p": price, "q": str(quantity),
            "T": event_time, "m": maker,
        },
    }


def _backfill(trade_id, quantity, *, received, event_time=None, maker=False, session=SESSION_B, price="100"):
    row = _trade(
        trade_id, quantity, received=received, maker=maker,
        session=session, price=price,
    )
    if event_time is not None:
        row["event_time_ms"] = event_time
        row["payload"]["T"] = event_time
    row["source"] = "REST_GAP_BACKFILL"
    return row


def _snapshot(session, update_id, *, received, bids=None, asks=None):
    return {
        "market_type": MARKET_TYPE,
        "symbol": "BTCUSDT",
        "event_type": "depthSnapshot",
        "event_key": f"{session}:{update_id}",
        "event_time_ms": received,
        "received_at_ms": received,
        "source": "REST_SNAPSHOT",
        "stream_session_id": session,
        "sequence_first": update_id,
        "sequence_last": update_id,
        "payload": {
            "lastUpdateId": update_id,
            "bids": bids or [["100", "2"], ["99.9", "1"]],
            "asks": asks or [["100.1", "3"], ["100.2", "1"]],
        },
    }


def _session_anchor(session, session_date, trade_id, *, first_trade_time, received):
    start = datetime.fromisoformat(session_date).replace(tzinfo=timezone.utc)
    start_ms = int(start.timestamp() * 1000)
    return {
        "market_type": MARKET_TYPE,
        "symbol": "BTCUSDT",
        "event_type": "sessionAnchor",
        "event_key": f"{session}:{session_date}",
        "event_time_ms": first_trade_time,
        "received_at_ms": received,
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
            "first_trade_time_ms": first_trade_time,
            "source": "BINANCE_USDM_PUBLIC_AGGTRADES_STARTTIME",
            "coverage": "ANCHOR_ONLY_NOT_FULL_SESSION",
        },
    }


def _depth(session, first, last, previous, *, received, bids=None, asks=None):
    event_time = received - 1
    return {
        "market_type": MARKET_TYPE,
        "symbol": "BTCUSDT",
        "event_type": "depthUpdate",
        "event_key": f"{session}:{last}",
        "event_time_ms": event_time,
        "received_at_ms": received,
        "source": "WEBSOCKET",
        "stream_session_id": session,
        "sequence_first": first,
        "sequence_last": last,
        "payload": {
            "U": first, "u": last, "pu": previous, "E": event_time,
            "b": bids or [], "a": asks or [],
        },
    }


def test_usdm_replay_computes_aggressor_cvd_and_utc_session_delta_from_anchor():
    events = [
        _trade(100, 2, received=BASE_UTC_MS + 1_000, price="100"),
        _trade(101, 1, received=BASE_UTC_MS + 1_100, maker=True, price="101"),
        _trade(102, 3, received=BASE_UTC_MS + 1_200, price="99"),
    ]
    result = replay_usdm_order_flow_events(
        "BTCUSDT", events,
        session_start_trade_id=100,
        session_date_utc=date(2026, 11, 29),
    )
    assert result["cvd_value"] == pytest.approx(4.0)
    assert result["session_delta"] == pytest.approx(4.0)
    assert result["session_delta_coverage_complete"] is True
    assert result["observed_quote_delta"] == pytest.approx(396.0)
    assert result["cvd_scope"] == "SINCE_UTC_SESSION_START"
    assert result["session_timezone"] == "UTC"
    assert result["data_provenance"]["ohlcv_volume_used_for_delta"] is False


def test_usdm_replay_deduplicates_symbol_global_trade_ids_across_reconnects():
    first = _trade(200, 2, received=2_000, session=SESSION_A)
    duplicate = _trade(200, 2, received=2_100, session=SESSION_B)
    duplicate["event_time_ms"] = first["event_time_ms"]
    duplicate["payload"]["T"] = first["payload"]["T"]
    next_trade = _trade(201, 1, received=2_200, maker=True, session=SESSION_B)
    result = replay_usdm_order_flow_events("BTCUSDT", [first, duplicate, next_trade])
    assert result["cvd_value"] == pytest.approx(1.0)
    assert result["duplicate_trade_count"] == 1
    assert result["stream_session_count"] == 2
    assert result["cvd_status"] == "COMPLETE_SINCE_STATE_SEED"
    assert result["cvd_scope"] == "SINCE_STATE_SEED"
    assert result["session_delta"] is None
    assert result["session_delta_coverage_complete"] is False


def test_usdm_replay_trade_id_gap_keeps_cvd_and_session_delta_incomplete():
    events = [
        _trade(300, 1, received=BASE_UTC_MS + 3_000),
        _trade(302, 3, received=BASE_UTC_MS + 3_100),
        _trade(303, 1, received=BASE_UTC_MS + 3_200),
    ]
    result = replay_usdm_order_flow_events(
        "BTCUSDT", events,
        session_start_trade_id=300,
        session_date_utc="2026-11-29",
    )
    assert result["cvd_value"] is None
    assert result["session_delta"] is None
    assert result["trade_gap_detected"] is True
    assert result["trade_integrity"] == "ID_GAP_UNRECOVERED"


def test_usdm_replay_rest_gap_backfill_recovers_cvd_and_pending_live_trades():
    events = [
        _trade(400, 1, received=BASE_UTC_MS + 4_000),
        _trade(402, 3, received=BASE_UTC_MS + 4_100),
        _trade(403, 4, received=BASE_UTC_MS + 4_200),
        _backfill(401, 2, received=BASE_UTC_MS + 4_300, event_time=BASE_UTC_MS + 4_098),
    ]
    result = replay_usdm_order_flow_events(
        "BTCUSDT", events,
        session_start_trade_id=400,
        session_date_utc="2026-11-29",
    )
    assert result["cvd_value"] == pytest.approx(10.0)
    assert result["session_delta"] == pytest.approx(10.0)
    assert result["session_delta_coverage_complete"] is True
    assert result["trade_gap_detected"] is False
    assert result["backfill_recoveries"] == 1


def test_usdm_replay_utc_rollover_preserves_cvd_but_not_new_session_delta():
    day_one = int(datetime(2026, 11, 28, 23, 59, tzinfo=timezone.utc).timestamp() * 1000)
    day_two = int(datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    first = _trade(500, 2, received=day_one + 2, price="100")
    first["event_time_ms"] = day_one
    first["payload"]["T"] = day_one
    second = _trade(501, 3, received=day_two + 2, price="100")
    second["event_time_ms"] = day_two
    second["payload"]["T"] = day_two
    result = replay_usdm_order_flow_events(
        "BTCUSDT", [first, second],
        session_start_trade_id=500,
        session_date_utc="2026-11-28",
    )
    assert result["cvd_value"] == pytest.approx(5.0)
    assert result["session_date_utc"] == "2026-11-29"
    assert result["session_delta"] is None
    assert result["session_delta_coverage_complete"] is False


def test_usdm_replay_bridges_rest_snapshot_and_continuous_pu_chain():
    events = [
        _snapshot(SESSION_A, 100, received=5_000),
        _depth(SESSION_A, 99, 101, 98, received=5_100, bids=[["100", "4"]]),
        _depth(SESSION_A, 102, 103, 101, received=5_200, asks=[["100.1", "1"]]),
    ]
    result = replay_usdm_order_flow_events("BTCUSDT", events)
    depth = result["depth"]
    assert depth["sequence_valid"] is True
    assert depth["status"] == "SEQUENCE_VALID"
    assert depth["snapshot_update_id"] == 100
    assert depth["last_update_id"] == 103
    assert depth["spread_bps"] == pytest.approx(9.995, rel=1e-3)
    assert depth["bid_quote_depth"] > depth["ask_quote_depth"]


def test_usdm_replay_invalidates_gap_then_rebuilds_same_update_id_in_new_session():
    events = [
        _snapshot(SESSION_A, 100, received=6_000),
        _depth(SESSION_A, 99, 101, 98, received=6_100),
        _depth(SESSION_A, 103, 104, 99, received=6_200),
        _snapshot(SESSION_B, 100, received=6_300),
        _depth(SESSION_B, 99, 101, 98, received=6_400),
    ]
    result = replay_usdm_order_flow_events("BTCUSDT", events)
    assert result["depth_snapshot_count"] == 2
    assert result["depth_gap_count"] == 1
    assert result["depth"]["sequence_valid"] is True
    assert result["depth"]["snapshot_update_id"] == 100
    assert result["depth"]["last_update_id"] == 101
    assert result["interleaved_stream_sessions"] is False


def test_usdm_replay_never_uses_depth_diff_without_a_session_snapshot():
    event = _depth(SESSION_A, 101, 102, 100, received=7_000)
    result = replay_usdm_order_flow_events("BTCUSDT", [event])
    assert result["depth"]["sequence_valid"] is False
    assert result["depth"]["status"] == "MISSING_SNAPSHOT"
    assert result["depth"]["spread_bps"] is None


def test_usdm_replay_rejects_conflicting_duplicate_trade_ids():
    events = [
        _trade(800, 1, received=8_000, session=SESSION_A),
        _trade(800, 2, received=8_100, session=SESSION_B),
        _trade(801, 1, received=8_200, session=SESSION_B),
    ]
    result = replay_usdm_order_flow_events("BTCUSDT", events)
    assert result["conflicting_trade_duplicate"] is True
    assert result["cvd_value"] is None
    assert result["cvd_status"] == "INVALID_CONFLICTING_DUPLICATE"


def test_usdm_replay_rejects_cross_market_events_and_invalid_session_anchors():
    event = _trade(900, 1, received=9_000)
    with pytest.raises(UsdmOrderFlowReplayError, match="cannot mix"):
        replay_usdm_order_flow_events("ETHUSDT", [event])
    with pytest.raises(UsdmOrderFlowReplayError, match="requires both"):
        replay_usdm_order_flow_events(
            "BTCUSDT", [event], session_start_trade_id=900
        )


def test_usdm_replay_out_of_order_unique_trade_id_invalidates_cvd_and_session_delta():
    events = [
        _trade(950, 2, received=BASE_UTC_MS + 9_500),
        _trade(951, 1, received=BASE_UTC_MS + 9_600),
        _trade(949, 4, received=BASE_UTC_MS + 9_700),
    ]
    result = replay_usdm_order_flow_events(
        "BTCUSDT", events,
        session_start_trade_id=950,
        session_date_utc="2026-11-29",
    )
    assert result["out_of_order_trade_id"] is True
    assert result["trade_integrity"] == "OUT_OF_ORDER_TRADE_ID"
    assert result["cvd_value"] is None
    assert result["cvd_status"] == "INVALID_OUT_OF_ORDER_TRADE_ID"
    assert result["session_delta"] is None


def test_usdm_replay_uses_archived_session_anchor_to_recover_prefix_without_arguments():
    first_trade_time = BASE_UTC_MS + 1_000
    live_successor = _trade(
        401, 1, received=BASE_UTC_MS + 2_000, maker=True, session=SESSION_A
    )
    anchor = _session_anchor(
        SESSION_A, "2026-11-29", 400,
        first_trade_time=first_trade_time,
        received=BASE_UTC_MS + 3_000,
    )
    backfill_first = _backfill(
        400, 2, received=BASE_UTC_MS + 4_000,
        event_time=first_trade_time, maker=False, session=SESSION_A,
    )
    backfill_successor = _backfill(
        401, 1, received=BASE_UTC_MS + 4_000,
        event_time=live_successor["event_time_ms"], maker=True, session=SESSION_A,
    )

    result = replay_usdm_order_flow_events(
        "BTCUSDT",
        [live_successor, anchor, backfill_first, backfill_successor],
    )

    assert result["session_anchor_count"] == 1
    assert result["session_anchor_dates"] == ["2026-11-29"]
    assert result["cvd_seed_trade_id"] == 400
    assert result["cvd_scope"] == "SINCE_UTC_SESSION_START"
    assert result["cvd_value"] == pytest.approx(1.0)
    assert result["session_delta"] == pytest.approx(1.0)
    assert result["session_delta_coverage_complete"] is True
    assert result["backfill_recoveries"] == 1
    assert result["trade_gap_detected"] is False


def test_usdm_replay_fails_closed_on_conflicting_archived_session_anchors():
    first = _session_anchor(
        SESSION_A, "2026-11-29", 400,
        first_trade_time=BASE_UTC_MS + 1_000,
        received=BASE_UTC_MS + 2_000,
    )
    conflicting = _session_anchor(
        SESSION_B, "2026-11-29", 401,
        first_trade_time=BASE_UTC_MS + 1_100,
        received=BASE_UTC_MS + 2_100,
    )
    trade = _trade(401, 1, received=BASE_UTC_MS + 3_000, session=SESSION_B)

    result = replay_usdm_order_flow_events("BTCUSDT", [first, conflicting, trade])

    assert result["conflicting_session_anchor"] is True
    assert result["trade_integrity"] == "CONFLICTING_SESSION_ANCHOR"
    assert result["cvd_value"] is None
    assert result["cvd_status"] == "INVALID_CONFLICTING_SESSION_ANCHOR"
    assert result["session_delta"] is None
    assert result["session_delta_coverage_complete"] is False
