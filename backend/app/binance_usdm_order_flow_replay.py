"""Causal replay for archived Binance USDⓈ-M Futures order-flow events.

Replay is research-only. Trade-side delta is inferred from Binance aggTrade's
buyer-is-maker flag; L2 is quoted depth, not executed bid/ask volume. Depth is
usable only after a REST snapshot is bridged and the Futures pu chain remains
continuous. CVD is complete only since a contiguous seed; UTC session delta is
complete only when an explicit session-start trade ID is supplied.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .binance_order_flow_state import AggTradeCvdState
from .binance_usdm_order_flow import (
    MARKET_TYPE,
    FuturesOrderFlowError,
    normalize_usdm_agg_trade,
    normalize_usdm_depth_snapshot,
    normalize_usdm_depth_update,
)


class UsdmOrderFlowReplayError(ValueError):
    """Raised when an archived USDⓈ-M replay event is malformed or mis-scoped."""


def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise UsdmOrderFlowReplayError(f"{label} must be an integer.")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        raise UsdmOrderFlowReplayError(f"{label} must be an integer.") from None
    if str(value).strip() != str(parsed) or parsed < minimum:
        raise UsdmOrderFlowReplayError(f"{label} is outside valid integer bounds.")
    return parsed


def _decimal(value: Any, label: str, *, minimum: Decimal = Decimal("0")) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise UsdmOrderFlowReplayError(f"{label} must be a decimal.") from None
    if not parsed.is_finite() or parsed < minimum:
        raise UsdmOrderFlowReplayError(f"{label} is outside valid decimal bounds.")
    return parsed


def _validate_event(event: Any, symbol: str) -> dict[str, Any]:
    if not isinstance(event, dict) or event.get("market_type") != MARKET_TYPE:
        raise UsdmOrderFlowReplayError("Only normalized USDⓈ-M Futures archive events are accepted.")
    if str(event.get("symbol") or "").strip().upper() != symbol:
        raise UsdmOrderFlowReplayError("Futures replay cannot mix symbols.")
    kind = event.get("event_type")
    if kind not in {"aggTrade", "sessionAnchor", "depthSnapshot", "depthUpdate", "markPriceUpdate", "forceOrder"}:
        raise UsdmOrderFlowReplayError("Unsupported USDⓈ-M replay event type.")
    session = str(event.get("stream_session_id") or "")
    if not re.fullmatch(r"[a-f0-9]{32}", session):
        raise UsdmOrderFlowReplayError("Futures replay stream-session identity is invalid.")
    source = str(event.get("source") or "")
    if source not in {"WEBSOCKET", "REST_SNAPSHOT", "REST_GAP_BACKFILL", "REST_SESSION_ANCHOR"}:
        raise UsdmOrderFlowReplayError("Futures replay event provenance is invalid.")
    event_ms = _integer(event.get("event_time_ms"), "event time", minimum=1)
    received_ms = _integer(event.get("received_at_ms"), "receive time", minimum=1)
    if event_ms > received_ms + 2_000:
        raise UsdmOrderFlowReplayError("Futures replay event time is ahead of receive time.")
    payload = event.get("payload")
    if not isinstance(payload, dict):
        raise UsdmOrderFlowReplayError("Futures replay payload must be an object.")

    if kind == "aggTrade":
        if source not in {"WEBSOCKET", "REST_GAP_BACKFILL"}:
            raise UsdmOrderFlowReplayError("Aggregate trades require WebSocket or REST gap-backfill provenance.")
        try:
            normalized = normalize_usdm_agg_trade(
                symbol, payload, received_at_ms=received_ms
            )
        except FuturesOrderFlowError as exc:
            raise UsdmOrderFlowReplayError(str(exc)) from exc
        if normalized["event_time_ms"] != event_ms or str(event.get("event_key")) != normalized["event_key"]:
            raise UsdmOrderFlowReplayError("Aggregate-trade archive identity does not match its payload.")
    elif kind == "sessionAnchor":
        if source != "REST_SESSION_ANCHOR":
            raise UsdmOrderFlowReplayError("UTC session anchors require REST session-anchor provenance.")
        try:
            anchor_symbol = str(payload["symbol"]).upper()
            anchor_market = str(payload["market_type"])
            anchor_date = date.fromisoformat(str(payload["session_date_utc"]))
            raw_start = payload["session_start_ms"]
            raw_id = payload["session_start_trade_id"]
            raw_first_time = payload["first_trade_time_ms"]
            if any(isinstance(value, bool) or not isinstance(value, int)
                   for value in (raw_start, raw_id, raw_first_time)):
                raise ValueError
            expected_start = int(datetime.combine(
                anchor_date, datetime.min.time(), tzinfo=timezone.utc
            ).timestamp() * 1000)
            event_date = datetime.fromtimestamp(event_ms / 1000, timezone.utc).date()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise UsdmOrderFlowReplayError("UTC session anchor metadata is malformed.") from None
        if (
            anchor_symbol != symbol
            or anchor_market != MARKET_TYPE
            or payload.get("session_timezone") != "UTC"
            or payload.get("coverage") != "ANCHOR_ONLY_NOT_FULL_SESSION"
            or raw_start != expected_start
            or raw_id < 0
            or raw_first_time != event_ms
            or event_date != anchor_date
            or event_ms > received_ms + 2_000
            or event.get("sequence_first") != raw_id
            or event.get("sequence_last") != raw_id
            or str(event.get("event_key")) != f"{session}:{anchor_date.isoformat()}"
        ):
            raise UsdmOrderFlowReplayError("UTC session anchor identity, date, sequence or provenance is invalid.")
    elif kind == "depthSnapshot":
        if source != "REST_SNAPSHOT" or event_ms != received_ms:
            raise UsdmOrderFlowReplayError("Depth snapshots require REST receive-time provenance.")
        try:
            normalized = normalize_usdm_depth_snapshot(
                symbol, payload, received_at_ms=received_ms
            )
        except FuturesOrderFlowError as exc:
            raise UsdmOrderFlowReplayError(str(exc)) from exc
        snapshot_id = normalized["payload"]["lastUpdateId"]
        if (str(event.get("event_key")) != f"{session}:{snapshot_id}"
                or event.get("sequence_first") != snapshot_id
                or event.get("sequence_last") != snapshot_id):
            raise UsdmOrderFlowReplayError("Depth snapshot key or sequence anchor is invalid.")
    elif kind == "depthUpdate":
        if source != "WEBSOCKET":
            raise UsdmOrderFlowReplayError("Depth diffs require WebSocket provenance.")
        try:
            normalized = normalize_usdm_depth_update(
                symbol, payload, received_at_ms=received_ms
            )
        except FuturesOrderFlowError as exc:
            raise UsdmOrderFlowReplayError(str(exc)) from exc
        last_id = normalized["sequence_last"]
        if (normalized["event_time_ms"] != event_ms
                or str(event.get("event_key")) != f"{session}:{last_id}"
                or event.get("sequence_first") != normalized["sequence_first"]
                or event.get("sequence_last") != last_id):
            raise UsdmOrderFlowReplayError("Depth diff key or recorded sequence fields are invalid.")
    else:
        if source != "WEBSOCKET":
            raise UsdmOrderFlowReplayError("Derivatives context events require WebSocket provenance.")

    return {
        **event,
        "symbol": symbol,
        "stream_session_id": session,
        "event_type": kind,
        "source": source,
        "event_time_ms": event_ms,
        "received_at_ms": received_ms,
        "payload": payload,
    }


class _UsdmReplayDepthBook:
    def __init__(self) -> None:
        self.invalidate("NO_SNAPSHOT")

    def invalidate(self, status: str) -> None:
        self.bids: dict[Decimal, Decimal] = {}
        self.asks: dict[Decimal, Decimal] = {}
        self.snapshot_update_id: int | None = None
        self.last_update_id: int | None = None
        self.sequence_valid = False
        self.status = status
        self.last_update_received_at_ms: int | None = None

    def load_snapshot(self, payload: dict[str, Any], received_ms: int) -> None:
        snapshot_id = _integer(payload.get("lastUpdateId"), "snapshot update ID")
        sides: list[dict[Decimal, Decimal]] = []
        for name in ("bids", "asks"):
            rows = payload.get(name)
            if not isinstance(rows, list) or not rows:
                self.invalidate("INVALID_SNAPSHOT")
                raise UsdmOrderFlowReplayError("Depth snapshot side is empty or malformed.")
            side: dict[Decimal, Decimal] = {}
            for row in rows:
                if not isinstance(row, (list, tuple)) or len(row) < 2:
                    self.invalidate("INVALID_SNAPSHOT")
                    raise UsdmOrderFlowReplayError("Depth snapshot level is malformed.")
                price = _decimal(row[0], "depth price", minimum=Decimal("0.000000000000000001"))
                quantity = _decimal(row[1], "depth quantity")
                if quantity <= 0 or price in side:
                    self.invalidate("INVALID_SNAPSHOT")
                    raise UsdmOrderFlowReplayError("Depth snapshot level is zero or duplicated.")
                side[price] = quantity
            sides.append(side)
        if max(sides[0]) >= min(sides[1]):
            self.invalidate("CROSSED_SNAPSHOT")
            raise UsdmOrderFlowReplayError("Depth snapshot is crossed or locked.")
        self.bids, self.asks = sides
        self.snapshot_update_id = snapshot_id
        self.last_update_id = None
        self.sequence_valid = False
        self.status = "WAITING_FOR_SNAPSHOT_BRIDGE"
        self.last_update_received_at_ms = received_ms

    def _apply_levels(self, rows: Any, side: dict[Decimal, Decimal]) -> None:
        if not isinstance(rows, list):
            raise UsdmOrderFlowReplayError("Depth diff side must be an array.")
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 2:
                raise UsdmOrderFlowReplayError("Depth diff level is malformed.")
            price = _decimal(row[0], "depth price", minimum=Decimal("0.000000000000000001"))
            quantity = _decimal(row[1], "depth quantity")
            if quantity == 0:
                side.pop(price, None)
            else:
                side[price] = quantity

    def apply_update(self, payload: dict[str, Any], received_ms: int) -> str:
        if self.snapshot_update_id is None:
            self.invalidate("MISSING_SNAPSHOT")
            return "MISSING_SNAPSHOT"
        first = _integer(payload.get("U"), "first depth update ID", minimum=1)
        last = _integer(payload.get("u"), "last depth update ID", minimum=1)
        previous = _integer(payload.get("pu"), "previous depth update ID")
        if last < first:
            self.invalidate("INVALID_SEQUENCE")
            return "INVALID_SEQUENCE"
        if self.last_update_id is None:
            if last <= self.snapshot_update_id:
                return "IGNORED_PRE_SNAPSHOT_UPDATE"
            if not first <= self.snapshot_update_id <= last:
                self.invalidate("SNAPSHOT_BRIDGE_GAP")
                return "SNAPSHOT_BRIDGE_GAP"
        elif previous != self.last_update_id or last <= self.last_update_id:
            self.invalidate("SEQUENCE_GAP")
            return "SEQUENCE_GAP"
        try:
            self._apply_levels(payload.get("b"), self.bids)
            self._apply_levels(payload.get("a"), self.asks)
        except UsdmOrderFlowReplayError:
            self.invalidate("INVALID_DEPTH_LEVEL")
            raise
        if self.bids and self.asks and max(self.bids) >= min(self.asks):
            self.invalidate("CROSSED_BOOK")
            return "CROSSED_BOOK"
        self.last_update_id = last
        self.sequence_valid = bool(self.bids and self.asks)
        self.status = "SEQUENCE_VALID" if self.sequence_valid else "EMPTY_BOOK"
        self.last_update_received_at_ms = received_ms
        return "APPLIED" if self.sequence_valid else "EMPTY_BOOK"

    def metrics(self, as_of_received_ms: int | None) -> dict[str, Any]:
        if not self.sequence_valid or not self.bids or not self.asks:
            return {
                "status": self.status,
                "sequence_valid": False,
                "snapshot_update_id": self.snapshot_update_id,
                "last_update_id": self.last_update_id,
                "spread_bps": None,
                "bid_quote_depth": None,
                "ask_quote_depth": None,
                "depth_imbalance": None,
                "age_ms": None,
            }
        bids = sorted(self.bids.items(), reverse=True)[:20]
        asks = sorted(self.asks.items())[:20]
        best_bid, best_bid_qty = bids[0]
        best_ask, best_ask_qty = asks[0]
        mid = (best_bid + best_ask) / Decimal("2")
        bid_quote = sum(price * qty for price, qty in bids)
        ask_quote = sum(price * qty for price, qty in asks)
        total = bid_quote + ask_quote
        age = (
            max(0, as_of_received_ms - self.last_update_received_at_ms)
            if as_of_received_ms is not None and self.last_update_received_at_ms is not None
            else None
        )
        return {
            "status": self.status,
            "sequence_valid": True,
            "snapshot_update_id": self.snapshot_update_id,
            "last_update_id": self.last_update_id,
            "spread_bps": float((best_ask - best_bid) / mid * Decimal("10000")),
            "bid_quote_depth": float(bid_quote),
            "ask_quote_depth": float(ask_quote),
            "depth_imbalance": float((bid_quote - ask_quote) / total) if total > 0 else None,
            "age_ms": age,
        }


def replay_usdm_order_flow_events(
    symbol: str,
    events: list[dict[str, Any]],
    *,
    session_start_trade_id: int | None = None,
    session_date_utc: date | str | None = None,
) -> dict[str, Any]:
    """Replay one symbol's archived events in receive-time order.

    Supply both session_start_trade_id and session_date_utc to prove UTC
    session-delta completeness. Without that anchor, CVD can be complete only
    since the first retained trade in this replay. REST_GAP_BACKFILL rows may
    restore a trade-ID gap; unbackfilled gaps remain a hard completeness veto.
    """
    normalized_symbol = str(symbol or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{5,25}", normalized_symbol):
        raise UsdmOrderFlowReplayError("A valid USDⓈ-M Futures symbol is required.")
    if not isinstance(events, list) or len(events) > 5000:
        raise UsdmOrderFlowReplayError("Futures replay requires a list of at most 5,000 events.")
    if (session_start_trade_id is None) != (session_date_utc is None):
        raise UsdmOrderFlowReplayError("UTC session replay requires both a first trade ID and session date.")
    anchor_date = None
    if session_date_utc is not None:
        if isinstance(session_date_utc, datetime):
            raise UsdmOrderFlowReplayError("UTC session date must be a date, not datetime.")
        try:
            anchor_date = (
                session_date_utc if isinstance(session_date_utc, date)
                else date.fromisoformat(str(session_date_utc))
            )
        except (TypeError, ValueError):
            raise UsdmOrderFlowReplayError("UTC session date must use YYYY-MM-DD.")
        anchor_id = _integer(session_start_trade_id, "UTC session first trade ID")
    else:
        anchor_id = None

    ordered = []
    for index, raw in enumerate(events):
        event = _validate_event(raw, normalized_symbol)
        ordered.append((event["received_at_ms"], index, event))
    ordered.sort(key=lambda item: (item[0], item[1]))

    session_anchors: dict[date, int] = {}
    conflicting_session_anchor = False
    conflicting_anchor_dates: set[date] = set()
    for _received_ms, _index, event in ordered:
        if event["event_type"] != "sessionAnchor":
            continue
        anchor_payload = event["payload"]
        anchor_day = date.fromisoformat(str(anchor_payload["session_date_utc"]))
        anchor_trade_id = int(anchor_payload["session_start_trade_id"])
        previous_anchor = session_anchors.get(anchor_day)
        if previous_anchor is not None and previous_anchor != anchor_trade_id:
            conflicting_session_anchor = True
            conflicting_anchor_dates.add(anchor_day)
        else:
            session_anchors[anchor_day] = anchor_trade_id
    for conflicting_day in conflicting_anchor_dates:
        session_anchors.pop(conflicting_day, None)
    if anchor_id is not None and anchor_date is not None:
        recorded_anchor = session_anchors.get(anchor_date)
        if recorded_anchor is not None and recorded_anchor != anchor_id:
            raise UsdmOrderFlowReplayError("Explicit UTC session anchor conflicts with archived anchor metadata.")
        session_anchors[anchor_date] = anchor_id

    trade_state = AggTradeCvdState(normalized_symbol)
    trade_state_seeded = False
    active_anchor_date: date | None = None
    if anchor_id is not None and anchor_date is not None:
        trade_state.begin_utc_session(anchor_id, anchor_date)
        trade_state_seeded = True
        active_anchor_date = anchor_date
    trade_payloads: dict[int, tuple[Any, ...]] = {}
    pending_live: list[dict[str, Any]] = []
    buy_volume = Decimal("0")
    sell_volume = Decimal("0")
    buy_quote = Decimal("0")
    sell_quote = Decimal("0")
    duplicate_trade_count = 0
    conflicting_trade_duplicate = False
    out_of_order_trade_id = False
    backfill_recoveries = 0
    trade_event_count = 0
    depth_seen: dict[tuple[str, str], str] = {}
    duplicate_depth_count = 0
    conflicting_depth_duplicate = False
    book = _UsdmReplayDepthBook()
    current_session: str | None = None
    seen_sessions: set[str] = set()
    interleaved_sessions = False
    ignored_derivatives_events = 0
    depth_snapshot_count = 0
    depth_gap_count = 0
    as_of_received_ms: int | None = None

    def apply_pending_live() -> None:
        nonlocal pending_live, out_of_order_trade_id
        remaining = []
        for pending in sorted(pending_live, key=lambda row: int(row["a"])):
            status = trade_state.ingest(pending)
            if status in {"GAP_PENDING", "GAP_DETECTED"}:
                remaining.append(pending)
            elif status == "OUT_OF_ORDER":
                out_of_order_trade_id = True
        pending_live = remaining

    def apply_backfill_and_pending(payload: dict[str, Any]) -> None:
        nonlocal backfill_recoveries, pending_live
        status = trade_state.apply_backfill([payload])
        if status == "RECOVERED":
            backfill_recoveries += 1
            apply_pending_live()
            return
        if status != "BACKFILL_INCOMPLETE":
            return
        # A live trade observed after the missing ID is already a valid
        # contiguous successor once the missing REST row has been inserted.
        # Reuse it rather than requiring the REST endpoint to return it again.
        pending_live.sort(key=lambda row: int(row["a"]))
        while trade_state.gap_detected and pending_live:
            candidate = pending_live[0]
            candidate_status = trade_state.apply_backfill([candidate])
            if candidate_status == "BACKFILL_GAP_REMAINS":
                break
            pending_live.pop(0)
            if candidate_status == "RECOVERED":
                backfill_recoveries += 1
                apply_pending_live()
                break

    for received_ms, _index, event in ordered:
        as_of_received_ms = received_ms
        session = event["stream_session_id"]
        if current_session != session:
            if session in seen_sessions:
                interleaved_sessions = True
                book.invalidate("INTERLEAVED_STREAM_SESSION")
            else:
                seen_sessions.add(session)
                book.invalidate("AWAITING_NEW_SESSION_SNAPSHOT")
            current_session = session

        kind = event["event_type"]
        payload = event["payload"]
        if kind == "sessionAnchor":
            continue
        if kind == "aggTrade":
            trade_date = datetime.fromtimestamp(
                int(payload["T"]) / 1000, timezone.utc
            ).date()
            recorded_anchor_id = session_anchors.get(trade_date)
            if recorded_anchor_id is not None and active_anchor_date != trade_date:
                trade_state.begin_utc_session(recorded_anchor_id, trade_date)
                trade_state_seeded = True
                active_anchor_date = trade_date
            trade_id = int(payload["a"])
            signature = (
                str(payload["p"]), str(payload["q"]), int(payload["T"]), bool(payload["m"])
            )
            prior = trade_payloads.get(trade_id)
            if prior is not None:
                if prior != signature:
                    conflicting_trade_duplicate = True
                else:
                    duplicate_trade_count += 1
                if event["source"] == "REST_GAP_BACKFILL" and trade_state.gap_detected:
                    apply_backfill_and_pending(payload)
                continue
            trade_payloads[trade_id] = signature
            quantity = _decimal(payload["q"], "trade quantity", minimum=Decimal("0.000000000000000001"))
            price = _decimal(payload["p"], "trade price", minimum=Decimal("0.000000000000000001"))
            if payload["m"]:
                sell_volume += quantity
                sell_quote += price * quantity
            else:
                buy_volume += quantity
                buy_quote += price * quantity
            trade_event_count += 1

            if not trade_state_seeded:
                trade_state.begin_stream_seed(trade_id, int(payload["T"]))
                trade_state_seeded = True
            if event["source"] == "REST_GAP_BACKFILL" and trade_state.gap_detected:
                apply_backfill_and_pending(payload)
            elif trade_state.gap_detected:
                pending_live.append(payload)
            else:
                status = trade_state.ingest(payload)
                if status in {"GAP_DETECTED", "GAP_PENDING"}:
                    pending_live.append(payload)
                elif status == "OUT_OF_ORDER":
                    out_of_order_trade_id = True
        elif kind == "depthSnapshot":
            if interleaved_sessions:
                book.invalidate("INTERLEAVED_STREAM_SESSION")
                continue
            depth_key = (session, str(event["event_key"]))
            signature = repr(payload)
            if depth_key in depth_seen:
                if depth_seen[depth_key] != signature:
                    conflicting_depth_duplicate = True
                    book.invalidate("CONFLICTING_DUPLICATE_DEPTH_EVENT")
                else:
                    duplicate_depth_count += 1
                continue
            depth_seen[depth_key] = signature
            book.load_snapshot(payload, received_ms)
            depth_snapshot_count += 1
        elif kind == "depthUpdate":
            if interleaved_sessions:
                book.invalidate("INTERLEAVED_STREAM_SESSION")
                continue
            depth_key = (session, str(event["event_key"]))
            signature = repr(payload)
            if depth_key in depth_seen:
                if depth_seen[depth_key] != signature:
                    conflicting_depth_duplicate = True
                    book.invalidate("CONFLICTING_DUPLICATE_DEPTH_EVENT")
                else:
                    duplicate_depth_count += 1
                continue
            depth_seen[depth_key] = signature
            status = book.apply_update(payload, received_ms)
            if status in {"SEQUENCE_GAP", "SNAPSHOT_BRIDGE_GAP", "CROSSED_BOOK", "INVALID_SEQUENCE"}:
                depth_gap_count += 1
        else:
            ignored_derivatives_events += 1

    trade_snapshot = trade_state.snapshot() if trade_event_count else None
    observed_total = buy_volume + sell_volume
    observed_delta = buy_volume - sell_volume
    trade_integrity = (
        "CONFLICTING_SESSION_ANCHOR" if conflicting_session_anchor
        else "CONFLICTING_DUPLICATE_TRADE_ID" if conflicting_trade_duplicate
        else "OUT_OF_ORDER_TRADE_ID" if out_of_order_trade_id
        else "ID_GAP_UNRECOVERED" if trade_snapshot and trade_snapshot["gap_detected"]
        else "CONTIGUOUS_FROM_SEED" if trade_snapshot and trade_snapshot["coverage_complete"]
        else "INCOMPLETE_NO_TRADE_EVENTS"
    )
    depth_metrics = book.metrics(as_of_received_ms)
    if conflicting_depth_duplicate:
        depth_metrics = {
            **depth_metrics,
            "status": "CONFLICTING_DUPLICATE_DEPTH_EVENT",
            "sequence_valid": False,
            "spread_bps": None,
            "bid_quote_depth": None,
            "ask_quote_depth": None,
            "depth_imbalance": None,
        }
    cvd_value = (
        trade_snapshot["cvd_value"]
        if trade_snapshot and not conflicting_session_anchor
        and not conflicting_trade_duplicate and not out_of_order_trade_id else None
    )
    session_delta = (
        trade_snapshot["session_delta"]
        if trade_snapshot and not conflicting_session_anchor
        and not conflicting_trade_duplicate and not out_of_order_trade_id else None
    )
    cvd_scope = (
        "SINCE_UTC_SESSION_START"
        if trade_snapshot and active_anchor_date is not None
        and trade_state.session_date_utc == active_anchor_date
        else trade_snapshot["cvd_scope"] if trade_snapshot else None
    )
    return {
        "market_type": MARKET_TYPE,
        "symbol": normalized_symbol,
        "replay_only": True,
        "signal_eligibility": "NOT_EVALUATED_REPLAY_ONLY",
        "event_count": len(events),
        "stream_sessions": sorted(seen_sessions),
        "stream_session_count": len(seen_sessions),
        "as_of_received_at_ms": as_of_received_ms,
        "trade_count": trade_event_count,
        "duplicate_trade_count": duplicate_trade_count,
        "conflicting_trade_duplicate": conflicting_trade_duplicate,
        "conflicting_session_anchor": conflicting_session_anchor,
        "session_anchor_count": len(session_anchors),
        "session_anchor_dates": sorted(day.isoformat() for day in session_anchors),
        "out_of_order_trade_id": out_of_order_trade_id,
        "buy_volume": float(buy_volume),
        "sell_volume": float(sell_volume),
        "observed_delta": float(observed_delta),
        "observed_quote_delta": float(buy_quote - sell_quote),
        "observed_delta_ratio": float(observed_delta / observed_total) if observed_total > 0 else None,
        "observed_delta_scope": "UNIQUE_ARCHIVED_AGGTRADES_NOT_PROVEN_COMPLETE",
        "cvd_value": cvd_value,
        "cvd_scope": cvd_scope,
        "cvd_status": (
            "INVALID_CONFLICTING_SESSION_ANCHOR" if conflicting_session_anchor
            else "INVALID_CONFLICTING_DUPLICATE" if conflicting_trade_duplicate
            else "INVALID_OUT_OF_ORDER_TRADE_ID" if out_of_order_trade_id
            else trade_snapshot["cvd_status"] if trade_snapshot else "NOT_AVAILABLE_NO_TRADES"
        ),
        "cvd_seed_trade_id": trade_snapshot["cvd_seed_trade_id"] if trade_snapshot else None,
        "last_agg_trade_id": trade_snapshot["last_agg_trade_id"] if trade_snapshot else None,
        "trade_integrity": trade_integrity,
        "trade_gap_detected": bool(trade_snapshot and trade_snapshot["gap_detected"]),
        "backfill_recoveries": backfill_recoveries,
        "session_date_utc": trade_snapshot["session_date_utc"] if trade_snapshot else None,
        "session_delta": session_delta,
        "session_delta_coverage_complete": bool(
            trade_snapshot
            and trade_snapshot["session_delta_coverage_complete"]
            and not conflicting_session_anchor
            and not conflicting_trade_duplicate
            and not out_of_order_trade_id
        ),
        "session_timezone": "UTC",
        "depth": depth_metrics,
        "depth_snapshot_count": depth_snapshot_count,
        "depth_gap_count": depth_gap_count,
        "duplicate_depth_count": duplicate_depth_count,
        "conflicting_depth_duplicate": conflicting_depth_duplicate,
        "interleaved_stream_sessions": interleaved_sessions,
        "ignored_derivatives_context_events": ignored_derivatives_events,
        "data_provenance": {
            "trade_side": "BINANCE_USDM_AGGTRADE_BUYER_IS_MAKER_INFERENCE",
            "depth": "BINANCE_USDM_REST_SNAPSHOT_PLUS_PU_CHAIN_VALIDATED_DIFFS",
            "decision_clock": "RECEIVED_AT_MS",
            "ohlcv_volume_used_for_delta": False,
            "full_quoted_bid_ask_executed_volume": False,
        },
    }
