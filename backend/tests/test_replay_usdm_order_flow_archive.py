from datetime import date, datetime, timezone
import json
from pathlib import Path

import pytest

import replay_usdm_order_flow_archive as archive_cli
from replay_usdm_order_flow_archive import (
    UsdmArchiveReplayCliError,
    build_replay_document,
    parse_utc_range,
    write_replay_document_atomic,
)

MARKET_TYPE = "BINANCE_USDM_FUTURES"
SESSION_A = "0123456789abcdef0123456789abcdef"
SESSION_B = "abcdef0123456789abcdef0123456789"
SESSION_C = "fedcba9876543210fedcba9876543210"
DAY_ONE_MS = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp() * 1000)
DAY_TWO_MS = int(datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp() * 1000)
START_MS = DAY_TWO_MS + 1_000
END_MS = DAY_TWO_MS + 8_000


def _trade(
    trade_id,
    price,
    quantity,
    *,
    event_time,
    received,
    maker,
    source="WEBSOCKET",
    session=SESSION_A,
):
    return {
        "id": trade_id,
        "market_type": MARKET_TYPE,
        "symbol": "BTCUSDT",
        "event_type": "aggTrade",
        "event_key": str(trade_id),
        "event_time_ms": event_time,
        "received_at_ms": received,
        "candle_bucket_ms": event_time // 60_000 * 60_000,
        "source": source,
        "stream_session_id": session,
        "sequence_first": None,
        "sequence_last": None,
        "payload": {
            "a": trade_id,
            "p": str(price),
            "q": str(quantity),
            "T": event_time,
            "m": maker,
        },
    }


def _events():
    return [
        # A live successor arrives before the late REST gap-backfill predecessor.
        _trade(
            101, "101", "1",
            event_time=DAY_ONE_MS + 86_399_000,
            received=START_MS + 1_000,
            maker=True,
            session=SESSION_A,
        ),
        _trade(
            100, "100", "2",
            event_time=DAY_ONE_MS + 1_000,
            received=START_MS + 2_000,
            maker=False,
            source="REST_GAP_BACKFILL",
            session=SESSION_A,
        ),
        _trade(
            102, "102", "3",
            event_time=DAY_TWO_MS + 1_000,
            received=START_MS + 5_000,
            maker=False,
            session=SESSION_B,
        ),
        _trade(
            103, "99", "4",
            event_time=DAY_TWO_MS + 2_000,
            received=START_MS + 6_000,
            maker=True,
            session=SESSION_C,
        ),
    ]


def _loaded(events=None, *, truncated=False, total_count=None, returned_count=None, time_basis="RECEIVED_AT_MS"):
    rows = _events() if events is None else events
    return {
        "events": rows,
        "total_count": len(rows) if total_count is None else total_count,
        "returned_count": len(rows) if returned_count is None else returned_count,
        "truncated": truncated,
        "time_basis": time_basis,
        "selection": "LATEST_EVENTS_IN_WINDOW_RETURNED_IN_CHRONOLOGICAL_RECEIVE_ORDER",
    }


def test_parse_utc_range_requires_aware_ordered_receive_timestamps():
    start, end = parse_utc_range(
        "2026-12-02T00:00:01Z", "2026-12-02T00:00:08+00:00"
    )
    assert start == START_MS
    assert end == END_MS
    with pytest.raises(UsdmArchiveReplayCliError, match="timezone"):
        parse_utc_range("2026-12-02T00:00:01", "2026-12-02T00:00:08Z")
    with pytest.raises(UsdmArchiveReplayCliError, match="later"):
        parse_utc_range("2026-12-02T00:00:08Z", "2026-12-02T00:00:01Z")


def test_replay_document_uses_receive_time_order_and_keeps_coverage_unproven():
    document = build_replay_document(
        "btcusdt",
        START_MS,
        END_MS,
        _loaded(),
        session_start_trade_id=100,
        session_date_utc=date(2026, 12, 1),
        replayed_at=datetime(2026, 12, 2, 1, tzinfo=timezone.utc),
    )
    manifest = document["manifest"]
    replay = document["replay"]

    assert manifest["market_type"] == MARKET_TYPE
    assert manifest["symbol"] == "BTCUSDT"
    assert manifest["time_basis"] == "RECEIVED_AT_MS"
    assert manifest["event_count"] == 4
    assert manifest["stream_session_count"] == 3
    assert manifest["query_truncated"] is False
    assert manifest["archive_coverage_complete"] is False
    assert manifest["coverage_status"] == "BOUNDED_LOCAL_CAPTURE_NOT_PROVEN_COMPLETE"
    assert manifest["session_anchor"] == {
        "first_trade_id": 100,
        "session_date_utc": "2026-12-01",
    }

    assert replay["replay_only"] is True
    assert replay["signal_eligibility"] == "NOT_EVALUATED_REPLAY_ONLY"
    assert replay["cvd_value"] == pytest.approx(0.0)
    assert replay["observed_quote_delta"] == pytest.approx(9.0)
    assert replay["last_agg_trade_id"] == 103
    assert replay["backfill_recoveries"] == 1
    assert replay["trade_gap_detected"] is False
    assert replay["session_delta"] is None
    assert replay["session_delta_coverage_complete"] is False
    assert replay["data_provenance"]["ohlcv_volume_used_for_delta"] is False
    assert len(document["events"]) == 4


