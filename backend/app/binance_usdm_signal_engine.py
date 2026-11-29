"""Independent USDⓈ-M Futures candle + live Order Flow signal engine.

Only fresh closed Futures candles, a current sequence-validated Futures L2
book, and observed aggTrade aggressor delta can qualify a live signal. CVD,
full-session delta, COIN-M and adaptive LIMIT execution are not claimed here.
The engine is read-only and never places orders.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from typing import Any

from .binance_usdm_market_data import (
    BinanceUsdMDataError,
    fetch_binance_usdm_candles,
)

INTERVAL_SECONDS = {
    "1m": 60, "5m": 300, "15m": 900,
    "30m": 1800, "1h": 3600, "4h": 14400,
}
DEFAULT_USDM_MAX_MARKET_SPREAD_BPS = 10.0
DEFAULT_USDM_MIN_SIDE_DEPTH_QUOTE = 5_000.0
DEFAULT_USDM_TAKER_FEE_BPS_PER_SIDE = 10.0
DEFAULT_USDM_SLIPPAGE_BPS_PER_SIDE = 2.5
DEFAULT_USDM_MIN_REWARD_TO_COST_RATIO = 1.25


class BinanceUsdMSignalError(RuntimeError):
    """Futures signal failure with provider HTTP status preserved when available."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _round_to_tick(value: float, tick_size: str, *, round_up: bool) -> float:
    try:
        price = Decimal(str(value))
        tick = Decimal(str(tick_size))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Futures price or tick size is invalid.") from None
    if not price.is_finite() or not tick.is_finite() or price <= 0 or tick <= 0:
        raise ValueError("Futures price and tick size must be finite and positive.")
    rounding = ROUND_CEILING if round_up else ROUND_FLOOR
    return float((price / tick).to_integral_value(rounding=rounding) * tick)


