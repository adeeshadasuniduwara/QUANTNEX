"""Causal join of closed Binance Spot candles and raw-event replay checkpoints.

This module is research-only. It never fetches market data, submits orders, or
turns a bounded archive into a claim of complete exchange/session coverage.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timezone
import math
import re
from typing import Any

MARKET_TYPE = "BINANCE_SPOT"
MAX_DATASET_ROWS = 5_000
DEFAULT_ALIGNMENT_TOLERANCE_MS = 2_000


class SignalResearchDatasetError(ValueError):
    """Raised when candle/checkpoint inputs cannot be joined causally."""


def _strict_int(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise SignalResearchDatasetError(f"{label} must be an integer.")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        raise SignalResearchDatasetError(f"{label} must be an integer.") from None
    if str(parsed) != str(value).strip():
        raise SignalResearchDatasetError(f"{label} must be an exact integer.")
    return parsed


def _iso_to_ms(value: Any, label: str) -> int:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError()
        return int(parsed.astimezone(timezone.utc).timestamp() * 1000)
    except (TypeError, ValueError, OverflowError):
        raise SignalResearchDatasetError(
            f"{label} must be a timezone-aware ISO timestamp."
        ) from None


def _iso_from_ms(value: int) -> str:
    return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat()


def _finite(value: Any, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SignalResearchDatasetError(f"{label} must be numeric.") from None
    if not math.isfinite(result):
        raise SignalResearchDatasetError(f"{label} must be finite.")
    return result


def _checkpoint_integrity_error(
    checkpoint: dict[str, Any],
    *,
    symbol: str,
    max_trade_age_seconds: float,
    max_depth_age_seconds: float,
) -> tuple[str | None, int | None, int | None, float | None, float | None]:
    """Return a precise veto reason and validated replay state identifiers."""
    if checkpoint.get("market_type") != MARKET_TYPE:
        return "CHECKPOINT_MARKET_TYPE_MISMATCH", None, None, None, None
    if str(checkpoint.get("symbol") or "").upper() != symbol:
        return "CHECKPOINT_SYMBOL_MISMATCH", None, None, None, None
    if checkpoint.get("feed_mode") != "RAW_EVENT_REPLAY":
        return "CHECKPOINT_IS_NOT_RAW_EVENT_REPLAY", None, None, None, None
    if checkpoint.get("capture_clock") != "RECEIVED_AT_MS":
        return "CHECKPOINT_IS_NOT_RECEIVE_TIME_ORDERED", None, None, None, None
    if checkpoint.get("capture_scope") != "RECEIVE_TIME_BUCKET":
        return "CHECKPOINT_SCOPE_IS_NOT_A_COMPLETED_RECEIVE_BUCKET", None, None, None, None
    if checkpoint.get("eligible_for_order_flow_replay") is not True:
        return str(checkpoint.get("coverage_status") or "ORDER_FLOW_REPLAY_INELIGIBLE"), None, None, None, None
    if checkpoint.get("coverage_status") != "OBSERVED_CONTIGUOUS_CAPTURE_NOT_FULL_SESSION":
        return "ORDER_FLOW_CAPTURE_COVERAGE_IS_NOT_CONTIGUOUS", None, None, None, None
    if checkpoint.get("coverage_is_complete") is not False:
        return "BOUNDED_ARCHIVE_MUST_NOT_CLAIM_COMPLETE_COVERAGE", None, None, None, None
    if checkpoint.get("capture_gap_detected") is not False:
        return "RAW_CAPTURE_GAP_DETECTED", None, None, None, None
    if checkpoint.get("depth_is_continuous") is not True:
        return "DEPTH_SEQUENCE_IS_NOT_VALIDATED", None, None, None, None
    if checkpoint.get("cvd_status") != "COMPLETE_SINCE_STATE_SEED":
        return "CVD_IS_NOT_CONTIGUOUS_SINCE_CAPTURE_SEED", None, None, None, None
    if checkpoint.get("cvd_scope") != "SINCE_CAPTURE_SEED":
        return "CVD_SCOPE_IS_NOT_EXPLICITLY_SEEDED", None, None, None, None

    provenance = checkpoint.get("data_provenance")
    if (
        not isinstance(provenance, dict)
        or provenance.get("candle_volume_used") is not False
        or "aggressor" not in str(provenance.get("bid_ask_semantics") or "").lower()
    ):
        return "AGGRESSOR_TRADE_PROVENANCE_IS_MISSING_OR_INVALID", None, None, None, None

    trade_state = checkpoint.get("trade_state")
    if not isinstance(trade_state, dict):
        return "AGGTRADE_STATE_IS_MISSING", None, None, None, None
    if trade_state.get("coverage_complete") is not True or trade_state.get("gap_detected") is not False:
        return "AGGTRADE_SEQUENCE_IS_NOT_CONTIGUOUS", None, None, None, None
    try:
        seed_id = _strict_int(trade_state.get("cvd_seed_trade_id"), "CVD seed trade ID")
        last_trade_id = _strict_int(trade_state.get("last_agg_trade_id"), "last aggregate trade ID")
        if seed_id < 0 or last_trade_id < seed_id:
            raise ValueError()
    except (SignalResearchDatasetError, ValueError):
        return "AGGTRADE_SEED_OR_LAST_ID_IS_INVALID", None, None, None, None

    depth_book = checkpoint.get("depth_book")
    if (
        not isinstance(depth_book, dict)
        or depth_book.get("valid") is not True
        or depth_book.get("sequence_validated") is not True
    ):
        return "DEPTH_BOOK_IS_NOT_SEQUENCE_VALIDATED", None, None, None, None
    try:
        depth_update_id = _strict_int(
            checkpoint.get("depth_snapshot_update_id"), "depth snapshot update ID"
        )
        book_update_id = _strict_int(depth_book.get("last_update_id"), "depth book update ID")
        decision_ms = _strict_int(checkpoint.get("decision_at_ms"), "checkpoint decision time")
        last_trade_ms = _strict_int(checkpoint.get("last_trade_at_ms"), "last trade event time")
        last_depth_ms = _strict_int(
            checkpoint.get("last_depth_event_at_ms"), "last depth event time"
        )
        if (
            depth_update_id < 0 or book_update_id != depth_update_id
            or last_trade_ms <= 0 or last_depth_ms <= 0
            or last_trade_ms > decision_ms or last_depth_ms > decision_ms
        ):
            raise ValueError()
    except (SignalResearchDatasetError, ValueError):
        return "REPLAY_EVENT_TIMESTAMPS_OR_DEPTH_SEQUENCE_ID_ARE_INVALID", None, None, None, None

    if trade_state.get("last_trade_time_ms") != last_trade_ms:
        return "TRADE_STATE_AND_CHECKPOINT_LAST_TRADE_DISAGREE", None, None, None, None

    trade_age = (decision_ms - last_trade_ms) / 1000.0
    depth_age = (decision_ms - last_depth_ms) / 1000.0
    if not math.isfinite(trade_age) or trade_age < 0 or trade_age > max_trade_age_seconds:
        return "TRADE_DATA_IS_STALE_AT_THE_CANDLE_BOUNDARY", None, None, None, None
    if not math.isfinite(depth_age) or depth_age < 0 or depth_age > max_depth_age_seconds:
        return "DEPTH_DATA_IS_STALE_AT_THE_CANDLE_BOUNDARY", None, None, None, None

    try:
        supplied_trade_age = _finite(checkpoint.get("trade_age_seconds"), "trade age")
        supplied_depth_age = _finite(checkpoint.get("depth_age_seconds"), "depth age")
        if abs(supplied_trade_age - trade_age) > 0.01 or abs(supplied_depth_age - depth_age) > 0.01:
            raise ValueError()
        trade_count = _strict_int(checkpoint.get("live_trade_count"), "live trade count")
        delta_ratio = _finite(checkpoint.get("delta_ratio"), "aggressor delta ratio")
        _finite(checkpoint.get("cvd_value"), "CVD value")
        buy_volume = _finite(checkpoint.get("buy_volume"), "aggressive buy volume")
        sell_volume = _finite(checkpoint.get("sell_volume"), "aggressive sell volume")
        _finite(checkpoint.get("delta"), "aggressor delta")
        book = checkpoint.get("order_book")
        if not isinstance(book, dict):
            raise ValueError()
        best_bid = _finite(book.get("best_bid"), "best bid")
        best_ask = _finite(book.get("best_ask"), "best ask")
        imbalance = _finite(book.get("depth_imbalance"), "depth imbalance")
        spread_bps = _finite(book.get("spread_bps"), "spread")
        bid_depth_quote = _finite(book.get("bid_depth_quote"), "bid quote depth")
        ask_depth_quote = _finite(book.get("ask_depth_quote"), "ask quote depth")
        delta_value = _finite(checkpoint.get("delta"), "aggressor delta")
        total_volume = buy_volume + sell_volume
        expected_delta_ratio = delta_value / total_volume if total_volume > 0 else 0.0
        if (
            trade_count < 1 or buy_volume < 0 or sell_volume < 0
            or abs(delta_value - (buy_volume - sell_volume)) > 1e-8
            or abs(delta_ratio - expected_delta_ratio) > 1e-6
            or spread_bps < 0 or bid_depth_quote <= 0 or ask_depth_quote <= 0
            or not -1 <= delta_ratio <= 1 or not -1 <= imbalance <= 1
            or best_bid <= 0 or best_ask <= best_bid
            or book.get("source") != "BINANCE_SPOT_SEQUENCE_VALIDATED_DEPTH_REPLAY"
        ):
            raise ValueError()
    except (SignalResearchDatasetError, ValueError, TypeError):
        return "AGGRESSOR_DELTA_OR_SEQUENCE_VALIDATED_L2_METRICS_ARE_INVALID", None, None, None, None

    sessions = checkpoint.get("stream_sessions")
    if not isinstance(sessions, list) or not sessions:
        return "STREAM_SESSION_PROVENANCE_IS_MISSING", None, None, None, None
    try:
        if _strict_int(checkpoint.get("stream_session_count"), "stream session count") != len(sessions):
            raise ValueError()
    except (SignalResearchDatasetError, ValueError):
        return "STREAM_SESSION_COUNT_IS_INCONSISTENT", None, None, None, None

    try:
        decision_stamp = _iso_to_ms(checkpoint.get("decision_at"), "checkpoint decision_at")
        if abs(decision_stamp - decision_ms) > 2:
            raise ValueError()
    except SignalResearchDatasetError:
        return "CHECKPOINT_DECISION_TIMESTAMP_IS_INVALID", None, None, None, None
    except ValueError:
        return "CHECKPOINT_DECISION_TIMESTAMP_FIELDS_DISAGREE", None, None, None, None

    return None, seed_id, last_trade_id, trade_age, depth_age


def _signal_snapshot_from_checkpoint(
    checkpoint: dict[str, Any],
    *,
    trade_age_seconds: float,
    depth_age_seconds: float,
) -> dict[str, Any]:
    """Adapt an eligible raw replay checkpoint to the existing signal gate contract."""
    depth_event_ms = int(checkpoint["last_depth_event_at_ms"])
    return {
        "symbol": str(checkpoint["symbol"]).upper(),
        "market_type": MARKET_TYPE,
        "trade_count": int(checkpoint["live_trade_count"]),
        "trade_data_age_seconds": trade_age_seconds,
        "buy_volume": float(checkpoint["buy_volume"]),
        "sell_volume": float(checkpoint["sell_volume"]),
        "delta": float(checkpoint["delta"]),
        "delta_ratio": float(checkpoint["delta_ratio"]),
        "window_cumulative_delta": None,
        "window_delta_scope": checkpoint.get("delta_scope"),
        "cvd_value": float(checkpoint["cvd_value"]),
        "cvd_scope": checkpoint.get("cvd_scope"),
        "cvd_status": checkpoint.get("cvd_status"),
        "session_timezone": "UTC",
        "session_delta": checkpoint.get("session_delta"),
        "session_delta_scope": checkpoint.get("session_delta_scope"),
        "session_delta_coverage_complete": checkpoint.get("session_delta_coverage_complete") is True,
        "order_book": dict(checkpoint["order_book"]),
        "footprint": [],
        "volume_profile": None,
        "data_provenance": dict(checkpoint["data_provenance"]),
        "data_sources": {
            "trades": "BINANCE_SPOT_AGGTRADE_RAW_ARCHIVE",
            "depth": "BINANCE_SPOT_SEQUENCE_VALIDATED_DEPTH_RAW_ARCHIVE",
        },
        "feed_mode": "RAW_EVENT_REPLAY",
        "depth_is_continuous": True,
        "depth_snapshot_update_id": int(checkpoint["depth_snapshot_update_id"]),
        "depth_observed_at": _iso_from_ms(depth_event_ms),
        "depth_age_seconds": depth_age_seconds,
        "session_start_probe_at": None,
        "quality": "OBSERVED_AGGRESSOR_DELTA_AND_SEQUENCE_VALIDATED_L2_REPLAY",
        "decision_at_ms": int(checkpoint["decision_at_ms"]),
        "decision_at": checkpoint["decision_at"],
        "capture_bucket_ms": int(checkpoint["capture_bucket_ms"]),
        "capture_clock": "RECEIVED_AT_MS",
        "capture_scope": "RECEIVE_TIME_BUCKET",
        "coverage_status": checkpoint["coverage_status"],
        "coverage_is_complete": False,
        "archive_coverage_complete": False,
        "session_delta_is_full_session": False,
        "replay_state": {
            "cvd_seed_trade_id": int(checkpoint["trade_state"]["cvd_seed_trade_id"]),
            "last_agg_trade_id": int(checkpoint["trade_state"]["last_agg_trade_id"]),
            "stream_sessions": list(checkpoint["stream_sessions"]),
        },
    }


def build_spot_signal_research_dataset(
    candles: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    symbol: str,
    timeframe_seconds: int,
    *,
    as_of_ms: int,
    alignment_tolerance_ms: int = DEFAULT_ALIGNMENT_TOLERANCE_MS,
    max_trade_age_seconds: float = 15.0,
    max_depth_age_seconds: float = 5.0,
) -> dict[str, Any]:
    """Join closed Spot candles to receive-time checkpoints at or before close.

    A checkpoint after a candle close is never eligible. Every supplied closed
    candle must have a fresh, same-symbol checkpoint within the alignment
    tolerance for the returned dataset to be READY. The latest snapshot is
    exposed only when the complete supplied window joins successfully and its
    last candle boundary is also close to the requested decision time.
    """
    normalized_symbol = str(symbol or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{5,25}", normalized_symbol):
        raise SignalResearchDatasetError("A valid Binance Spot symbol is required.")
    if isinstance(timeframe_seconds, bool) or not isinstance(timeframe_seconds, int) or not 60 <= timeframe_seconds <= 86_400:
        raise SignalResearchDatasetError("Timeframe must be an integer from 60 seconds to 1 day.")
    if isinstance(as_of_ms, bool) or not isinstance(as_of_ms, int) or as_of_ms <= 0:
        raise SignalResearchDatasetError("as_of_ms must be a positive integer.")
    if (
        isinstance(alignment_tolerance_ms, bool)
        or not isinstance(alignment_tolerance_ms, int)
        or not 0 <= alignment_tolerance_ms <= 5_000
    ):
        raise SignalResearchDatasetError("Alignment tolerance must be an integer from 0 to 5,000 ms.")
    if isinstance(max_trade_age_seconds, bool) or isinstance(max_depth_age_seconds, bool):
        raise SignalResearchDatasetError("Freshness limits must be numeric, not boolean.")
    try:
        max_trade_age_seconds = float(max_trade_age_seconds)
        max_depth_age_seconds = float(max_depth_age_seconds)
    except (TypeError, ValueError, OverflowError):
        raise SignalResearchDatasetError("Freshness limits must be numeric.") from None
    if (
        not math.isfinite(max_trade_age_seconds) or max_trade_age_seconds <= 0
        or not math.isfinite(max_depth_age_seconds) or max_depth_age_seconds <= 0
    ):
        raise SignalResearchDatasetError("Freshness limits must be finite and positive.")
    if not isinstance(candles, list) or not candles or len(candles) > MAX_DATASET_ROWS:
        raise SignalResearchDatasetError(f"Provide between 1 and {MAX_DATASET_ROWS} candle rows.")
    if not isinstance(checkpoints, list) or len(checkpoints) > MAX_DATASET_ROWS:
        raise SignalResearchDatasetError(f"Provide no more than {MAX_DATASET_ROWS} replay checkpoints.")

    interval_ms = timeframe_seconds * 1000
    closed_candles: list[dict[str, Any]] = []
    previous_open_ms: int | None = None
    unclosed_count = 0
    for index, candle in enumerate(candles):
        if not isinstance(candle, dict):
            raise SignalResearchDatasetError(f"Candle {index} must be an object.")
        raw_time = candle.get("time") or candle.get("open_time")
        open_ms = _iso_to_ms(raw_time, f"candle {index} open time")
        if previous_open_ms is not None:
            if open_ms <= previous_open_ms:
                raise SignalResearchDatasetError("Candle timestamps must be unique and chronological.")
            if open_ms - previous_open_ms != interval_ms:
                raise SignalResearchDatasetError("Candle history contains a missing or irregular timeframe interval.")
        previous_open_ms = open_ms
        open_price = _finite(candle.get("open"), f"candle {index} open")
        high = _finite(candle.get("high"), f"candle {index} high")
        low = _finite(candle.get("low"), f"candle {index} low")
        close = _finite(candle.get("close"), f"candle {index} close")
        if (
            min(open_price, high, low, close) <= 0
            or high < max(open_price, close, low)
            or low > min(open_price, close, high)
        ):
            raise SignalResearchDatasetError(f"Candle {index} has invalid OHLC geometry.")
        close_ms = open_ms + interval_ms
        if close_ms > as_of_ms:
            unclosed_count += 1
            continue
        closed_candles.append({"row": dict(candle), "open_ms": open_ms, "close_ms": close_ms})
    if not closed_candles:
        raise SignalResearchDatasetError("No fully closed candle exists at or before the decision boundary.")

    eligible_checkpoints: list[dict[str, Any]] = []
    checkpoint_times: list[int] = []
    previous_checkpoint_ms: int | None = None
    future_checkpoint_count = 0
    for index, checkpoint in enumerate(checkpoints):
        if not isinstance(checkpoint, dict):
            raise SignalResearchDatasetError(f"Replay checkpoint {index} must be an object.")
        if checkpoint.get("market_type") != MARKET_TYPE:
            raise SignalResearchDatasetError("Every checkpoint must identify Binance Spot market data.")
        if str(checkpoint.get("symbol") or "").upper() != normalized_symbol:
            raise SignalResearchDatasetError("Every checkpoint must match the requested Binance Spot symbol.")
        checkpoint_ms = _strict_int(checkpoint.get("decision_at_ms"), "checkpoint decision time")
        if checkpoint_ms <= 0:
            raise SignalResearchDatasetError("Checkpoint decision time must be positive.")
        stamp_ms = _iso_to_ms(checkpoint.get("decision_at"), "checkpoint decision_at")
        if abs(stamp_ms - checkpoint_ms) > 2:
            raise SignalResearchDatasetError("Checkpoint decision timestamp fields disagree.")
        if previous_checkpoint_ms is not None and checkpoint_ms <= previous_checkpoint_ms:
            raise SignalResearchDatasetError("Replay checkpoints must be unique and chronological.")
        previous_checkpoint_ms = checkpoint_ms
        if checkpoint_ms > as_of_ms:
            future_checkpoint_count += 1
            continue
        eligible_checkpoints.append(checkpoint)
        checkpoint_times.append(checkpoint_ms)

    observations: list[dict[str, Any]] = []
    previous_seed_id: int | None = None
    previous_last_trade_id: int | None = None
    aligned_count = 0
    missing_count = 0
    rejected_count = 0
    for candle in closed_candles:
        close_ms = candle["close_ms"]
        position = bisect_right(checkpoint_times, close_ms) - 1
        checkpoint = None
        checkpoint_ms = None
        age_ms = None
        reason = None
        trade_age = None
        depth_age = None
        seed_id = None
        last_trade_id = None
        if position < 0:
            status = "MISSING_ORDER_FLOW_CHECKPOINT"
            reason = "No receive-time checkpoint exists at or before this candle close."
        else:
            checkpoint = eligible_checkpoints[position]
            checkpoint_ms = checkpoint_times[position]
            age_ms = close_ms - checkpoint_ms
            if age_ms > alignment_tolerance_ms:
                status = "NO_CHECKPOINT_AT_CANDLE_BOUNDARY"
                reason = (
                    f"Latest checkpoint precedes candle close by {age_ms} ms; "
                    f"maximum alignment tolerance is {alignment_tolerance_ms} ms."
                )
            else:
                reason, seed_id, last_trade_id, trade_age, depth_age = _checkpoint_integrity_error(
                    checkpoint,
                    symbol=normalized_symbol,
                    max_trade_age_seconds=max_trade_age_seconds,
                    max_depth_age_seconds=max_depth_age_seconds,
                )
                if reason is None and previous_seed_id is not None and seed_id != previous_seed_id:
                    reason = "CVD_CAPTURE_SEED_CHANGED_WITHIN_THE_JOINED_WINDOW"
                if reason is None and previous_last_trade_id is not None and last_trade_id < previous_last_trade_id:
                    reason = "AGGTRADE_SEQUENCE_REGRESSED_WITHIN_THE_JOINED_WINDOW"
                if reason is not None:
                    status = "INELIGIBLE_ORDER_FLOW_CHECKPOINT"
                else:
                    status = "ALIGNED"
                    previous_seed_id = seed_id
                    previous_last_trade_id = last_trade_id
                    aligned_count += 1
        if status != "ALIGNED":
            if status in {"MISSING_ORDER_FLOW_CHECKPOINT", "NO_CHECKPOINT_AT_CANDLE_BOUNDARY"}:
                missing_count += 1
            else:
                rejected_count += 1
            snapshot = None
        else:
            snapshot = _signal_snapshot_from_checkpoint(
                checkpoint,
                trade_age_seconds=trade_age,
                depth_age_seconds=depth_age,
            )
        observations.append({
            "candle_open_ms": candle["open_ms"],
            "candle_close_ms": close_ms,
            "candle_time": candle["row"].get("time") or candle["row"].get("open_time"),
            "checkpoint_decision_at_ms": checkpoint_ms,
            "alignment_age_ms": age_ms,
            "status": status,
            "reason": reason,
            "order_flow_snapshot": snapshot,
        })

    latest = observations[-1]
    as_of_age_ms = as_of_ms - latest["candle_close_ms"]
    latest_boundary_fresh = 0 <= as_of_age_ms <= alignment_tolerance_ms
    all_aligned = aligned_count == len(observations)
    ready = all_aligned and latest_boundary_fresh
    if not latest_boundary_fresh:
        latest_reason = (
            f"as_of_ms is {as_of_age_ms} ms after the latest closed candle; "
            f"maximum decision-boundary age is {alignment_tolerance_ms} ms."
        )
    else:
        latest_reason = latest.get("reason")

    return {
        "schema_version": 1,
        "status": "READY" if ready else "INCOMPLETE",
        "symbol": normalized_symbol,
        "market_type": MARKET_TYPE,
        "timeframe_seconds": timeframe_seconds,
        "as_of_ms": as_of_ms,
        "as_of": _iso_from_ms(as_of_ms),
        "alignment_rule": (
            "Use only the latest receive-time checkpoint at or before each closed-candle boundary; "
            "never use a later checkpoint; require the configured millisecond tolerance."
        ),
        "capture_clock": "RECEIVED_AT_MS",
        "candle_volume_used": False,
        "archive_coverage_complete": False,
        "archive_coverage_status": "BOUNDED_CAPTURE_NOT_PROVEN_COMPLETE",
        "closed_candle_count": len(closed_candles),
        "aligned_candle_count": aligned_count,
        "missing_checkpoint_count": missing_count,
        "rejected_checkpoint_count": rejected_count,
        "unclosed_candle_count": unclosed_count,
        "future_checkpoint_count": future_checkpoint_count,
        "latest_boundary_age_ms": as_of_age_ms,
        "latest_reason": latest_reason,
        "observations": observations,
        "latest_order_flow_snapshot": latest["order_flow_snapshot"] if ready else None,
        "research_scope": (
            "Synchronized candle/aggTrade/L2 evidence for the supplied decision window only; "
            "not proof of complete exchange capture, full UTC session coverage, predictive edge or profitability."
        ),
    }
