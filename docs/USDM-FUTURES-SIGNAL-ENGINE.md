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


## Raw archive and causal replay — C36

- Each USDⓈ-M stream bootstrap now archives its REST depth snapshot before any buffered diff-depth event. Snapshot event time is the local receive time because Binance's REST snapshot has no exchange event timestamp; the original `lastUpdateId` is retained as the sequence anchor.
- Depth snapshot and diff event keys are scoped as `stream_session_id:update_id`. This is required because the shared raw-event table's unique key does not include `stream_session_id`; identical update IDs after reconnect must not collapse into one stored row.
- The recorder validates snapshot source, receive-time semantics, non-empty/non-crossed sides, sequence metadata, and session-scoped identity. It accepts explicit `REST_GAP_BACKFILL` provenance for aggregate trades only; no automatic Futures backfill collector is claimed by this phase.
- `backend/app/binance_usdm_order_flow_replay.py` replays one symbol in receive-time order. It de-duplicates symbol-global aggTrade IDs across stream sessions, flags conflicting duplicate IDs, computes aggressor-side delta/CVD from the buyer-is-maker flag, and can recover a trade-ID gap only when explicit contiguous REST gap-backfill events are present.
- UTC session delta is exposed as complete only when the caller supplies the UTC session date and first aggTrade ID and the replay remains contiguous through that date. A stream-seeded CVD is scoped only since the first retained trade; after UTC rollover, the next session remains incomplete without a new anchor.
- L2 replay requires a same-session REST snapshot, a first diff that bridges that snapshot, and a continuous Futures `pu` chain. A gap, crossed book, conflicting duplicate or interleaved stream-session history invalidates depth metrics until a new session snapshot is bridged.
- Replay outputs are research diagnostics only (`signal_eligibility=NOT_EVALUATED_REPLAY_ONLY`). They do not feed the live Futures gate in this phase. The live gate still uses its bounded observed 60-second delta plus sequence-valid L2; it does not claim Futures CVD or full-session delta.
- OHLCV candle volume is never used as aggressor-side volume. L2 is quoted liquidity, not executed bid/ask volume. No order placement or live trading is added.


## C37 — live aggTrade continuity and UTC session prefix

The live stream now owns an `AggTradeCvdState` that survives WebSocket reconnects within the manager's stream instance. Binance USDⓈ-M public `/fapi/v1/aggTrades` is used for bounded recovery only:

- Inclusive `fromId` paging; page size at most 1,000, total recovery at most 5,000 IDs/five pages.
- A shared per-event-loop one-request-per-second throttle plus a shared provider cooldown across all active Futures streams. HTTP 418/429/403/451 blocks subsequent backfill requests until the supplied `Retry-After` deadline expires (or 60 seconds when absent); status and `X-MBX-USED-WEIGHT-1M` remain visible, and there is no immediate retry or host rotation.
- A UTC-midnight anchor query uses `startTime` only. The first returned ID is an anchor, not proof of complete session delta. Live session delta is populated only when the full anchor-to-stream-head prefix fits the 1,000-trade bootstrap cap and every trade ID and UTC date validates.
- A trade-ID gap requests the missing range and applies it together with the observed successor. Recovered events are tagged `REST_GAP_BACKFILL` and archived under the active stream session.
- While a gap or out-of-order ID remains unresolved, the 60-second flow coverage changes from the ordinary observed-window label to an explicit incomplete state. The existing Futures signal gate rejects that state.

The rolling 60-second delta remains an observed stream window, not a proven complete historical window. CVD/session delta are not independent confluence votes and are not used to relax the candle or MARKET cost gates. A session prefix larger than 1,000 trades remains incomplete; an ID gap larger than 5,000 cannot be recovered by this collector. HTTP 451 from the GitHub runner remains a live provider blocker. No COIN-M, LIMIT-fill model, OI integration, live orders or profitability claim is added.
