# QUANTNEX USDⓈ-M Futures Signal Engine

## Scope

- Independent Binance USDⓈ-M signal generation for active `TRADING` `PERPETUAL` contracts discovered from `/fapi/v1/exchangeInfo`, restricted to `underlyingType=COIN` and `quoteAsset` `USDT` or `USDC`.
- Uses fully closed, chronological, fresh Futures OHLCV candles from `/fapi/v1/klines` and the existing QUANTNEX VIEW candle-confluence catalogue.
- A candle candidate is not published as a signal until a separate USDⓈ-M Order Flow snapshot is ready and confirms the same direction.
- Signal symbols are namespaced with `.P` in the lifecycle ledger so Futures outcomes do not collide with Spot symbols.
- The lifecycle worker reconciles `.P` signals against Binance USDⓈ-M 1-minute candles, independently of Spot candle history.

## Live Order Flow qualification

- Signal requests lease a stream for any symbol already validated by the active USDⓈ-M exchange metadata adapter. The manager uses a bounded **five-stream LRU pool**; the least-recently-requested unleased stream is evicted to make room. This is on-demand symbol coverage, not simultaneous streaming of every Futures contract. Before eviction, the manager awaits outstanding persistence tasks and drains the full raw-event queue; if persistence still fails, it refuses eviction and preserves the in-memory events rather than silently discarding them.
- A stream must be `LIVE`, have a bridged REST depth snapshot and valid continuous `pu` chain, fresh depth no older than 5 seconds, and a fresh aggTrade observation no older than 15 seconds.
- Binance USDⓈ-M aggTrade `m=false` is aggressive buyer volume and `m=true` is aggressive seller volume. The gate validates the observed rolling 60-second buy/sell volume and delta ratio; this window is explicitly **not proven complete**.
- The L2 gate uses the current top-20 bid/ask quote depth and imbalance. It requires both aggressor delta and L2 imbalance to support the candle candidate's direction.
- The default MARKET gate is spread no wider than 10 bps and at least 5,000 quote units on each side. These are conservative inherited QUANTNEX guard rails, not USDⓈ-M calibrated performance parameters.
- MARKET entry uses the current best ask for BUY or best bid for SELL, rounded to the contract's `PRICE_FILTER.tickSize`. The signal also records the contract's order types, lot-size step/minimum and notional metadata; quantity validation remains unavailable until a quantity is selected.
- Cost screening uses an explicitly estimated 10 bps taker fee per side, 2.5 bps slippage per side, observed spread and a minimum TP1 reward-to-cost ratio of 1.25. These fee/slippage defaults are placeholders, not the user's actual fee tier or a fill guarantee.
- The signal expires after 60 seconds. A stale/missing stream, sequence gap, conflicting delta/book, poor spread/depth, invalid tick geometry or weak cost-adjusted TP1 returns **WAIT**.
- HTTP 403/418/429/451 surfaced by the Futures stream remains a provider error, not a successful WAIT scan.

## Explicit exclusions and limitations

- **COIN-M:** unsupported. No COIN-M exchange metadata, candle, order-flow or signal adapter is verified.
- **USDⓈ-M universe exclusions:** `INDEX` and `PREMARKET` underlying types, non-`USDT`/`USDC` quote assets (including `BTC`, `USD1`, `U`), non-`TRADING` statuses and non-`PERPETUAL` dated contracts are excluded. This prevents index and premarket products from entering the crypto signal engine; the filters are applied at discovery and rechecked at the entry gate.
- **CVD and full UTC-session delta:** not available in the current Futures stream snapshot. The engine uses a rolling observed 60-second aggressor-delta window and never labels it CVD or a complete session delta.
- **Funding/mark/index:** the live mark-price stream can provide a fresh mark/index/funding context snapshot. These fields are context only and do not independently create a directional vote.
- **Open interest:** a separate read-only REST adapter exists, but current OI/history is not integrated into Futures signal eligibility or scoring.
- **Liquidations:** the stream exposes sampled public `forceOrder` messages only, not total market liquidations.
- **LIMIT execution:** not implemented for USDⓈ-M. There is no validated resting-limit fill/partial-fill model, so a MARKET cost-gate failure returns WAIT instead of inventing a LIMIT price or promising a fill.
- No leverage selection, account access, API-key requirement, order placement, or auto-trading. Futures signals are monitor-only and execution remains disabled.
- The GitHub runner's latest live provider probe returned HTTP 451 for USDⓈ-M exchangeInfo. Deterministic fixtures validate the local logic, but live Futures stream readiness and market coverage remain unverified until a reachable public provider run succeeds.
- Candle confluence scores are rule-match rankings, not probabilities or verified win rates. No profitability claim is made without chronological, cost-adjusted out-of-sample and paper evidence.
