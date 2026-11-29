import asyncio
from collections import deque
import pytest
import time
from app.binance_usdm_order_flow_manager import BinanceUsdmOrderFlowManager
from app.binance_usdm_order_flow_stream import UsdmStreamError

class FakeStream:
    def __init__(self):
        self.capture_events=deque()

def test_usdm_manager_enforces_bounded_unique_capture_symbols():
    with pytest.raises(ValueError):
        BinanceUsdmOrderFlowManager(symbols=["BTCUSDT","ETHUSDT","BNBUSDT","SOLUSDT","XRPUSDT","ADAUSDT"])
    manager=BinanceUsdmOrderFlowManager(symbols=["BTCUSDT","ETHUSDT"])
    with pytest.raises(UsdmStreamError):
        manager.get_snapshot("SOLUSDT")

def test_usdm_manager_batches_raw_event_persistence(monkeypatch):
    async def run():
        manager=BinanceUsdmOrderFlowManager(symbols=["BTCUSDT"])
        stream=FakeStream()
        manager.streams["BTCUSDT"]=stream
        real_monotonic=time.monotonic()
        manager._last_flush["BTCUSDT"]=real_monotonic
        monkeypatch.setattr("app.binance_usdm_order_flow_manager.time.monotonic",lambda:real_monotonic+0.1)
        persisted=[]
        monkeypatch.setattr(manager,"_persist",lambda batch:persisted.extend(batch) or {"stored":len(batch)})
        stream.capture_events.append({"event_key":"small"})
        await manager._on_update("BTCUSDT",{"status":"LIVE"})
        assert not persisted
        for index in range(64):
            stream.capture_events.append({"event_key":str(index)})
        await manager._on_update("BTCUSDT",{"status":"LIVE"})
        await asyncio.gather(*list(manager._persist_tasks))
        await asyncio.sleep(0)
        assert len(persisted)==65
        assert manager.persisted_events==65
    asyncio.run(run())

def test_usdm_manager_sync_persistence_uses_recorder_and_closes_session(monkeypatch):
    class FakeDB:
        closed=False
        def close(self): self.closed=True
    db=FakeDB()
    manager=BinanceUsdmOrderFlowManager(symbols=["BTCUSDT"])
    monkeypatch.setattr("app.binance_usdm_order_flow_manager.SessionLocal",lambda:db)
    monkeypatch.setattr("app.binance_usdm_order_flow_manager.record_usdm_market_events",
        lambda active,events:{"stored":len(events),"duplicates":0})
    assert manager._persist([{"event_key":"1"}])["stored"]==1
    assert db.closed is True


class ReadyStream:
    def __init__(self, symbol):
        self.symbol = symbol
        self.capture_events = deque()
        self.status = "STOPPED"

    def snapshot(self):
        return {
            "market_type": "BINANCE_USDM_FUTURES",
            "symbol": self.symbol,
            "status": self.status,
            "sequence_valid": self.status == "LIVE",
            "depth_ready": self.status == "LIVE",
            "trade_age_seconds": 1.0,
            "depth_age_seconds": 0.5,
            "trade_flow_60s": {
                "trade_count": 10, "buy_volume": 6.0, "sell_volume": 4.0,
                "total_volume": 10.0, "delta": 2.0,
                "delta_ratio": 0.2,
                "coverage": "OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE",
            },
        }

    async def run(self, _client, stop_event, on_update=None):
        self.status = "LIVE"
        if on_update:
            await on_update(self.snapshot())
        await stop_event.wait()
        self.status = "STOPPED"
        if on_update:
            await on_update(self.snapshot())


def test_usdm_manager_leases_any_symbol_through_bounded_lru_pool(monkeypatch):
    async def run():
        manager = BinanceUsdmOrderFlowManager(
            symbols=["BTCUSDT", "ETHUSDT"],
            max_streams=2,
            stream_factory=ReadyStream,
        )
        monkeypatch.setattr(manager, "_persist", lambda _batch: {"stored": 0})
        await manager.start()
        assert set(manager.status()["active_symbols"]) == {"BTCUSDT", "ETHUSDT"}

        result = await manager.get_signal_snapshot("SOLUSDT", wait_seconds=0.2)
        assert result["signal_ready"] is True
        assert result["symbol"] == "SOLUSDT"
        assert result["manager"]["active_streams"] == 2
        assert result["manager"]["max_streams"] == 2
        assert result["manager"]["eviction_policy"] == "LEAST_RECENTLY_REQUESTED_UNLEASED"
        assert "SOLUSDT" in manager.status()["active_symbols"]
        assert "BTCUSDT" not in manager.status()["active_symbols"]
        await manager.stop()

    asyncio.run(run())


def test_usdm_lru_eviction_persists_entire_backlog_before_discarding_stream(monkeypatch):
    async def run():
        manager = BinanceUsdmOrderFlowManager(
            symbols=["BTCUSDT", "ETHUSDT"],
            max_streams=2,
            stream_factory=ReadyStream,
        )
        persisted = []
        monkeypatch.setattr(
            manager,
            "_persist",
            lambda batch: persisted.extend(batch) or {"stored": len(batch)},
        )
        await manager.start()
        stream = manager.streams["BTCUSDT"]
        stream.capture_events.extend({"event_key": str(index)} for index in range(300))

        result = await manager.get_signal_snapshot("SOLUSDT", wait_seconds=0.2)

        assert result["signal_ready"] is True
        assert "BTCUSDT" not in manager.streams
        assert "SOLUSDT" in manager.streams
        assert len(persisted) == 300
        assert {event["event_key"] for event in persisted} == {
            str(index) for index in range(300)
        }
        assert manager.persisted_events == 300
        await manager.stop()

    asyncio.run(run())


def test_usdm_lru_eviction_keeps_stream_and_events_when_persistence_fails(monkeypatch):
    async def run():
        manager = BinanceUsdmOrderFlowManager(
            symbols=["BTCUSDT", "ETHUSDT"],
            max_streams=2,
            stream_factory=ReadyStream,
        )
        await manager.start()
        stream = manager.streams["BTCUSDT"]
        stream.capture_events.append({"event_key": "must-not-be-lost"})

        def fail_persist(_batch):
            raise RuntimeError("database temporarily unavailable")

        monkeypatch.setattr(manager, "_persist", fail_persist)
        with pytest.raises(UsdmStreamError, match="raw events remain unpersisted"):
            await manager.get_signal_snapshot("SOLUSDT", wait_seconds=0.2)

        assert manager.streams["BTCUSDT"] is stream
        assert list(stream.capture_events) == [{"event_key": "must-not-be-lost"}]
        assert "SOLUSDT" not in manager.streams

        monkeypatch.setattr(manager, "_persist", lambda batch: {"stored": len(batch)})
        # The completed stream can be safely drained and replaced on retry.
        retried = await manager.get_signal_snapshot("BTCUSDT", wait_seconds=0.2)
        assert retried["signal_ready"] is True
        assert list(stream.capture_events) == []
        await manager.stop()

    asyncio.run(run())