def test_replay_document_rejects_truncated_or_count_mismatched_archive():
    rows = _events()
    with pytest.raises(UsdmArchiveReplayCliError, match="truncated"):
        build_replay_document(
            "BTCUSDT", START_MS, END_MS, _loaded(rows, truncated=True)
        )
    with pytest.raises(UsdmArchiveReplayCliError, match="count metadata"):
        build_replay_document(
            "BTCUSDT", START_MS, END_MS, _loaded(rows, total_count=5)
        )
    with pytest.raises(UsdmArchiveReplayCliError, match="count metadata"):
        build_replay_document(
            "BTCUSDT", START_MS, END_MS, _loaded(rows, returned_count=3)
        )


def test_replay_document_rejects_unknown_time_basis_empty_and_out_of_window_events():
    rows = _events()
    with pytest.raises(UsdmArchiveReplayCliError, match="receive-time"):
        build_replay_document(
            "BTCUSDT", START_MS, END_MS, _loaded(rows, time_basis="EVENT_TIME_MS")
        )
    with pytest.raises(UsdmArchiveReplayCliError, match="No retained"):
        build_replay_document(
            "BTCUSDT", START_MS, END_MS, _loaded([])
        )
    outside = [dict(rows[0], received_at_ms=END_MS)]
    with pytest.raises(UsdmArchiveReplayCliError, match="outside"):
        build_replay_document(
            "BTCUSDT", START_MS, END_MS, _loaded(outside)
        )


def test_replay_document_requires_both_session_anchor_fields():
    with pytest.raises(UsdmArchiveReplayCliError, match="requires both"):
        build_replay_document(
            "BTCUSDT",
            START_MS,
            END_MS,
            _loaded(),
            session_start_trade_id=100,
        )
    with pytest.raises(UsdmArchiveReplayCliError, match="non-negative"):
        build_replay_document(
            "BTCUSDT",
            START_MS,
            END_MS,
            _loaded(),
            session_start_trade_id=-1,
            session_date_utc="2026-12-01",
        )
    with pytest.raises(UsdmArchiveReplayCliError, match="YYYY-MM-DD"):
        build_replay_document(
            "BTCUSDT",
            START_MS,
            END_MS,
            _loaded(),
            session_start_trade_id=100,
            session_date_utc="not-a-date",
        )
    with pytest.raises(UsdmArchiveReplayCliError, match="YYYY-MM-DD"):
        build_replay_document(
            "BTCUSDT",
            START_MS,
            END_MS,
            _loaded(),
            session_start_trade_id=100,
            session_date_utc="20261201",
        )


def test_replay_document_rejects_more_than_maximum_events():
    rows = _events() * (archive_cli.MAX_REPLAY_EVENTS // 4 + 1)
    with pytest.raises(UsdmArchiveReplayCliError, match="limited to"):
        build_replay_document(
            "BTCUSDT", START_MS, END_MS,
            _loaded(rows, total_count=len(rows), returned_count=len(rows)),
        )


def test_replay_document_rejects_mixed_market_and_symbol():
    rows = _events()
    rows[0] = dict(rows[0], market_type="BINANCE_SPOT")
    with pytest.raises(UsdmArchiveReplayCliError, match="mixed"):
        build_replay_document("BTCUSDT", START_MS, END_MS, _loaded(rows))
    rows = _events()
    rows[0] = dict(rows[0], symbol="ETHUSDT")
    with pytest.raises(UsdmArchiveReplayCliError, match="mixed"):
        build_replay_document("BTCUSDT", START_MS, END_MS, _loaded(rows))


def test_replay_writer_is_atomic_and_refuses_overwrite(tmp_path):
    document = build_replay_document(
        "BTCUSDT", START_MS, END_MS, _loaded()
    )
    target = write_replay_document_atomic(
        tmp_path / "exports" / "btc-usdm-replay.json", document
    )
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["manifest"]["archive_coverage_complete"] is False
    assert saved["replay"]["data_provenance"]["ohlcv_volume_used_for_delta"] is False
    assert saved["events"][0]["source"] == "WEBSOCKET"
    assert list(target.parent.glob("*.tmp")) == []
    with pytest.raises(UsdmArchiveReplayCliError, match="already exists"):
        write_replay_document_atomic(target, document)


def test_main_reads_local_archive_and_writes_replay_document(tmp_path, monkeypatch):
    class FakeDb:
        closed = False

        def close(self):
            self.closed = True

    fake_db = FakeDb()
    monkeypatch.setattr(archive_cli, "SessionLocal", lambda: fake_db)
    monkeypatch.setattr(
        archive_cli,
        "load_usdm_market_events_by_receive_time",
        lambda db, symbol, start, end, limit: _loaded(),
    )
    output = tmp_path / "replay.json"
    status = archive_cli.main([
        "--symbol", "BTCUSDT",
        "--start", "2026-12-02T00:00:01Z",
        "--end", "2026-12-02T00:00:08Z",
        "--output", str(output),
        "--session-start-trade-id", "100",
        "--session-date-utc", "2026-12-01",
    ])
    assert status == 0
    assert fake_db.closed is True
    assert json.loads(output.read_text(encoding="utf-8"))["replay"]["cvd_value"] == pytest.approx(0.0)
