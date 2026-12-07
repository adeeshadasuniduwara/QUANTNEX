"""Liquidity, large-order, zone, absorption and scalp-setup analysis.

Pure functions over data that already comes from the validated Binance USDⓈ-M pipeline
(book snapshots, aggTrade flow, candles). Nothing here fabricates market values: when inputs
are missing or too small, the output says so instead of guessing.

Outputs are research labels, not trade recommendations. Order-book size is displayed
liquidity, not executed or confirmed institutional positions.
"""
from __future__ import annotations

import math
from statistics import median
from typing import Any, Iterable

TIERS = ("LOW", "MEDIUM", "HIGH", "EXTREME")
PROVENANCE = "Binance USDⓈ-M Futures validated order book + aggTrade; displayed liquidity, not executed orders"


def _f(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _levels(raw: Iterable[dict]) -> list[tuple[float, float]]:
    out = []
    for item in raw or []:
        price, qty = _f(item.get("price")), _f(item.get("quantity"))
        if price is not None and qty is not None and price > 0 and qty > 0:
            out.append((price, qty))
    return out


def heatmap_tiers(book: dict, depth: int = 200) -> dict:
    """Classify each displayed level as LOW/MEDIUM/HIGH/EXTREME relative to the book itself."""
    bids = _levels(book.get("bids"))[:depth]
    asks = _levels(book.get("asks"))[:depth]
    sizes = [q for _, q in bids + asks]
    if len(sizes) < 10:
        return {"status": "INSUFFICIENT_BOOK_DEPTH", "levels": [], "median_size": None}
    med = median(sizes)
    ordered = sorted(sizes)
    p90 = ordered[int(0.90 * (len(ordered) - 1))]
    p99 = ordered[int(0.99 * (len(ordered) - 1))]

    def tier(qty: float) -> str:
        if qty >= p99 and qty >= 3 * med:
            return "EXTREME"
        if qty >= p90:
            return "HIGH"
        if qty >= med:
            return "MEDIUM"
        return "LOW"

    levels = [{"side": "BUY", "price": p, "quantity": q, "tier": tier(q), "relative_size": round(q / med, 3)} for p, q in bids]
    levels += [{"side": "SELL", "price": p, "quantity": q, "tier": tier(q), "relative_size": round(q / med, 3)} for p, q in asks]
    return {"status": "OK", "median_size": med, "p90": p90, "p99": p99, "levels": levels}


def book_imbalance(book: dict, depth: int = 20) -> dict:
    bid_qty = sum(q for _, q in _levels(book.get("bids"))[:depth])
    ask_qty = sum(q for _, q in _levels(book.get("asks"))[:depth])
    total = bid_qty + ask_qty
    if total <= 0:
        return {"status": "NO_BOOK", "bid_qty": 0.0, "ask_qty": 0.0, "imbalance": None}
    return {"status": "OK", "bid_qty": bid_qty, "ask_qty": ask_qty,
            "imbalance": round((bid_qty - ask_qty) / total, 4)}


def largest_walls(book: dict, depth: int = 200) -> dict:
    bids = _levels(book.get("bids"))[:depth]
    asks = _levels(book.get("asks"))[:depth]
    best_bid = max(bids, key=lambda x: x[1]) if bids else None
    best_ask = max(asks, key=lambda x: x[1]) if asks else None
    fmt = lambda lv: {"price": lv[0], "quantity": lv[1]} if lv else None
    return {"largest_buy_wall": fmt(best_bid), "largest_sell_wall": fmt(best_ask)}


def large_order_events(prev_book: dict | None, curr_book: dict | None, recent_trades: list[dict] | None = None,
                       multiplier: float = 5.0, depth: int = 200) -> list[dict]:
    """Compare two consecutive validated snapshots and report large-order lifecycle events.

    PULLED_OR_CANCELLED means the level shrank without matching trades at that price in the window;
    it does not prove cancellation intent.
    """
    if not prev_book or not curr_book:
        return []
    prev = {("BUY", p): q for p, q in _levels(prev_book.get("bids"))[:depth]}
    prev.update({("SELL", p): q for p, q in _levels(prev_book.get("asks"))[:depth]})
    curr = {("BUY", p): q for p, q in _levels(curr_book.get("bids"))[:depth]}
    curr.update({("SELL", p): q for p, q in _levels(curr_book.get("asks"))[:depth]})
    sizes = list(prev.values()) + list(curr.values())
    if len(sizes) < 10:
        return []
    med = median(sizes)
    traded_prices = {round(_f(t.get("price")) or 0, 8) for t in (recent_trades or [])}
    events = []
    for key in set(prev) | set(curr):
        side, price = key
        before, after = prev.get(key, 0.0), curr.get(key, 0.0)
        large_before = before >= multiplier * med
        large_after = after >= multiplier * med
        base = {"side": side, "price": price, "relative_size": round(max(before, after) / med, 3), "size_before": before, "size_after": after}
        if not large_before and large_after:
            events.append({**base, "event": "NEW_LARGE_ORDER", "status": "ACTIVE"})
        elif large_before and after == 0:
            traded = round(price, 8) in traded_prices
            events.append({**base, "event": "LARGE_ORDER_REMOVED", "status": "REMOVED",
                           "explanation": "TRADED_AT_LEVEL" if traded else "PULLED_OR_CANCELLED"})
        elif large_before and 0 < after <= 0.5 * before:
            events.append({**base, "event": "LARGE_ORDER_REDUCED", "status": "REDUCED"})
    return events


def spoof_flags(event_history: list[dict], window: int = 6, min_repeats: int = 2) -> list[dict]:
    """Flag repeated large orders that appear and are pulled at the same price band without trades.

    Output is marked SUSPICIOUS_PATTERN, never confirmed manipulation.
    """
    counts: dict[tuple, int] = {}
    for ev in event_history[-window * 20:]:
        if ev.get("event") == "LARGE_ORDER_REMOVED" and ev.get("explanation") == "PULLED_OR_CANCELLED":
            key = (ev["side"], round(ev["price"], 2))
            counts[key] = counts.get(key, 0) + 1
    return [{"side": s, "price": p, "pulled_count": c, "label": "SUSPICIOUS_PATTERN (not confirmed manipulation)"}
            for (s, p), c in counts.items() if c >= min_repeats]


def equal_levels(candles: list[dict], tolerance_pct: float = 0.05, lookback: int = 80) -> dict:
    """Cluster swing highs/lows that sit within tolerance of each other (equal highs / equal lows)."""
    cs = candles[-lookback:]
    if len(cs) < 5:
        return {"equal_highs": [], "equal_lows": [], "status": "INSUFFICIENT_CANDLES"}
    highs, lows = [], []
    for i in range(1, len(cs) - 1):
        h, l = _f(cs[i].get("high")), _f(cs[i].get("low"))
        if h is None or l is None:
            continue
        if h > _f(cs[i - 1]["high"]) and h >= _f(cs[i + 1]["high"]):
            highs.append(h)
        if l < _f(cs[i - 1]["low"]) and l <= _f(cs[i + 1]["low"]):
            lows.append(l)

    def cluster(values):
        out = []
        for v in sorted(values):
            if out and abs(v - out[-1][-1]) / out[-1][-1] * 100 <= tolerance_pct:
                out[-1].append(v)
            else:
                out.append([v])
        return [{"price": round(sum(c) / len(c), 8), "touches": len(c)} for c in out if len(c) >= 2]

    return {"status": "OK", "equal_highs": cluster(highs), "equal_lows": cluster(lows)}


def previous_day_levels(candles: list[dict], now_utc_day: str) -> dict:
    """Previous UTC day high/low from candles (candle time in epoch seconds)."""
    from datetime import datetime, timezone
    days: dict[str, dict] = {}
    for c in candles:
        raw_time = c.get("time")
        h, l = _f(c.get("high")), _f(c.get("low"))
        if raw_time is None or h is None or l is None:
            continue
        try:
            if isinstance(raw_time, str):
                moment = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
            else:
                moment = datetime.fromtimestamp(float(raw_time), tz=timezone.utc)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        day = moment.astimezone(timezone.utc).strftime("%Y-%m-%d")
        d = days.setdefault(day, {"high": h, "low": l})
        d["high"], d["low"] = max(d["high"], h), min(d["low"], l)
    previous = sorted(k for k in days if k < now_utc_day)
    if not previous:
        return {"status": "NO_PREVIOUS_SESSION", "high": None, "low": None}
    day = days[previous[-1]]
    return {"status": "OK", "date_utc": previous[-1], "high": day["high"], "low": day["low"]}


def liquidity_sweeps(candles: list[dict], levels: list[dict], lookback: int = 3) -> list[dict]:
    """A sweep: a recent candle trades through a level, then closes back on the original side."""
    out = []
    recent = candles[-lookback:]
    for lv in levels:
        p, kind = lv["price"], lv["kind"]
        for c in recent:
            h, l, close = _f(c.get("high")), _f(c.get("low")), _f(c.get("close"))
            if None in (h, l, close):
                continue
            if kind == "SSL" and l < p < close:
                out.append({"kind": "SSL_SWEEP", "level": p, "sweep_low": l, "close": close})
            if kind == "BSL" and h > p > close:
                out.append({"kind": "BSL_SWEEP", "level": p, "sweep_high": h, "close": close})
    return out


def absorption(trades: list[dict], book: dict, window_ms: int, now_ms: int, price: float,
               ratio: float = 1.5, depth: int = 20) -> dict:
    """Aggressive flow absorbed by resting liquidity.

    BULLISH_ABSORPTION: aggressive sell volume is large, but bids near price are at least `ratio`
    times that volume and price did not fall below the window's starting print.
    """
    window = [t for t in trades if (_f(t.get("event_time_ms")) or 0) >= now_ms - window_ms]
    if len(window) < 5 or not price:
        return {"status": "INSUFFICIENT_TRADES", "signal": None}
    sell_aggr = sum(_f(t["quantity"]) or 0 for t in window if t.get("buyer_is_maker"))
    buy_aggr = sum(_f(t["quantity"]) or 0 for t in window if not t.get("buyer_is_maker"))
    first_px = _f(window[0]["price"])
    last_px = _f(window[-1]["price"])
    near = 0.002 * price
    bid_near = sum(q for p, q in _levels(book.get("bids"))[:depth] if price - p <= near)
    ask_near = sum(q for p, q in _levels(book.get("asks"))[:depth] if p - price <= near)
    signal = None
    if sell_aggr > 0 and bid_near >= ratio * sell_aggr and last_px is not None and first_px is not None and last_px >= first_px * 0.999:
        signal = "BULLISH_ABSORPTION"
    if buy_aggr > 0 and ask_near >= ratio * buy_aggr and last_px is not None and first_px is not None and last_px <= first_px * 1.001:
        signal = "BEARISH_ABSORPTION" if signal is None else signal
    return {"status": "OK", "signal": signal, "buy_aggressive": buy_aggr, "sell_aggressive": sell_aggr,
            "delta": buy_aggr - sell_aggr, "bid_near": bid_near, "ask_near": ask_near, "window_ms": window_ms}


def scalp_setup(candles: list[dict], zones: dict, absorb: dict, delta: float | None, price: float,
                proximity_pct: float = 0.3, min_rr: float = 1.5) -> dict:
    """Bullish or bearish scalp candidate. Requires at least 4 of 5 confirmations.

    Output is a research candidate with explicit invalidation; it is not an order instruction.
    """
    if not candles or not price:
        return {"status": "NO_SETUP", "reason": "NO_CANDLES"}
    last = candles[-1]
    open_, close = _f(last.get("open")), _f(last.get("close"))
    ssl = sorted([z for z in zones.get("ssl", [])], key=lambda z: -z["price"])
    bsl = sorted([z for z in zones.get("bsl", [])], key=lambda z: z["price"])
    results = []
    for side, zone_list, opposite, absorb_sig, delta_ok, candle_ok in (
        ("BUY", [z for z in ssl if z["price"] < price], [z for z in bsl if z["price"] > price],
         absorb.get("signal") == "BULLISH_ABSORPTION", delta is not None and delta > 0,
         open_ is not None and close is not None and close > open_),
        ("SELL", [z for z in bsl if z["price"] > price], [z for z in ssl if z["price"] < price],
         absorb.get("signal") == "BEARISH_ABSORPTION", delta is not None and delta < 0,
         open_ is not None and close is not None and close < open_),
    ):
        if not zone_list or not opposite:
            continue
        level = zone_list[0]
        distance_pct = abs(level["price"] - price) / price * 100
        sweeps = liquidity_sweeps(candles, [{"price": level["price"], "kind": "SSL" if side == "BUY" else "BSL"}])
        checks = {
            "NEAR_LIQUIDITY": distance_pct <= proximity_pct,
            "SWEEP_OR_REJECTION": bool(sweeps),
            "ABSORPTION": absorb_sig,
            "DELTA_CONFIRMS": delta_ok,
            "REVERSAL_CANDLE": candle_ok,
        }
        count = sum(1 for v in checks.values() if v)
        if count < 4:
            results.append({"side": side, "status": "NO_SETUP", "confirmations": count, "checks": checks})
            continue
        if side == "BUY":
            sweep_low = min(s["sweep_low"] for s in sweeps) if sweeps else level["price"]
            stop = sweep_low * 0.9995
            tp1 = opposite[0]["price"]
            risk = price - stop
            tps = [tp1, opposite[1]["price"] if len(opposite) > 1 else price + 2 * (price - stop), price + 3 * risk]
        else:
            sweep_high = max(s["sweep_high"] for s in sweeps) if sweeps else level["price"]
            stop = sweep_high * 1.0005
            tp1 = opposite[0]["price"]
            risk = stop - price
            tps = [tp1, opposite[1]["price"] if len(opposite) > 1 else price - 2 * (stop - price), price - 3 * risk]
        if risk <= 0:
            results.append({"side": side, "status": "NO_SETUP", "reason": "INVALID_RISK", "checks": checks})
            continue
        rr = abs(tp1 - price) / risk
        if rr < min_rr:
            results.append({"side": side, "status": "NO_SETUP", "reason": "RR_BELOW_MINIMUM", "rr": round(rr, 3), "checks": checks})
            continue
        results.append({
            "side": side, "status": "CANDIDATE", "confidence": round(count / 5, 2), "confirmations": count,
            "checks": checks, "entry_zone": [price * 0.9995, price * 1.0005],
            "stop_loss": round(stop, 8), "tp1": round(tps[0], 8), "tp2": round(tps[1], 8), "tp3": round(tps[2], 8),
            "risk_reward_tp1": round(rr, 3),
            "invalidation": ("close below " if side == "BUY" else "close above ") + f"{round(stop, 8)}",
            "label": "Research candidate only. Not a trade instruction.",
        })
    candidates = [r for r in results if r.get("status") == "CANDIDATE"]
    if candidates:
        return {"status": "CANDIDATE", "setups": candidates}
    return {"status": "NO_SETUP", "setups": [], "details": results}
