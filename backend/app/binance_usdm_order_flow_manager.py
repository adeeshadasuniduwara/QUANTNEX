"""Bounded, on-demand lifecycle manager for read-only USDⓈ-M Futures Order Flow streams.

The default capture set is retained for the Footprint workspace. Signal requests
may lease any exchange-discovered symbol through a bounded LRU stream pool; a
symbol is never treated as covered merely because it exists in exchangeInfo.
"""
from __future__ import annotations

import asyncio
import math
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx

from .binance_usdm_order_flow_stream import BinanceUsdmOrderFlowStream, UsdmStreamError
from .database import SessionLocal
from .order_flow_usdm_recorder import record_usdm_market_events

DEFAULT_USDM_SYMBOLS = ("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT")
MAX_USDM_STREAMS = 5


class BinanceUsdmOrderFlowManager:
    def __init__(
        self,
        *,
        symbols=DEFAULT_USDM_SYMBOLS,
        max_streams=MAX_USDM_STREAMS,
        stream_factory=BinanceUsdmOrderFlowStream,
    ):
        normalized = []
        for value in symbols:
            symbol = str(value or "").strip().upper()
            if symbol.isalnum() and 5 <= len(symbol) <= 25 and symbol not in normalized:
                normalized.append(symbol)
        if (
            isinstance(max_streams, bool)
            or not isinstance(max_streams, int)
            or not 1 <= max_streams <= MAX_USDM_STREAMS
        ):
            raise ValueError("USDⓈ-M Futures stream pool size must be an integer from 1 to 5.")
        if not normalized or len(normalized) > max_streams:
            raise ValueError("USDⓈ-M Futures stream pool must contain 1–5 valid unique symbols.")
        self.symbols = tuple(normalized)
        self.max_streams = max_streams
        self.stream_factory = stream_factory
        self.streams = {}
        self.tasks = {}
        self.stop_events = {}
        self.snapshots = {}
        self.client = None
        self.closed = False
        self._lock = asyncio.Lock()
        self._defaults_started = False
        self._last_requested: dict[str, float] = {}
        self._signal_leases: dict[str, int] = {}
        self._persist_tasks = set()
        self._persist_tasks_by_symbol: dict[str, set[asyncio.Task]] = {}
        self.last_persist_error = None
        self.last_persist_at = None
        self.persisted_events = 0
        self._prune_lock = threading.Lock()
        self._last_prune = 0.0
        self._last_flush: dict[str, float] = {}

    @property
    def active_stream_count(self) -> int:
        return sum(not task.done() for task in self.tasks.values())

    def _start_stream_locked(self, symbol: str) -> None:
        if self.client is None or self.client.is_closed:
            raise UsdmStreamError("USDⓈ-M Futures capture manager is not running.")
        existing = self.tasks.get(symbol)
        if existing is not None and not existing.done():
            return
        stream = self.stream_factory(symbol)
        stop = asyncio.Event()
        self.streams[symbol] = stream
        self.stop_events[symbol] = stop
        self._last_requested[symbol] = time.monotonic()
        self._signal_leases.setdefault(symbol, 0)
        task = asyncio.create_task(
            stream.run(
                self.client,
                stop,
                on_update=lambda snapshot, active_symbol=symbol: self._on_update(
                    active_symbol, snapshot
                ),
            ),
            name=f"quantnex-usdm-orderflow-{symbol.lower()}",
        )
        self.tasks[symbol] = task

    async def start(self):
        async with self._lock:
            if self.client is None or self.client.is_closed:
                self.client = httpx.AsyncClient(
                    timeout=httpx.Timeout(8.0, connect=3.0),
                    limits=httpx.Limits(
                        max_connections=self.max_streams * 2,
                        max_keepalive_connections=self.max_streams,
                    ),
                )
            self.closed = False
            # Start the default workspace symbols only once per manager lifecycle.
            # Dynamic signal requests must not be displaced by a later start() call.
            if not self._defaults_started:
                for symbol in self.symbols:
                    if len(self.streams) >= self.max_streams:
                        break
                    self._start_stream_locked(symbol)
                self._defaults_started = True

    def _persist(self, events):
        db = SessionLocal()
        try:
            return record_usdm_market_events(db, events)
        finally:
            db.close()

    async def _on_update(self, symbol, snapshot):
        self.snapshots[symbol] = snapshot
        stream = self.streams.get(symbol)
        if stream is None:
            return
        now = time.monotonic()
        flush_due = (
            len(stream.capture_events) >= 64
            or symbol not in self._last_flush
            or now - self._last_flush.get(symbol, 0.0) >= 1.0
            or snapshot.get("status") in {"RECONNECTING", "STOPPED"}
        )
        if not flush_due:
            return
        batch = []
        while stream.capture_events and len(batch) < 256:
            batch.append(stream.capture_events.popleft())
        if batch:
            self._last_flush[symbol] = now
            task = asyncio.create_task(
                asyncio.to_thread(self._persist, batch),
                name=f"quantnex-usdm-persist-{symbol.lower()}",
            )
            self._persist_tasks.add(task)
            self._persist_tasks_by_symbol.setdefault(symbol, set()).add(task)

            def finished(done):
                self._persist_tasks.discard(done)
                symbol_tasks = self._persist_tasks_by_symbol.get(symbol)
                if symbol_tasks is not None:
                    symbol_tasks.discard(done)
                    if not symbol_tasks:
                        self._persist_tasks_by_symbol.pop(symbol, None)
                if done.cancelled():
                    return
                try:
                    result = done.result()
                    self.persisted_events += int(result.get("stored", 0))
                    self.last_persist_at = datetime.now(timezone.utc).isoformat()
                    self.last_persist_error = None
                except Exception as exc:
                    self.last_persist_error = f"{type(exc).__name__}: {exc}"
                    active = self.streams.get(symbol)
                    if active is not None:
                        for event in reversed(batch):
                            active.capture_events.appendleft(event)

            task.add_done_callback(finished)

    async def _drain_symbol_capture(self, symbol: str, stream) -> None:
        """Persist all queued events before an LRU eviction can discard a stream."""
        pending = list(self._persist_tasks_by_symbol.get(symbol, set()))
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
            # Let completed-task callbacks requeue failed batches before draining.
            await asyncio.sleep(0)

        while stream.capture_events:
            batch = []
            while stream.capture_events and len(batch) < 256:
                batch.append(stream.capture_events.popleft())
            try:
                result = await asyncio.to_thread(self._persist, batch)
                if not isinstance(result, dict):
                    raise RuntimeError("Futures event recorder returned an invalid result.")
                stored = result.get("stored", 0)
                if isinstance(stored, bool) or not isinstance(stored, int) or stored < 0:
                    raise RuntimeError("Futures event recorder returned an invalid stored count.")
            except Exception as exc:
                for event in reversed(batch):
                    stream.capture_events.appendleft(event)
                self.last_persist_error = f"{type(exc).__name__}: {exc}"
                raise UsdmStreamError(
                    f"Cannot evict USDⓈ-M stream {symbol}: raw events remain unpersisted."
                ) from exc
            self.persisted_events += stored
            self.last_persist_at = datetime.now(timezone.utc).isoformat()
            self.last_persist_error = None

    async def _stop_symbol_locked(self, symbol: str) -> None:
        stop = self.stop_events.get(symbol)
        task = self.tasks.get(symbol)
        if stop is not None:
            stop.set()
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, timeout=3.0)
            except asyncio.TimeoutError:
                task.cancel()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        stream = self.streams.get(symbol)
        if stream is not None:
            await self._drain_symbol_capture(symbol, stream)
        self.tasks.pop(symbol, None)
        self.streams.pop(symbol, None)
        self.stop_events.pop(symbol, None)
        self.snapshots.pop(symbol, None)
        self._last_requested.pop(symbol, None)
        self._signal_leases.pop(symbol, None)
        self._last_flush.pop(symbol, None)

    async def stop(self):
        async with self._lock:
            self.closed = True
            for stop in self.stop_events.values():
                stop.set()
            tasks = list(self.tasks.values())
            client = self.client
        if tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=5.0,
                )
            except asyncio.TimeoutError:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        if self._persist_tasks:
            await asyncio.gather(*list(self._persist_tasks), return_exceptions=True)
        if client and not client.is_closed:
            await client.aclose()
        async with self._lock:
            self.tasks = {}
            self.streams = {}
            self.stop_events = {}
            self.snapshots = {}
            self._last_requested.clear()
            self._signal_leases.clear()
            self._last_flush.clear()
            self._defaults_started = False
            self.client = None

    def get_snapshot(self, symbol, depth: int = 20):
        normalized = str(symbol or "").strip().upper()
        if normalized not in self.symbols:
            raise UsdmStreamError(
                "This symbol is not in the default USDⓈ-M Futures workspace capture set; "
                "use the on-demand signal snapshot for other exchange-discovered contracts."
            )
        stream = self.streams.get(normalized)
        if stream is None:
            return {
                "market_type": "BINANCE_USDM_FUTURES",
                "symbol": normalized,
                "status": "STARTING",
                "sequence_valid": False,
                "depth_ready": False,
            }
        return stream.snapshot(depth=depth)

    @staticmethod
    def _snapshot_ready(snapshot) -> bool:
        if not isinstance(snapshot, dict):
            return False
        flow = snapshot.get("trade_flow_60s")
        if not isinstance(flow, dict):
            return False
        try:
            trade_age = float(snapshot.get("trade_age_seconds"))
            depth_age = float(snapshot.get("depth_age_seconds"))
            raw_trade_count = flow.get("trade_count")
            if isinstance(raw_trade_count, bool):
                return False
            trade_count = int(raw_trade_count)
            total_volume = float(flow.get("total_volume"))
        except (TypeError, ValueError, OverflowError):
            return False
        return (
            snapshot.get("market_type") == "BINANCE_USDM_FUTURES"
            and snapshot.get("status") == "LIVE"
            and snapshot.get("sequence_valid") is True
            and snapshot.get("depth_ready") is True
            and math.isfinite(trade_age)
            and 0 <= trade_age <= 15
            and math.isfinite(depth_age)
            and 0 <= depth_age <= 5
            and trade_count > 0
            and math.isfinite(total_volume)
            and total_volume > 0
        )

    async def get_signal_snapshot(self, symbol, *, wait_seconds=2.0):
        """Lease a sequence-valid stream for any active USDⓈ-M symbol.

        The pool is bounded to five concurrent streams and evicts the least
        recently requested unleased symbol. A capacity conflict or stream that
        does not become ready returns an explicit not-ready result.
        """
        normalized = str(symbol or "").strip().upper()
        if not normalized.isalnum() or not 5 <= len(normalized) <= 25:
            raise UsdmStreamError("Invalid USDⓈ-M Futures symbol for on-demand capture.")
        if isinstance(wait_seconds, bool):
            raise UsdmStreamError("Futures Order Flow wait must be between 0 and 10 seconds.")
        try:
            wait = float(wait_seconds)
        except (TypeError, ValueError, OverflowError):
            raise UsdmStreamError("Futures Order Flow wait must be between 0 and 10 seconds.") from None
        if not math.isfinite(wait) or not 0 <= wait <= 10:
            raise UsdmStreamError("Futures Order Flow wait must be between 0 and 10 seconds.")

        await self.start()
        async with self._lock:
            if self.closed or self.client is None or self.client.is_closed:
                raise UsdmStreamError("USDⓈ-M Futures capture manager is stopped.")
            task = self.tasks.get(normalized)
            if task is not None and task.done():
                await self._stop_symbol_locked(normalized)
                task = None
            if normalized not in self.streams:
                if len(self.streams) >= self.max_streams:
                    candidates = [
                        active_symbol
                        for active_symbol in self.streams
                        if self._signal_leases.get(active_symbol, 0) == 0
                    ]
                    if not candidates:
                        return {
                            "market_type": "BINANCE_USDM_FUTURES",
                            "symbol": normalized,
                            "status": "CAPTURE_CAPACITY_BUSY",
                            "sequence_valid": False,
                            "depth_ready": False,
                            "signal_ready": False,
                            "signal_not_ready_reason": (
                                "All bounded Futures Order Flow streams are currently leased; retry after a scan releases a slot."
                            ),
                        }
                    oldest = min(candidates, key=lambda item: self._last_requested.get(item, 0.0))
                    await self._stop_symbol_locked(oldest)
                self._start_stream_locked(normalized)
            self._last_requested[normalized] = time.monotonic()
            self._signal_leases[normalized] = self._signal_leases.get(normalized, 0) + 1
            stream = self.streams[normalized]
            task = self.tasks[normalized]

        try:
            deadline = asyncio.get_running_loop().time() + wait
            while True:
                snapshot = stream.snapshot()
                ready = self._snapshot_ready(snapshot)
                reason = None
                if not ready:
                    reason = (
                        snapshot.get("last_error")
                        or "Waiting for fresh aggTrade observations and a sequence-validated Futures depth book."
                    )
                result = {
                    **snapshot,
                    "signal_ready": ready,
                    "signal_not_ready_reason": reason,
                    "manager": {
                        "active_streams": self.active_stream_count,
                        "max_streams": self.max_streams,
                        "active_symbols": sorted(self.streams),
                        "eviction_policy": "LEAST_RECENTLY_REQUESTED_UNLEASED",
                        "coverage": "ON_DEMAND_BOUNDED_CAPTURE_NOT_FULL_UNIVERSE_STREAMING",
                    },
                }
                if ready or wait <= 0 or asyncio.get_running_loop().time() >= deadline or task.done():
                    return result
                await asyncio.sleep(min(0.1, max(0.0, deadline - asyncio.get_running_loop().time())))
        finally:
            async with self._lock:
                self._signal_leases[normalized] = max(
                    0, self._signal_leases.get(normalized, 1) - 1
                )
                self._last_requested[normalized] = time.monotonic()

    def status(self):
        active_streams = {
            symbol: stream.snapshot()
            for symbol, stream in self.streams.items()
        }
        return {
            "market_type": "BINANCE_USDM_FUTURES",
            "enabled": self.client is not None and not self.closed,
            "configured_symbols": list(self.symbols),
            "active_symbols": sorted(self.streams),
            "max_streams": self.max_streams,
            "active_streams": sum(not task.done() for task in self.tasks.values()),
            "streams": active_streams,
            "persisted_events": self.persisted_events,
            "last_persist_at": self.last_persist_at,
            "last_persist_error": self.last_persist_error,
            "retention_days": 7,
            "coverage": "ON_DEMAND_BOUNDED_CAPTURE_NOT_FULL_UNIVERSE_STREAMING",
            "execution_enabled": False,
        }


_manager = BinanceUsdmOrderFlowManager()


async def start_binance_usdm_order_flow_manager():
    await _manager.start()


async def stop_binance_usdm_order_flow_manager():
    await _manager.stop()


def get_binance_usdm_order_flow_manager():
    return _manager