def evaluate_usdm_order_flow_confirmation(
    snapshot: dict[str, Any],
    symbol: str,
    side: str,
    *,
    max_trade_age_seconds: float = 15.0,
    max_depth_age_seconds: float = 5.0,
    max_spread_bps: float = DEFAULT_USDM_MAX_MARKET_SPREAD_BPS,
    min_side_depth_quote: float = DEFAULT_USDM_MIN_SIDE_DEPTH_QUOTE,
) -> dict[str, Any]:
    """Fail-closed Futures aggressor-delta + sequence-valid L2 confirmation.

    Binance aggTrade buyer-is-maker semantics are used only for aggressor-side
    inference. L2 depth is quoted book liquidity, not executed bid/ask volume.
    The rolling 60-second trade window is observed but not proven complete.
    """
    normalized = str(symbol or "").strip().upper()
    direction = str(side or "").strip().upper()

    def rejected(reason: str, status: str = "UNAVAILABLE", **details: Any) -> dict[str, Any]:
        return {
            "market_type": "BINANCE_USDM_FUTURES",
            "symbol": normalized,
            "side": direction,
            "accepted": False,
            "status": status,
            "reason": reason,
            "calibration": "UNWEIGHTED_DIRECTIONAL_GATE_NOT_WIN_PROBABILITY",
            "cvd_status": "UNAVAILABLE_NOT_RETAINED_BY_CURRENT_USDM_STREAM",
            **details,
        }

    if not normalized.isalnum() or not 5 <= len(normalized) <= 25 or direction not in {"BUY", "SELL"}:
        return rejected("A valid USDⓈ-M symbol and BUY/SELL direction are required.")
    limits = (max_trade_age_seconds, max_depth_age_seconds, max_spread_bps, min_side_depth_quote)
    if not all(_finite_number(value) is not None and float(value) > 0 for value in limits):
        return rejected("Futures Order Flow freshness and liquidity limits are invalid.")
    if not isinstance(snapshot, dict):
        return rejected("No USDⓈ-M Order Flow snapshot was supplied.")
    if snapshot.get("market_type") != "BINANCE_USDM_FUTURES" or str(snapshot.get("symbol") or "").upper() != normalized:
        return rejected("Order Flow market type or symbol does not match the Futures signal.")
    if snapshot.get("signal_ready") is not True or snapshot.get("status") != "LIVE":
        return rejected(
            str(snapshot.get("signal_not_ready_reason") or snapshot.get("last_error") or "Futures stream is not ready."),
            "NOT_READY",
            provider_status_code=snapshot.get("last_error_status_code"),
        )
    if snapshot.get("sequence_valid") is not True or snapshot.get("depth_ready") is not True:
        return rejected("Futures L2 snapshot bridge or pu sequence is not valid.", "NOT_READY")

    trade_age = _finite_number(snapshot.get("trade_age_seconds"))
    depth_age = _finite_number(snapshot.get("depth_age_seconds"))
    if trade_age is None or not 0 <= trade_age <= max_trade_age_seconds:
        return rejected("Futures aggTrade observation is stale or unavailable.", "STALE")
    if depth_age is None or not 0 <= depth_age <= max_depth_age_seconds:
        return rejected("Futures depth observation is stale or unavailable.", "STALE")

    flow = snapshot.get("trade_flow_60s")
    if not isinstance(flow, dict) or flow.get("coverage") != "OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE":
        return rejected("Futures aggTrade window provenance is missing or unsupported.")
    raw_trade_count = flow.get("trade_count")
    if isinstance(raw_trade_count, bool):
        return rejected("Futures aggTrade count must be a positive integer.")
    trade_count_number = _finite_number(raw_trade_count)
    if trade_count_number is None or trade_count_number < 1 or not trade_count_number.is_integer():
        return rejected("Futures aggTrade count must be a positive integer.")
    trade_count = int(trade_count_number)
    try:
        buy_volume = float(flow.get("buy_volume"))
        sell_volume = float(flow.get("sell_volume"))
        total_volume = float(flow.get("total_volume"))
        delta = float(flow.get("delta"))
        delta_ratio = float(flow.get("delta_ratio"))
    except (TypeError, ValueError, OverflowError):
        return rejected("Futures aggTrade window contains missing or non-numeric values.")
    if (
        trade_count <= 0
        or not all(math.isfinite(value) for value in (buy_volume, sell_volume, total_volume, delta, delta_ratio))
        or buy_volume < 0 or sell_volume < 0 or total_volume <= 0
        or abs((buy_volume + sell_volume) - total_volume) > max(1e-9, total_volume * 1e-8)
        or abs((buy_volume - sell_volume) - delta) > max(1e-9, total_volume * 1e-8)
        or not -1.0 <= delta_ratio <= 1.0
        or abs(delta_ratio - delta / total_volume) > 1e-6
    ):
        return rejected("Futures aggTrade delta failed volume, ratio or integrity validation.")

    raw_bids = snapshot.get("bids")
    raw_asks = snapshot.get("asks")
    if not isinstance(raw_bids, list) or not isinstance(raw_asks, list) or not raw_bids or not raw_asks:
        return rejected("Futures L2 book is missing bid or ask depth.")
    bids: list[tuple[float, float]] = []
    asks: list[tuple[float, float]] = []
    for rows, output in ((raw_bids[:20], bids), (raw_asks[:20], asks)):
        for row in rows:
            if not isinstance(row, dict):
                return rejected("Futures L2 level is malformed.")
            price = _finite_number(row.get("price"))
            quantity = _finite_number(row.get("quantity"))
            if price is None or quantity is None or price <= 0 or quantity <= 0:
                return rejected("Futures L2 level has invalid price or quantity.")
            output.append((price, quantity))
    if any(bids[index][0] <= bids[index + 1][0] for index in range(len(bids) - 1)):
        return rejected("Futures bid levels are not strictly descending.")
    if any(asks[index][0] >= asks[index + 1][0] for index in range(len(asks) - 1)):
        return rejected("Futures ask levels are not strictly ascending.")
    best_bid, best_ask = bids[0][0], asks[0][0]
    if best_bid >= best_ask:
        return rejected("Futures best bid/ask is crossed or locked.")
    mid = (best_bid + best_ask) / 2
    if not math.isfinite(mid) or mid <= 0:
        return rejected("Futures mid-price is invalid.")
    spread_bps = (best_ask - best_bid) / mid * 10_000
    bid_depth_quote = sum(price * quantity for price, quantity in bids)
    ask_depth_quote = sum(price * quantity for price, quantity in asks)
    total_depth_quote = bid_depth_quote + ask_depth_quote
    if not all(math.isfinite(value) and value > 0 for value in (spread_bps, bid_depth_quote, ask_depth_quote, total_depth_quote)):
        return rejected("Futures L2 quote depth or spread is invalid.")
    depth_imbalance = (bid_depth_quote - ask_depth_quote) / total_depth_quote
    if not math.isfinite(depth_imbalance) or not -1.0 <= depth_imbalance <= 1.0:
        return rejected("Futures L2 depth imbalance is invalid.")
    if spread_bps > max_spread_bps:
        return rejected(
            f"Futures spread {spread_bps:.3f} bps exceeds the {max_spread_bps:.3f} bps MARKET gate.",
            "COST_VETO",
            spread_bps=round(spread_bps, 4),
        )
    if min(bid_depth_quote, ask_depth_quote) < min_side_depth_quote:
        return rejected(
            "Futures top-20 quote depth is below the conservative MARKET liquidity floor.",
            "LIQUIDITY_VETO",
            bid_depth_quote=round(bid_depth_quote, 4),
            ask_depth_quote=round(ask_depth_quote, 4),
        )

    sign = 1.0 if direction == "BUY" else -1.0
    delta_supports = delta_ratio * sign > 0
    depth_supports = depth_imbalance * sign > 0
    if not delta_supports or not depth_supports:
        return rejected(
            "Futures aggressor delta and L2 depth do not both support the candle setup direction.",
            "CONTRADICTED",
            delta_ratio=round(delta_ratio, 6),
            depth_imbalance=round(depth_imbalance, 6),
            aggressor_delta_supports_direction=delta_supports,
            l2_depth_supports_direction=depth_supports,
        )

    mark = snapshot.get("mark_price")
    mark_context = None
    if isinstance(mark, dict):
        mark_price = _finite_number(mark.get("mark_price"))
        index_price = _finite_number(mark.get("index_price"))
        funding_rate = _finite_number(mark.get("funding_rate"))
        mark_age = _finite_number(snapshot.get("mark_price_age_seconds"))
        if (
            mark_price is not None and mark_price > 0
            and index_price is not None and index_price > 0
            and funding_rate is not None
            and mark_age is not None and 0 <= mark_age <= 5
        ):
            mark_context = {
                "mark_price": mark_price,
                "index_price": index_price,
                "mark_index_basis": mark_price - index_price,
                "funding_rate": funding_rate,
                "next_funding_time_ms": mark.get("next_funding_time_ms"),
                "age_seconds": mark_age,
                "provenance": "BINANCE_USDM_MARK_PRICE_WEBSOCKET",
            }

    return {
        "market_type": "BINANCE_USDM_FUTURES",
        "symbol": normalized,
        "side": direction,
        "accepted": True,
        "status": "AGGRESSOR_AND_L2_ALIGNED",
        "calibration": "UNWEIGHTED_DIRECTIONAL_GATE_NOT_WIN_PROBABILITY",
        "trade_flow_window_seconds": 60,
        "trade_count": trade_count,
        "buy_volume": buy_volume,
        "sell_volume": sell_volume,
        "delta": delta,
        "delta_ratio": delta_ratio,
        "delta_supports_direction": delta_supports,
        "depth_imbalance": depth_imbalance,
        "depth_supports_direction": depth_supports,
        "spread_bps": spread_bps,
        "bid_depth_quote": bid_depth_quote,
        "ask_depth_quote": ask_depth_quote,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "trade_age_seconds": trade_age,
        "depth_age_seconds": depth_age,
        "depth_sequence_validated": True,
        "trade_window_coverage": "OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE",
        "cvd_status": "UNAVAILABLE_NOT_RETAINED_BY_CURRENT_USDM_STREAM",
        "mark_price_context": mark_context,
        "liquidation_context": snapshot.get("liquidation_flow_60s"),
        "data_provenance": {
            "aggressor_delta": "BINANCE_USDM_AGGTRADE_BUYER_IS_MAKER",
            "depth": "BINANCE_USDM_DIFF_DEPTH_REST_SNAPSHOT_AND_PU_SEQUENCE",
            "bid_ask_semantics": "AGGRESSOR_SIDE_INFERRED_DELTA_NOT_CONSOLIDATED_QUOTED_BID_ASK_VOLUME",
            "candle_volume_used": False,
            "cvd": "UNAVAILABLE",
            "session_delta": "UNAVAILABLE_FULL_UTC_SESSION_COVERAGE_NOT_PROVEN",
            "liquidations": "OBSERVED_FORCE_ORDER_STREAM_SAMPLE_NOT_TOTAL_MARKET_LIQUIDATIONS",
        },
    }


