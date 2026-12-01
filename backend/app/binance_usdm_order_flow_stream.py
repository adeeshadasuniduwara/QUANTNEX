"""Read-only Binance USDⓈ-M Futures aggTrade + diff-depth stream.

Depth is published only after a REST snapshot bridge and a continuous Futures
pu chain. Any gap, malformed event or queue overflow invalidates the book and
forces reconnect/resnapshot. This module never places orders.
"""
from __future__ import annotations
import asyncio, json, math, time, uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable
import httpx
from websockets.asyncio.client import connect
from .binance_usdm_order_flow import (
    MARKET_TYPE, FuturesOrderFlowError, normalize_usdm_agg_trade,
    normalize_usdm_depth_update, normalize_usdm_depth_snapshot, normalize_usdm_mark_price, normalize_usdm_force_order,
)
from .binance_order_flow_state import AggTradeCvdState
from .binance_usdm_order_flow_backfill import (
    BinanceUsdmAggTradeBackfill,
    UsdmAggTradeBackfillError,
)

WS_BASE = "wss://fstream.binance.com/stream"
REST_DEPTH = "https://fapi.binance.com/fapi/v1/depth"
MAX_BUFFERED = 4096

class UsdmStreamError(RuntimeError):
    pass

class BinanceUsdmOrderFlowStream:
    def __init__(self, symbol: str, *, websocket_factory=connect, max_buffered_events=MAX_BUFFERED,
                 reconnect_initial_seconds=1.0, reconnect_max_seconds=30.0):
        self.symbol = str(symbol or "").strip().upper()
        if not self.symbol.isalnum() or not 5 <= len(self.symbol) <= 25:
            raise UsdmStreamError("Invalid USDⓈ-M Futures symbol.")
        if isinstance(max_buffered_events, bool) or not isinstance(max_buffered_events, int) or max_buffered_events < 100:
            raise UsdmStreamError("Futures event buffer must be at least 100.")
        if not 0 < reconnect_initial_seconds <= reconnect_max_seconds:
            raise UsdmStreamError("Invalid reconnect backoff bounds.")
        self.websocket_factory = websocket_factory
        self.max_buffered_events = max_buffered_events
        self.reconnect_initial_seconds = reconnect_initial_seconds
        self.reconnect_max_seconds = reconnect_max_seconds
        self.session_id = uuid.uuid4().hex
        self.capture_events = deque()
        self.recent_trades: deque[dict[str, Any]] = deque(maxlen=5000)
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self.last_update_id = None
        self.sequence_valid = False
        self.last_trade = None
        self.last_trade_at = None
        self.last_depth_at = None
        self.last_message_at = None
        self.status = "STOPPED"
        self.last_error = None
        self.last_error_status_code = None
        self.gap_count = 0
        self.trade_count = 0
        self.dropped_events = 0
        self.last_mark_price = None
        self.last_mark_price_at = None
        self.recent_liquidations: deque[dict[str, Any]] = deque(maxlen=5000)
        self.cvd_state = AggTradeCvdState(self.symbol)
        self.trade_integrity_status = "UNSEEDED"
        self.session_anchor_attempted = False
        self.session_anchor_status = "NOT_ATTEMPTED"
        self.session_start_trade_id = None
        self.session_date_utc = None
        self.last_trade_backfill_error = None
        self._gap_retry_not_before = 0.0
        self.liquidation_count = 0
        self.stream_url = f"{WS_BASE}?streams={self.symbol.lower()}@aggTrade/{self.symbol.lower()}@depth@100ms/{self.symbol.lower()}@markPrice@1s/{self.symbol.lower()}@forceOrder"

    def _queue(self, event):
        if len(self.capture_events) >= self.max_buffered_events:
            self.dropped_events += 1
            self.sequence_valid = False
            raise UsdmStreamError("Futures raw-event queue overflow; capture continuity lost.")
        self.capture_events.append(event)

    async def _receive_to_queue(self, websocket, queue, stop_event):
        while not stop_event.is_set():
            raw = await websocket.recv()
            try:
                msg = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
                raise UsdmStreamError("Invalid Futures WebSocket JSON.") from exc
            data = msg.get("data") if isinstance(msg, dict) else None
            if not isinstance(data, dict):
                raise UsdmStreamError("Futures stream payload is invalid.")
            kind = data.get("e")
            event_symbol = data.get("s")
            if kind == "forceOrder" and isinstance(data.get("o"), dict):
                event_symbol = data["o"].get("s")
            if str(event_symbol or "").upper() != self.symbol:
                raise UsdmStreamError("Futures stream symbol mismatch.")
            stream_name = str(msg.get("stream") or "").lower()
            if stream_name and not stream_name.startswith(self.symbol.lower() + "@"):
                raise UsdmStreamError("Futures combined-stream name mismatch.")
            if kind not in {"aggTrade", "depthUpdate", "markPriceUpdate", "forceOrder"}:
                continue
            if queue.full():
                raise UsdmStreamError("Futures bootstrap queue overflow.")
            await queue.put((kind, data, int(time.time() * 1000)))

    def _apply_snapshot(self, payload, received_ms):
        """Archive the REST book anchor before any buffered diff is applied."""
        event = normalize_usdm_depth_snapshot(
            self.symbol, payload, received_at_ms=received_ms
        )
        event.update({"source": "REST_SNAPSHOT", "stream_session_id": self.session_id})
        snapshot_id = event["payload"]["lastUpdateId"]
        event["event_key"] = f"{self.session_id}:{snapshot_id}"
        self.snapshot_update_id = snapshot_id
        self.last_update_id = None
        self.bids = {
            float(price): float(quantity)
            for price, quantity in event["payload"]["bids"]
        }
        self.asks = {
            float(price): float(quantity)
            for price, quantity in event["payload"]["asks"]
        }
        self.sequence_valid = False
        self.last_depth_at = None
        self._queue(event)
        return event

    def _apply_depth(self, event):
        if event["market_type"] != MARKET_TYPE or event["symbol"] != self.symbol:
            raise UsdmStreamError("Cross-market or cross-symbol Futures depth event rejected.")
        p = event["payload"]
        if self.last_update_id is None:
            if not (p["U"] <= self.snapshot_update_id <= p["u"]):
                if p["u"] <= self.snapshot_update_id:
                    return False
                raise UsdmStreamError("Futures depth event failed to bridge REST snapshot.")
        else:
            if p["pu"] != self.last_update_id or p["u"] <= self.last_update_id:
                self.sequence_valid = False
                self.gap_count += 1
                raise UsdmStreamError("Futures pu sequence gap; invalidate and resnapshot.")
        for price, qty in p["b"]:
            px, q = float(price), float(qty)
            if q == 0: self.bids.pop(px, None)
            else: self.bids[px] = q
        for price, qty in p["a"]:
            px, q = float(price), float(qty)
            if q == 0: self.asks.pop(px, None)
            else: self.asks[px] = q
        self.last_update_id = p["u"]
        self.sequence_valid = True
        self.last_depth_at = datetime.fromtimestamp(event["event_time_ms"] / 1000, tz=timezone.utc)
        self.last_message_at = datetime.now(timezone.utc)
        queued = {**event, "source": "WEBSOCKET", "stream_session_id": self.session_id}
        queued["event_key"] = f"{self.session_id}:{p['u']}"
        self._queue(queued)
        return True

    def _append_recent_trade(self, event):
        payload = event["payload"]
        self.recent_trades.append({
            "agg_trade_id": int(payload["a"]),
            "event_time_ms": int(event["event_time_ms"]),
            "quantity": float(payload["q"]),
            "buyer_is_maker": bool(payload["m"]),
        })

    def _queue_session_anchor(self, anchor):
        """Persist UTC session-start metadata separately from aggTrade rows."""
        session_date = str(anchor["session_date_utc"])
        first_trade_id = int(anchor["session_start_trade_id"])
        first_trade_time_ms = int(anchor["first_trade_time_ms"])
        received_ms = int(time.time() * 1000)
        self._queue({
            "market_type": MARKET_TYPE,
            "symbol": self.symbol,
            "event_type": "sessionAnchor",
            "event_key": f"{self.session_id}:{session_date}",
            "event_time_ms": first_trade_time_ms,
            "received_at_ms": received_ms,
            "source": "REST_SESSION_ANCHOR",
            "stream_session_id": self.session_id,
            "sequence_first": first_trade_id,
            "sequence_last": first_trade_id,
            "payload": dict(anchor),
        })

    def _apply_trade(self, data, received_ms):
        event = normalize_usdm_agg_trade(self.symbol, data, received_at_ms=received_ms)
        event.update({"source": "WEBSOCKET", "stream_session_id": self.session_id})
        payload = event["payload"]
        previous_session_date = self.cvd_state.session_date_utc
        if self.cvd_state.seed_trade_id is None:
            self.cvd_state.begin_stream_seed(int(payload["a"]), int(payload["T"]))
        state_status = self.cvd_state.ingest(payload)
        if previous_session_date is not None and self.cvd_state.session_date_utc != previous_session_date:
            self.session_anchor_attempted = False
            self.session_anchor_status = "UTC_SESSION_ROLLOVER_REANCHOR_PENDING"
            self.session_start_trade_id = None
            self.session_date_utc = (
                self.cvd_state.session_date_utc.isoformat()
                if self.cvd_state.session_date_utc else None
            )
        if state_status == "APPLIED":
            self._append_recent_trade(event)
            self.trade_integrity_status = "CONTIGUOUS"
        elif state_status in {"GAP_DETECTED", "GAP_PENDING"}:
            self.trade_integrity_status = "ID_GAP_PENDING"
        elif state_status == "OUT_OF_ORDER":
            self.trade_integrity_status = "OUT_OF_ORDER_TRADE_ID"
        elif state_status == "DUPLICATE":
            self.trade_integrity_status = "DUPLICATE_IGNORED"
        self.last_trade = {
            "price": payload["p"],
            "quantity": payload["q"],
            "buyer_is_maker": payload["m"],
            "event_time_ms": event["event_time_ms"],
        }
        self.last_trade_at = datetime.fromtimestamp(event["event_time_ms"] / 1000, tz=timezone.utc)
        self.last_message_at = datetime.now(timezone.utc)
        self.trade_count += 1
        self._queue(event)
        return event, state_status

    async def _attempt_utc_session_anchor(self, client):
        if self.session_anchor_attempted or self.cvd_state.last_agg_trade_id is None:
            return
        if self.cvd_state.gap_detected or self.cvd_state.out_of_order_count:
            self.session_anchor_status = "DEFERRED_TRADE_INTEGRITY_INCOMPLETE"
            return
        self.session_anchor_attempted = True
        last_trade_id = int(self.cvd_state.last_agg_trade_id)
        last_trade_time_ms = self.cvd_state.last_trade_time_ms
        if last_trade_time_ms is None:
            self.session_anchor_status = "NO_TRADE_TIME"
            return
        session_date = datetime.fromtimestamp(last_trade_time_ms / 1000, timezone.utc).date()
        collector = BinanceUsdmAggTradeBackfill(client, self.symbol, self.session_id)
        try:
            result = await collector.fetch_session_prefix(
                session_date,
                last_trade_id,
                max_session_trades=1000,
            )
        except UsdmAggTradeBackfillError as exc:
            self.session_anchor_status = exc.code
            self.last_trade_backfill_error = {
                "code": exc.code,
                "status_code": exc.status_code,
                "retry_after_seconds": exc.retry_after_seconds,
                "used_weight_1m": exc.used_weight_1m,
            }
            return
        anchor = result.get("anchor")
        if isinstance(anchor, dict):
            self.session_start_trade_id = anchor.get("session_start_trade_id")
            self.session_date_utc = anchor.get("session_date_utc")
            self._queue_session_anchor(anchor)
        error = result.get("error")
        self.last_trade_backfill_error = error if isinstance(error, dict) else None
        if result.get("complete") is not True:
            self.session_anchor_status = str(result.get("reason") or "SESSION_ANCHOR_INCOMPLETE")
            return
        rebuilt = AggTradeCvdState(self.symbol)
        rebuilt.begin_utc_session(
            int(anchor["session_start_trade_id"]),
            session_date,
        )
        for event in result["events"]:
            state_status = rebuilt.ingest(event["payload"])
            if state_status != "APPLIED":
                self.session_anchor_status = "SESSION_REPLAY_NOT_CONTIGUOUS"
                return
        if rebuilt.last_agg_trade_id != last_trade_id or not rebuilt.session_coverage_complete:
            self.session_anchor_status = "SESSION_REPLAY_DID_NOT_REACH_STREAM_HEAD"
            return
        self.cvd_state = rebuilt
        for event in result["events"]:
            self._queue(event)
        self.session_anchor_status = "COMPLETE_UTC_SESSION_PREFIX"
        self.trade_integrity_status = "CONTIGUOUS_UTC_SESSION_BACKFILL"
        self.last_trade_backfill_error = None

    async def _recover_trade_gap(self, client, current_event):
        if not self.cvd_state.gap_detected:
            return False
        expected = self.cvd_state.gap_expected_id
        observed = int(current_event["payload"]["a"])
        if expected is None or observed <= expected:
            self.trade_integrity_status = "ID_GAP_INVALID_RANGE"
            return False
        if time.monotonic() < self._gap_retry_not_before:
            return False
        collector = BinanceUsdmAggTradeBackfill(client, self.symbol, self.session_id)
        previous_session_date = self.cvd_state.session_date_utc
        try:
            backfill = await collector.fetch_range(
                int(expected),
                observed - 1,
            )
            previous_trade_time = self.cvd_state.last_trade_time_ms
            for event in backfill:
                event_time = int(event["event_time_ms"])
                if previous_trade_time is not None and event_time < previous_trade_time:
                    raise UsdmAggTradeBackfillError(
                        "REST gap backfill trade timestamps move backwards.",
                        code="NON_MONOTONIC_TRADE_TIME",
                    )
                previous_trade_time = event_time
            current_trade_time = int(current_event["event_time_ms"])
            if previous_trade_time is not None and current_trade_time < previous_trade_time:
                raise UsdmAggTradeBackfillError(
                    "Observed successor trade timestamp precedes its REST backfill.",
                    code="NON_MONOTONIC_TRADE_TIME",
                )
            rows = [event["payload"] for event in backfill]
            rows.append(current_event["payload"])
            status = self.cvd_state.apply_backfill(rows)
        except UsdmAggTradeBackfillError as exc:
            self.trade_integrity_status = exc.code
            self.last_trade_backfill_error = {
                "code": exc.code,
                "status_code": exc.status_code,
                "retry_after_seconds": exc.retry_after_seconds,
                "used_weight_1m": exc.used_weight_1m,
            }
            delay = exc.retry_after_seconds
            if delay is None:
                delay = 60.0 if exc.status_code in {418, 429, 403, 451} else 5.0
            self._gap_retry_not_before = time.monotonic() + min(max(float(delay), 1.0), 300.0)
            return False
        if status != "RECOVERED":
            self.trade_integrity_status = status
            return False
        for event in backfill:
            self._queue(event)
            self._append_recent_trade(event)
        self._append_recent_trade(current_event)
        if self.cvd_state.session_date_utc != previous_session_date:
            self.session_anchor_attempted = False
            self.session_anchor_status = "UTC_SESSION_ROLLOVER_REANCHOR_PENDING"
            self.session_start_trade_id = None
            self.session_date_utc = (
                self.cvd_state.session_date_utc.isoformat()
                if self.cvd_state.session_date_utc else None
            )
        self.trade_integrity_status = "CONTIGUOUS_AFTER_REST_BACKFILL"
        self.last_trade_backfill_error = None
        self._gap_retry_not_before = 0.0
        return True

    async def _apply_market_event(self, kind, data, received_ms, client=None):
        if kind == "aggTrade":
            event, state_status = self._apply_trade(data, received_ms)
            if state_status in {"GAP_DETECTED", "GAP_PENDING"} and client is not None:
                await self._recover_trade_gap(client, event)
            if (
                self.sequence_valid
                and client is not None
                and not self.session_anchor_attempted
                and not self.cvd_state.gap_detected
                and not self.cvd_state.out_of_order_count
            ):
                await self._attempt_utc_session_anchor(client)
        elif kind == "depthUpdate":
            normalized = normalize_usdm_depth_update(self.symbol, data, received_at_ms=received_ms)
            self._apply_depth(normalized)
        elif kind == "markPriceUpdate":
            self._apply_mark_price(data, received_ms)
        elif kind == "forceOrder":
            self._apply_force_order(data, received_ms)

    def _apply_mark_price(self, data, received_ms):
        event = normalize_usdm_mark_price(self.symbol, data, received_at_ms=received_ms)
        event.update({"source": "WEBSOCKET", "stream_session_id": self.session_id})
        payload = event["payload"]
        self.last_mark_price = {"mark_price": payload["p"], "index_price": payload["i"],
            "funding_rate": payload["r"], "next_funding_time_ms": payload["T"],
            "event_time_ms": event["event_time_ms"]}
        self.last_mark_price_at = datetime.fromtimestamp(event["event_time_ms"] / 1000, tz=timezone.utc)
        self._queue(event)

    def _apply_force_order(self, data, received_ms):
        event = normalize_usdm_force_order(self.symbol, data, received_at_ms=received_ms)
        event.update({"source": "WEBSOCKET", "stream_session_id": self.session_id})
        order = event["payload"]["o"]
        self.recent_liquidations.append({"event_time_ms": event["event_time_ms"],
            "side": order["S"], "quantity": float(order["z"]), "price": float(order["ap"])})
        self.liquidation_count += 1
        self._queue(event)

    async def _bootstrap(self, websocket, client, stop_event):
        queue = asyncio.Queue(maxsize=2048)
        receiver = asyncio.create_task(self._receive_to_queue(websocket, queue, stop_event))
        try:
            response = await client.get(REST_DEPTH, params={"symbol":self.symbol,"limit":1000})
            response.raise_for_status()
            snapshot = response.json()
            if (not isinstance(snapshot, dict) or isinstance(snapshot.get("lastUpdateId"), bool)
                    or not isinstance(snapshot.get("lastUpdateId"), int) or snapshot["lastUpdateId"] < 0):
                raise UsdmStreamError("Invalid USDⓈ-M Futures REST depth snapshot.")
            self._apply_snapshot(snapshot, int(time.time() * 1000))
            deadline = time.monotonic() + 10
            while not stop_event.is_set() and not self.sequence_valid:
                remaining = deadline-time.monotonic()
                if remaining <= 0: raise UsdmStreamError("Timed out waiting for Futures snapshot bridge.")
                try: kind,data,received_ms = await asyncio.wait_for(queue.get(), timeout=min(1.0,remaining))
                except asyncio.TimeoutError: continue
                if kind == "depthUpdate":
                    normalized = normalize_usdm_depth_update(self.symbol,data,received_at_ms=received_ms)
                    self._apply_depth(normalized)
                else:
                    await self._apply_market_event(kind, data, received_ms, client)
            if not self.sequence_valid:
                raise UsdmStreamError("Futures snapshot bridge was not validated.")
            return receiver, queue
        except Exception:
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
            raise

    def snapshot(self):
        now = datetime.now(timezone.utc)
        trade_age = (now-self.last_trade_at).total_seconds() if self.last_trade_at else None
        depth_age = (now-self.last_depth_at).total_seconds() if self.last_depth_at else None
        valid = self.sequence_valid and depth_age is not None and 0 <= depth_age <= 5
        window_start_ms = int(now.timestamp() * 1000) - 60_000
        recent = [trade for trade in self.recent_trades if trade["event_time_ms"] >= window_start_ms]
        recent_liquidations = [item for item in self.recent_liquidations if item["event_time_ms"] >= window_start_ms]
        liq_buy = sum(item["quantity"] for item in recent_liquidations if item["side"] == "BUY")
        liq_sell = sum(item["quantity"] for item in recent_liquidations if item["side"] == "SELL")
        buy_volume = sum(trade["quantity"] for trade in recent if not trade["buyer_is_maker"])
        sell_volume = sum(trade["quantity"] for trade in recent if trade["buyer_is_maker"])
        total_volume = buy_volume + sell_volume
        delta = buy_volume - sell_volume
        bids = sorted(self.bids.items(), reverse=True)[:20]
        asks = sorted(self.asks.items())[:20]
        cvd = self.cvd_state.snapshot()
        trade_window_coverage = (
            "INCOMPLETE_TRADE_ID_GAP" if cvd["gap_detected"]
            else "OUT_OF_ORDER_TRADE_ID" if self.cvd_state.out_of_order_count
            else "OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE"
        )
        cvd_scope = (
            "SINCE_UTC_SESSION_START"
            if cvd["session_delta_coverage_complete"]
            and self.session_anchor_status == "COMPLETE_UTC_SESSION_PREFIX"
            else cvd["cvd_scope"]
        )
        return {"market_type":MARKET_TYPE,"symbol":self.symbol,"status":self.status,
            "sequence_valid":bool(valid),"depth_ready":bool(valid and bids and asks),
            "snapshot_update_id":getattr(self,"snapshot_update_id",None),"last_update_id":self.last_update_id,
            "trade_count":self.trade_count,"last_trade":self.last_trade,
            "mark_price":self.last_mark_price,
            "mark_price_age_seconds":round((now-self.last_mark_price_at).total_seconds(),3) if self.last_mark_price_at else None,
            "liquidation_flow_60s":{"event_count":len(recent_liquidations),"buy_side_quantity":liq_buy,
                "sell_side_quantity":liq_sell,"observed_quantity":liq_buy+liq_sell,
                "coverage":"OBSERVED_FORCE_ORDER_STREAM_SAMPLE_NOT_TOTAL_MARKET_LIQUIDATIONS"},
            "last_liquidation":({"event_time_ms":recent_liquidations[-1]["event_time_ms"],
                "side":recent_liquidations[-1]["side"],"quantity":recent_liquidations[-1]["quantity"],
                "average_price":recent_liquidations[-1]["price"]} if recent_liquidations else None),
            "liquidation_event_count":self.liquidation_count,
            "trade_flow_60s":{"window_start_ms":window_start_ms,"window_seconds":60,
                "trade_count":len(recent),"buy_volume":buy_volume,"sell_volume":sell_volume,
                "total_volume":total_volume,"delta":delta,
                "delta_ratio":delta/total_volume if total_volume>0 else None,
                "coverage":trade_window_coverage,
                "cvd_value":cvd["cvd_value"],"cvd_status":cvd["cvd_status"],
                "cvd_scope":cvd_scope,"session_delta":cvd["session_delta"],
                "session_delta_coverage_complete":cvd["session_delta_coverage_complete"],
                "session_timezone":"UTC","session_date_utc":cvd["session_date_utc"],
                "session_start_trade_id":cvd["session_start_trade_id"]},
            "trade_integrity_status":self.trade_integrity_status,
            "cvd":{**cvd,"cvd_scope":cvd_scope},
            "session_anchor_status":self.session_anchor_status,
            "session_start_trade_id":self.session_start_trade_id,
            "session_date_utc":self.session_date_utc,
            "last_trade_backfill_error":self.last_trade_backfill_error,
            "trade_age_seconds":round(trade_age,3) if trade_age is not None else None,
            "depth_age_seconds":round(depth_age,3) if depth_age is not None else None,
            "bids":[{"price":str(p),"quantity":str(q)} for p,q in bids],
            "asks":[{"price":str(p),"quantity":str(q)} for p,q in asks],
            "gap_count":self.gap_count,"dropped_events":self.dropped_events,
            "last_error":self.last_error,"last_error_status_code":self.last_error_status_code,
            "coverage":"OBSERVED_EVENTS_ONLY_NOT_PROVEN_COMPLETE"}

    async def run(self, client, stop_event, on_update=None):
        attempt = 0
        while not stop_event.is_set():
            receiver = None
            try:
                self.status = "CONNECTING"; self.sequence_valid = False
                self.last_update_id = None; self.bids = {}; self.asks = {}
                self.recent_trades.clear(); self.last_trade = None; self.last_trade_at = None; self.last_mark_price = None; self.last_mark_price_at = None; self.recent_liquidations.clear()
                self.session_id = uuid.uuid4().hex
                async with self.websocket_factory(self.stream_url,ping_interval=20,ping_timeout=60,
                    close_timeout=10,open_timeout=10,max_size=1048576,max_queue=256) as websocket:
                    self.status = "BOOTSTRAPPING"
                    receiver, queue = await self._bootstrap(websocket,client,stop_event)
                    self.status = "LIVE"; self.last_error = None; self.last_error_status_code = None; attempt = 0
                    if on_update: await on_update(self.snapshot())
                    while not stop_event.is_set():
                        if receiver.done():
                            error = receiver.exception()
                            if error is not None: raise error
                            raise UsdmStreamError("Futures WebSocket receiver stopped unexpectedly.")
                        try: kind,data,received_ms = await asyncio.wait_for(queue.get(),timeout=1.0)
                        except asyncio.TimeoutError:
                            if on_update: await on_update(self.snapshot())
                            continue
                        self.last_message_at = datetime.now(timezone.utc)
                        await self._apply_market_event(kind, data, received_ms, client)
                        if on_update: await on_update(self.snapshot())
                    receiver.cancel()
                    await asyncio.gather(receiver,return_exceptions=True)
            except asyncio.CancelledError:
                if receiver: receiver.cancel()
                raise
            except Exception as exc:
                if receiver:
                    receiver.cancel()
                    await asyncio.gather(receiver,return_exceptions=True)
                self.sequence_valid = False; self.status = "RECONNECTING"
                response = getattr(exc, "response", None)
                raw_status = getattr(response, "status_code", None)
                self.last_error_status_code = (
                    int(raw_status) if isinstance(raw_status, int) and not isinstance(raw_status, bool)
                    else None
                )
                self.last_error = f"{type(exc).__name__}: {exc}"
                if on_update: await on_update(self.snapshot())
                delay=min(self.reconnect_max_seconds,self.reconnect_initial_seconds*(2**min(attempt,8)))
                attempt += 1
                try: await asyncio.wait_for(stop_event.wait(),timeout=delay)
                except asyncio.TimeoutError: pass
        self.sequence_valid = False; self.status = "STOPPED"
        if on_update: await on_update(self.snapshot())