def select_usdm_market_entry(
    candidate: dict[str, Any],
    flow_decision: dict[str, Any],
    symbol_info: dict[str, Any],
    *,
    taker_fee_bps_per_side: float = DEFAULT_USDM_TAKER_FEE_BPS_PER_SIDE,
    slippage_bps_per_side: float = DEFAULT_USDM_SLIPPAGE_BPS_PER_SIDE,
    min_reward_to_cost_ratio: float = DEFAULT_USDM_MIN_REWARD_TO_COST_RATIO,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Select a conservative marketable Futures entry or reject to WAIT.

    Futures LIMIT placement/fill modelling is intentionally not implemented.
    When the MARKET spread, depth, fee/slippage or geometry gates fail, the
    engine returns WAIT rather than labelling an unmodelled limit as executable.
    """
    def reject(reason: str, **details: Any):
        return None, {"accepted": False, "status": "WAIT", "rejection_reason": reason, **details}

    if not isinstance(candidate, dict) or not isinstance(flow_decision, dict) or flow_decision.get("accepted") is not True:
        return reject("A valid candle candidate and accepted Futures Order Flow decision are required.")
    if not isinstance(symbol_info, dict):
        return reject("USDⓈ-M exchange metadata is missing for this contract.")
    if (
        symbol_info.get("status") != "TRADING"
        or symbol_info.get("contract_type") != "PERPETUAL"
        or symbol_info.get("underlying_type") != "COIN"
    ):
        return reject("Only active crypto COIN-backed USDⓈ-M perpetuals are supported by this signal engine.")
    if symbol_info.get("quote_asset") not in {"USDT", "USDC"}:
        return reject("USDⓈ-M quote asset is not supported by the current USD-equivalent cost model.")
    raw_order_types = symbol_info.get("order_types")
    if not isinstance(raw_order_types, (list, tuple, set)):
        return reject("USDⓈ-M orderTypes metadata is missing or malformed.")
    order_types = {str(value).upper() for value in raw_order_types if str(value).strip()}
    if "MARKET" not in order_types:
        return reject("Binance exchange metadata does not advertise MARKET orders for this contract.")
    filters = symbol_info.get("filters")
    price_filter = filters.get("PRICE_FILTER") if isinstance(filters, dict) else None
    if not isinstance(price_filter, dict):
        return reject("USDⓈ-M PRICE_FILTER metadata is unavailable.")
    tick_size = str(price_filter.get("tickSize") or "")
    try:
        tick = Decimal(tick_size)
        min_price = Decimal(str(price_filter.get("minPrice", "0")))
        max_price = Decimal(str(price_filter.get("maxPrice", "0")))
    except (InvalidOperation, TypeError, ValueError):
        return reject("USDⓈ-M PRICE_FILTER values are invalid.")
    if (
        not tick.is_finite() or tick <= 0
        or not min_price.is_finite() or not max_price.is_finite()
        or min_price < 0 or max_price < 0
        or (max_price > 0 and max_price < min_price)
    ):
        return reject("USDⓈ-M PRICE_FILTER bounds or tick size are invalid.")

    side = str(candidate.get("side") or "").upper()
    if side not in {"BUY", "SELL"} or flow_decision.get("side") != side:
        return reject("Futures candle direction and Order Flow direction do not match.")
    quote = _finite_number(flow_decision.get("best_ask" if side == "BUY" else "best_bid"))
    stop = _finite_number(candidate.get("stop_loss"))
    targets = [_finite_number(candidate.get(f"tp{index}")) for index in (1, 2, 3)]
    fee_bps = _finite_number(taker_fee_bps_per_side)
    slippage_bps = _finite_number(slippage_bps_per_side)
    min_cost_ratio = _finite_number(min_reward_to_cost_ratio)
    spread_bps = _finite_number(flow_decision.get("spread_bps"))
    if (
        quote is None or quote <= 0 or stop is None or stop <= 0
        or any(value is None or value <= 0 for value in targets)
        or fee_bps is None or fee_bps < 0
        or slippage_bps is None or slippage_bps < 0
        or min_cost_ratio is None or min_cost_ratio <= 0
        or spread_bps is None or spread_bps < 0
    ):
        return reject("Futures entry, invalidation, targets or cost assumptions are invalid.")

    try:
        entry = _round_to_tick(quote, tick_size, round_up=side == "BUY")
        stop_price = _round_to_tick(stop, tick_size, round_up=side == "SELL")
        target_prices = [
            _round_to_tick(value, tick_size, round_up=side == "BUY")
            for value in targets
        ]
    except ValueError as exc:
        return reject(str(exc))
    if max_price > 0 and any(Decimal(str(value)) > max_price for value in [entry, stop_price, *target_prices]):
        return reject("Calculated Futures prices exceed PRICE_FILTER.maxPrice.")
    if any(Decimal(str(value)) < min_price for value in [entry, stop_price, *target_prices]):
        return reject("Calculated Futures prices are below PRICE_FILTER.minPrice.")
    if side == "BUY":
        geometry_valid = stop_price < entry < target_prices[0] < target_prices[1] < target_prices[2]
    else:
        geometry_valid = stop_price > entry > target_prices[0] > target_prices[1] > target_prices[2]
    if not geometry_valid:
        return reject("Current Futures quote invalidates the candle stop/target geometry; no MARKET entry is offered.")

    risk_bps = abs(entry - stop_price) / entry * 10_000
    reward_bps = [abs(target - entry) / entry * 10_000 for target in target_prices]
    round_trip_cost_bps = spread_bps + 2 * (fee_bps + slippage_bps)
    reward_cost_ratio = reward_bps[0] / max(round_trip_cost_bps, 0.01)
    net_rr = (reward_bps[0] - round_trip_cost_bps) / (risk_bps + round_trip_cost_bps)
    if not all(math.isfinite(value) for value in (risk_bps, *reward_bps, round_trip_cost_bps, reward_cost_ratio, net_rr)):
        return reject("Futures cost-adjusted reward/risk calculation is non-finite.")
    if reward_cost_ratio < min_cost_ratio or net_rr <= 0:
        return reject(
            "Expected Futures TP1 reward is too small after estimated spread, taker fees and slippage.",
            spread_bps=round(spread_bps, 4),
            estimated_round_trip_cost_bps=round(round_trip_cost_bps, 4),
            tp1_reward_to_cost_ratio=round(reward_cost_ratio, 4),
            net_reward_to_risk=round(net_rr, 4),
        )

    lot_filter = (filters.get("MARKET_LOT_SIZE") or filters.get("LOT_SIZE") or {}) if isinstance(filters, dict) else {}
    notional_filter = (filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}) if isinstance(filters, dict) else {}
    now = datetime.now(timezone.utc)
    selected = dict(candidate)
    selected.update({
        "entry_type": "MARKET",
        "entry": entry,
        "stop_loss": stop_price,
        "tp1": target_prices[0],
        "tp2": target_prices[1],
        "tp3": target_prices[2],
        "risk_distance": abs(entry - stop_price),
        "risk_reward": {
            "tp1_gross": reward_bps[0] / max(risk_bps, 0.01),
            "tp2_gross": reward_bps[1] / max(risk_bps, 0.01),
            "tp3_gross": reward_bps[2] / max(risk_bps, 0.01),
            "tp1_net_after_estimated_costs": net_rr,
        },
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(seconds=60)).isoformat(),
        "entry_reference_note": (
            "Current sequence-validated best ask/bid reference with estimated taker costs; "
            "not a guaranteed fill. QUANTNEX remains read-only and execution is disabled."
        ),
        "order_flow_evidence": flow_decision,
        "execution_quality": {
            "accepted": True,
            "market_type": "BINANCE_USDM_FUTURES",
            "entry_type": "MARKET",
            "quote_asset": symbol_info.get("quote_asset"),
            "base_asset_precision": symbol_info.get("base_asset_precision"),
            "quote_asset_precision": symbol_info.get("quote_asset_precision"),
            "quote_precision": symbol_info.get("quote_precision"),
            "spread_bps": round(spread_bps, 4),
            "bid_depth_quote": flow_decision.get("bid_depth_quote"),
            "ask_depth_quote": flow_decision.get("ask_depth_quote"),
            "estimated_taker_fee_bps_per_side": fee_bps,
            "estimated_slippage_bps_per_side": slippage_bps,
            "estimated_round_trip_cost_bps": round(round_trip_cost_bps, 4),
            "fee_assumption": "Conservative QUANTNEX placeholder; replace with the user's actual USDⓈ-M fee tier.",
            "tp1_reward_to_cost_ratio": round(reward_cost_ratio, 4),
            "net_reward_to_risk": round(net_rr, 4),
            "min_reward_to_cost_ratio": min_cost_ratio,
            "tick_size": tick_size,
            "step_size": str(lot_filter.get("stepSize") or ""),
            "min_quantity": str(lot_filter.get("minQty") or ""),
            "min_notional": str(notional_filter.get("notional") or notional_filter.get("minNotional") or ""),
            "quantity_validation_status": "NOT_CHECKED_NO_ORDER_QUANTITY_IN_SIGNAL",
            "order_types": sorted(order_types),
            "limit_execution": "NOT_IMPLEMENTED_NO_FILL_MODEL",
            "execution_enabled": False,
        },
    })
    return selected, {"accepted": True, "status": "MARKET_ENTRY_ACCEPTED", "entry_type": "MARKET"}


async def analyze_usdm_futures_signal(
    symbol: str, interval: str, min_score: int = 6,
) -> dict[str, Any]:
    """Analyze one active perpetual using closed candles and live Futures Order Flow."""
    normalized = str(symbol or "").strip().upper()
    if not normalized.isalnum() or not 1 <= len(normalized) <= 30:
        raise BinanceUsdMSignalError("Choose a valid Binance USDⓈ-M perpetual symbol.")
    if interval not in INTERVAL_SECONDS:
        raise BinanceUsdMSignalError("Choose a supported USDⓈ-M timeframe.")
    if not isinstance(min_score, int) or isinstance(min_score, bool) or not 4 <= min_score <= 20:
        raise BinanceUsdMSignalError("Confluence threshold must be between 4 and 20.")

    try:
        candles = await fetch_binance_usdm_candles(normalized, interval, 1000)
    except BinanceUsdMDataError as exc:
        raise BinanceUsdMSignalError(str(exc), status_code=exc.status_code) from exc
    if not isinstance(candles, list) or len(candles) < 210:
        raise BinanceUsdMSignalError(
            f"At least 210 fully closed {interval} USDⓈ-M candles are required; "
            f"received {len(candles) if isinstance(candles, list) else 0}."
        )

    # Re-validate chronology/OHLC at the signal boundary. Never silently sort
    # or repair malformed rows supplied by a provider adapter.
    previous = None
    parsed_times = []
    for row in candles:
        try:
            stamp = datetime.fromisoformat(str(row["time"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            stamp = stamp.astimezone(timezone.utc)
            values = [float(row[key]) for key in ("open", "high", "low", "close", "volume")]
            op, high, low, close, volume = values
            if (not all(math.isfinite(value) for value in values)
                    or min(op, high, low, close) <= 0 or volume < 0
                    or high < max(op, close, low) or low > min(op, close, high)):
                raise ValueError
            if previous is not None and stamp - previous != timedelta(seconds=INTERVAL_SECONDS[interval]):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise BinanceUsdMSignalError("Futures candles failed OHLC, timestamp or ordering validation.") from exc
        previous = stamp
        parsed_times.append(stamp)

    now = datetime.now(timezone.utc)
    if parsed_times[-1] > now + timedelta(seconds=2):
        raise BinanceUsdMSignalError("Latest Futures candle timestamp is in the future.")
    age = (now - parsed_times[-1]).total_seconds()
    stale_after = INTERVAL_SECONDS[interval] * 2 + 60
    if age > stale_after:
        raise BinanceUsdMSignalError(
            f"Latest closed Futures candle is stale ({int(age)}s old; limit {stale_after}s)."
        )

    from .quantnex_view_intelligence import analyze_candles, MarketDataError
    try:
        result = analyze_candles(candles, normalized, interval, min_score)
    except (MarketDataError, ValueError, KeyError, IndexError) as exc:
        raise BinanceUsdMSignalError(f"Futures confluence analysis failed closed: {exc}") from exc

    result["market_type"] = "BINANCE_USDM_FUTURES"
    result["provider"] = "Binance USDⓈ-M Futures"
    result["data_mode"] = "PUBLIC_READ_ONLY_CLOSED_CANDLES_AND_ORDER_FLOW"
    result["signal_engine"] = "QUANTNEX_USDM_CANDLE_ORDERFLOW_MARKET_V1"
    result["data_health"] = "FRESH"
    result["latest_candle_age_seconds"] = round(age, 2)
    result["score_note"] = (
        "USDⓈ-M candle-confluence ranking plus observed 60-second aggTrade delta and "
        "sequence-validated L2 confirmation; not a measured win probability. "
        "Futures CVD/session delta and adaptive LIMIT fills are not available in this engine."
    )
    result["execution_enabled"] = False
    result["order_flow_enabled"] = True
    result["display_symbol"] = normalized + ".P"

    candidate = result.get("signal")
    if not isinstance(candidate, dict):
        result["order_flow"] = {
            "status": "NOT_EVALUATED_NO_DIRECTIONAL_SETUP",
            "accepted": None,
            "market_type": "BINANCE_USDM_FUTURES",
            "cvd_status": "UNAVAILABLE_NOT_RETAINED_BY_CURRENT_USDM_STREAM",
            "reason": "No candle-confluence candidate exists; no Futures stream was started.",
        }
        return result

    try:
        from .binance_usdm_order_flow_manager import get_binance_usdm_order_flow_manager
        snapshot = await get_binance_usdm_order_flow_manager().get_signal_snapshot(
            normalized, wait_seconds=2.0
        )
        flow_decision = evaluate_usdm_order_flow_confirmation(
            snapshot, normalized, str(candidate.get("side") or "")
        )
    except Exception as exc:
        flow_decision = {
            "market_type": "BINANCE_USDM_FUTURES",
            "symbol": normalized,
            "accepted": False,
            "status": "UNAVAILABLE",
            "reason": f"Futures Order Flow capture failed: {type(exc).__name__}.",
            "cvd_status": "UNAVAILABLE_NOT_RETAINED_BY_CURRENT_USDM_STREAM",
        }
        snapshot = None

    result["order_flow"] = flow_decision
    provider_status_code = flow_decision.get("provider_status_code")
    if provider_status_code in {403, 418, 429, 451}:
        raise BinanceUsdMSignalError(
            f"Binance USDⓈ-M Order Flow provider returned HTTP {provider_status_code}; "
            "the Futures candidate was not evaluated as a market signal.",
            status_code=provider_status_code,
        )
    if flow_decision.get("accepted") is not True:
        reason = str(flow_decision.get("reason") or "Futures Order Flow did not qualify.")
        result["status"] = "WAIT"
        result["signal"] = None
        result["message"] = f"WAIT — USDⓈ-M Order Flow gate: {reason}"
        result["wait_reasons"] = [reason]
        result["execution_quality"] = {"accepted": False, "rejection_reason": reason}
        return result

    try:
        from .binance_usdm_market_data import get_binance_usdm_symbol_info
        metadata = await get_binance_usdm_symbol_info()
        symbol_info = metadata.get(normalized)
    except BinanceUsdMDataError as exc:
        raise BinanceUsdMSignalError(str(exc), status_code=exc.status_code) from exc
    if not isinstance(symbol_info, dict):
        reason = "Symbol is no longer present in active USDⓈ-M exchange metadata."
        result["status"] = "WAIT"
        result["signal"] = None
        result["message"] = f"WAIT — {reason}"
        result["wait_reasons"] = [reason]
        result["execution_quality"] = {"accepted": False, "rejection_reason": reason}
        return result

    selected, execution_decision = select_usdm_market_entry(candidate, flow_decision, symbol_info)
    result["execution_quality"] = execution_decision
    if selected is None:
        reason = str(execution_decision.get("rejection_reason") or "Futures MARKET entry was rejected.")
        result["status"] = "WAIT"
        result["signal"] = None
        result["message"] = f"WAIT — USDⓈ-M execution gate: {reason}"
        result["wait_reasons"] = [reason]
        return result

    selected["symbol"] = normalized + ".P"
    selected["display_symbol"] = normalized + ".P"
    selected["exchange_symbol"] = normalized
    selected["market_type"] = "BINANCE_USDM_FUTURES"
    selected["order_flow_evidence"] = flow_decision
    result["signal"] = selected
    result["status"] = "SIGNAL"
    result["message"] = "Futures candle setup, observed aggressor delta, sequence-valid L2 and estimated MARKET costs passed."
    return result
