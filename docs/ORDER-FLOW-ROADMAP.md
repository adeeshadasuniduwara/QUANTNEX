# QUANTNEX Advanced Order-Flow Roadmap

## Current verified boundary

- **Binance Spot:** the authoritative `/api/v3/exchangeInfo` universe supplies every currently eligible active Spot symbol (not a static BTC/ETH/SOL list). The Spot engine uses closed multi-timeframe candles, the existing SMC/market-structure rules, a transparent method-evidence registry, adaptive analytical MARKET/LIMIT selection, symbol-specific filters and cost/liquidity gates. A Spot SELL is an analytical Spot sale, not a Futures short.
- **Binance USDⓈ-M Futures:** a separate engine is now merged. It dynamically discovers active `TRADING` `PERPETUAL` contracts from `/fapi/v1/exchangeInfo` and evaluates fresh closed Futures candles. It is candle-only and monitor-only: no Spot order-flow substitution, no funding/open-interest/liquidation integration, no adaptive MARKET/LIMIT execution contract, no order placement and no COIN-M support.
- **Binance COIN-M Futures:** unsupported. No COIN-M exchange metadata, candle, order-flow or signal adapter is verified.
- Spot live Order Flow uses Binance aggregate-trade buyer-is-maker semantics for inferred aggressor delta and a sequence-validated diff-depth book. CVD is bounded to the current stream seed; full UTC-session delta is only reported when session-start trade-ID coverage is proven. This is venue-specific observed flow, not consolidated quoted bid/ask volume.
- PR #272 adds bounded minute-aligned Spot feature capture and causal absorption/exhaustion context. The exact closed-M1 candle must be paired with a fresh persisted snapshot from the same UTC minute; if that observation is absent, stale or misaligned, the pattern gate is explicitly unavailable rather than guessed. This is not a raw tick archive or full historical footprint replay.
- A successful smoke scan or WAIT result does not establish profitability. Signal quality remains unproven until realistic chronological out-of-sample and paper evidence is accumulated.

Order-flow is measured evidence, not a promise of higher win rate. All calculations must be causal, time-stamped, source-attributed and fail closed when data is malformed, incomplete or stale.

## Phase A — deterministic Spot order-flow analytics (merged PR #168)

Implemented in `backend/app/order_flow.py`:

- Binance Spot aggregate-trade aggressor-side inference using buyer-is-maker semantics (`m=False` aggressive buyer; `m=True` aggressive seller).
- De-duplication by aggregate-trade ID, chronological ordering, future-time rejection and configurable latest-trade freshness.
- Base-volume delta, signed quote-volume delta and recent-response-window cumulative delta.
- Price-bucket footprint summaries and configurable buy/sell imbalance ratio.
- Validated L2 snapshot metrics: best bid/ask, spread bps, depth imbalance, microprice and displacement.
- Explicit provenance: aggressor-side inferred trade delta is not consolidated quoted bid/ask volume; OHLCV candle volume is never used as a substitute.

PR [#168](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/168) merged to main after Python 3.12, Python 3.14, backend and web checks passed.

## Phase B1 — read-only REST collector (merged PR #169)

Implemented in `backend/app/binance_order_flow_feed.py`:

- Fetches Binance Spot public `aggTrades` and `depth` endpoints with no API key.
- Requires the caller to supply the symbol's current exchange `PRICE_FILTER.tickSize`; does not infer tick size from candles.
- Validates symbol syntax, request limits, latest trade freshness and order-book shape.
- Preserves `lastUpdateId`, but marks the depth as an independent REST snapshot (`depth_is_continuous=false`). A snapshot update ID alone does not establish a continuous sequence.
- Includes mocked HTTP tests for observed aggressor delta, provenance, invalid symbols and stale trades.

PR [#169](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/169) merged as `6a380e4c257d48e1188aeb3557e12581cb0a4b49`. All four PR checks passed. Post-merge Backend/Web checks were subsequently blocked by eight pre-existing signal-lifecycle tests, not by this collector; those lifecycle failures were traced and fixed in PR #186.

## Phase B2 — session coverage and dynamic universe smoke rotation (merged PR #187)

Merged to `main` as `3666519818fb20ded9c1be9259c7e004e8f06dda`. PR CI passed (303 tests on Python 3.12 and 3.14 plus Web checks); post-merge CI also passed (303 tests on Python 3.12 and 3.14 plus Web checks).

### Order-flow correctness changes

- Query the first aggregate-trade ID at the current UTC session start.
- Report `session_delta` only when the recent trade response begins at that first session trade ID and contains every sequential aggregate-trade ID through the latest trade.
- If the last-1000 trade window starts mid-session or contains an ID gap, return `session_delta=null`, expose only `session_delta_sample`, and set `session_delta_coverage_complete=false`.
- Rename the short-window accumulator to `window_cumulative_delta`. Persistent CVD remains explicitly unavailable (`cvd_value=null`) until a continuous/reconnect-safe trade state exists.
- Preserve the distinction between observed aggressor-side trade flow and quoted bid/ask liquidity.

### Dynamic Spot universe smoke coverage

- Remove the legacy `CRYPTO_SYMBOLS` fast-path from `is_binance_spot_symbol`; every pair must be present in the current cached Binance Spot `exchangeInfo` universe.
- Replace the workflow's fixed BTC/ETH/SOL smoke list with a deterministic rotating sample of 20 dynamically discovered eligible Spot pairs.
- The sample rotates daily, is rate-conscious and sequential, and reports that it is only a smoke subset—not a full-universe scan.
- Explicit user-selected symbols still validate against the full dynamic universe; XAUUSD remains a separate feed path.

### Limitations

- This is not yet wired into `build_signal` as a live confluence/veto input.
- REST depth remains a one-time snapshot, not a sequence-validated local book.
- The latest 1000 aggregate trades are a bounded response window; window delta is not session delta or persistent CVD unless full session ID coverage is proven.
- No persistent cache, WebSocket reconnect/backoff, historical order-flow replay, or all-symbol continuous scanner yet.


## Phase B2.1 — public REST endpoint failover (merged PR #188)

Branch: `fix/binance-public-data-endpoint-failover`.

A scheduled live smoke run failed at Binance Spot `exchangeInfo` discovery before any pair was scanned. The implementation adds a shared public-only REST helper that prefers `data-api.binance.vision`, then falls back to official Binance REST hosts. It retries transport/invalid-JSON/server/408/425 failures, but stops on 403/451 WAF or geo restrictions, 418/429 rate limits and ordinary client validation errors. The helper is restricted to HTTPS origins and public `/api/v3` routes, caps each host attempt at 3.5 seconds (1.5-second connect timeout), limits concurrency per event loop, and records the successful source host and remembers the last successful host per event loop. It is wired into symbol discovery, execution context, candle/history requests and order-flow REST reads. Mocked host-failover tests passed on PR #188 head `e2114a0076875646707188f8d6c5882030e7f4df`: 314 backend tests on Python 3.12 and 3.14 plus Web checks. PR #188 merged to main as `a8fc002b214a037fd4e1ba63e9c68223444684b1`. The latest scheduled Live Crypto Signal Smoke run observed in this audit was successful on 2026-11-17 09:12:45 UTC; it scans a rotating sample, not every eligible pair.

## Phase B3 — continuous ingestion (next)

Use Binance's public market-data WebSocket host `data-stream.binance.vision` for Spot AggTrade and diff-depth streams; User Data Streams are not available on that host. Bridge each depth stream to a REST snapshot and invalidate/resync on any update-ID gap. Plan for 24-hour connection expiry/serverShutdown, 20-second ping frames (reply with pong within 60 seconds), a 1,024-stream connection cap, five incoming messages per second, and 300 connection attempts per five minutes. Use combined streams and bounded/on-demand subscriptions rather than blindly subscribing every eligible pair.

- Add bounded per-symbol rolling trade state with aggregate-trade ID tracking, deduplication, REST backfill and reconnect recovery.
- Add WebSocket depth snapshot bridging using Binance's documented update-ID sequence procedure; invalidate and resync immediately on any gap.
- Persist or safely reconstruct UTC-session delta and cumulative delta; expose explicit data-quality states for gaps, resets, reconnects and stale data.
- Respect request weights, stream connection limits, subscription limits and backpressure. Avoid a per-symbol request storm.

## Phase C — order-flow-aware entry engine

- Integrate order-flow as a separately visible evidence component, with positive, negative and unavailable states.
- Hard-veto stale trade data, invalid/crossed books, wide spreads, inadequate liquidity and sequence gaps.
- Explain window delta, full-session delta only when complete, footprint imbalance, depth imbalance, spread and microprice evidence in each eligible signal.
- Keep MARKET/LIMIT selection grounded in current execution data. Order-flow score must not override execution or risk vetoes.
- Until historical trade/order-book replay exists, keep candle-only walk-forward results clearly labeled as a baseline, not as evidence for the combined order-flow model.

## Phase D — derivatives and advanced methods

Only after Spot order-flow is stable:

- Verify USDⓈ-M and COIN-M metadata, trades, depth, funding, open interest and liquidation-feed availability independently.
- Build separate market-type adapters and tests; never mix Spot and Futures semantics.
- Add absorption/exhaustion only when synchronized trade flow and book updates support a defensible definition; label proxies explicitly.
- Add VWAP/anchored VWAP, volume profile, session profiles, supply/demand, breaker/mitigation, liquidity sweeps, Fibonacci and regime/momentum/mean-reversion/breakout methods only with causal definitions, fixtures and measurable incremental value.

## Validation and safety

- Deterministic fixtures must prove correct calculations and qualifying long/short replay signals.
- Negative fixtures must cover stale data, missing trade IDs, false sweeps, wide spreads, low liquidity, reconnects and depth sequence gaps.
- Replay must include realistic fees, spread, slippage, latency, partial/unfilled LIMIT behavior and chronological out-of-sample splits.
- Compare baseline, each method and combinations using sample size, trade count, win rate, expectancy, profit factor, max drawdown and cost sensitivity. Higher win rate alone is not success.
- Never invent data, force live signals, place real orders or enable live-money execution. Public feeds remain read-only; paper mode only.
- Binance Spot and USDⓈ-M Futures have separate verified candle signal paths; only Spot has the live sequence-validated Order Flow gate. COIN-M and full historical tick/depth replay remain unsupported/unverified.


## Capability matrix (verified current state)

| Capability | Binance Spot | USDⓈ-M Futures | COIN-M Futures | XAUUSD feed |
|---|---|---|---|---|
| Dynamic symbol/instrument metadata | Yes: `/api/v3/exchangeInfo`; active Spot permission/status, orderTypes, asset precision and full symbol filters | Yes: `/fapi/v1/exchangeInfo`; active `TRADING` `PERPETUAL` contracts only; metadata retains quote/margin assets, precision and filters | Not wired | MT5/Twelve Data configuration, not Binance metadata |
| OHLCV signal candles | Yes; public klines with closed-candle freshness checks | Yes; public Futures klines, strictly closed/chronological/fresh; separate candle-confluence engine | Not wired | MT5 or Twelve Data |
| Adaptive MARKET/LIMIT decision | Yes; analytical choice only, with spread/depth/ATR/zone gates plus orderTypes and validated exchange filters; quantity still not calculated | No; emits a last-closed-candle reference only, not an adaptive order instruction | Not wired | Reference price only; Binance execution not applicable |
| Aggressor-side trade delta | Yes; recent `aggTrades`, buyer-is-maker semantics | Not wired; Spot trades are never substituted | Not wired | Not available from current Gold candle/quote adapters |
| UTC session delta | Only when the current response begins at the UTC session's first aggregate-trade ID and every subsequent ID is contiguous; otherwise unavailable/sample only | Not wired | Not wired | Not available |
| Persistent CVD | In-memory stream-seeded CVD is available from the bounded bootstrap; scope is only since the seed. Minute feature snapshots are retained for monitored symbols, but reconnect-safe persistent/full-session CVD is not claimed | Not wired | Not wired | Not available |
| Observed trade volume profile (POC/VAH/VAL) | Yes: tick-bucketed base-quantity profile over the latest bounded aggTrade input window; not full-session or historical | Not wired | Not wired | Not available |
| Footprint buckets / imbalance | Recent-window price buckets from observed aggTrades; minute recorder stores a bounded top-bucket sample for selected symbols | Not wired | Not wired | Not available |
| Order-book depth | Sequence-validated Spot WebSocket stream is required by the live gate; manager owns at most eight active symbol streams. Auto scanner rotates across the dynamic pair universe; minute capture watches at most eight configured symbols, not every pair simultaneously | Not wired | Not wired | Not available |
| Funding / open interest / liquidations | Not applicable to Spot | Not wired | Not wired | Not available |
| Historical trade/depth replay | Seven-day bounded minute feature snapshots are stored for monitored symbols; raw tick/depth replay and full order-flow walk-forward/ablation are not yet verified | Not wired | Not wired | Not available |
| Exchange order constraints | PRICE_FILTER, LOT_SIZE, MARKET_LOT_SIZE (including disabled sub-rules), NOTIONAL/MIN_NOTIONAL and orderTypes preserved; quantity itself is not validated because no size is emitted | Metadata filters/precision are retained, but the candle-only signal engine does not calculate quantity or validate an executable order | Not wired | Not applicable |

The supported crypto signal markets are Binance Spot and USDⓈ-M perpetual Futures through separate adapters and decision paths. Spot SELL is not a Futures short; USDⓈ-M BUY/SELL is evaluated only inside its Futures candle engine. Spot order flow does not claim consolidated quoted bid/ask volume: it infers aggressor side from Binance aggregate trades. The live Spot gate requires a sequence-validated WebSocket depth bridge; a REST snapshot timestamp alone is not sufficient.

## Phase C0 — order-flow-aware live signal gate (merged PR #189)

Branch: `feat/orderflow-aware-signal-gate`. PR [#189](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/189) merged to `main` as `c94aa41e72121500656aac584ad8b4406b887ad6`. PR and post-merge Backend CI passed 319 tests on Python 3.12 and 319 tests on Python 3.14; schema/test and web-check jobs passed. The optional Telegram announce workflow failed because the configured chat target is invalid/self-directed; it does not affect signal code or CI tests.

- Add a deterministic order-flow evaluator that uses two non-duplicated observations: recent aggressor `delta_ratio` and L2 quote-notional depth imbalance. Microprice is included in the report but is not counted as a third independent vote because it is derived from top-of-book quantities.
- A live Binance Spot candidate is eligible only when order-flow data is present, provenance confirms no candle-volume substitution, trade data is fresh, the L2 snapshot's local receive age is at most five seconds, and directional support count exceeds conflict count with at least one supporting observation.
- CONTRADICTED, MIXED, NEUTRAL, malformed, stale or unavailable order-flow data produces WAIT; no threshold is relaxed to manufacture signals.
- Include compact per-signal evidence: trade count/age, buy/sell volumes, delta and delta ratio, window-delta scope, UTC session-delta value/coverage, explicit persistent-CVD unavailable status, L2 spread/depth imbalance/microprice, footprint bucket summary, source hosts and depth snapshot continuity state.
- Historical candle-only walk-forward remains a baseline and explicitly reports order flow unavailable. Deterministic fixtures can inject order-flow snapshots to prove long/short pipeline behavior, but they are not historical-market performance evidence.
- This gate is a transparent sign-confluence rule, not a calibrated probability or proven win-rate improvement. Its incremental value must be measured later against candle-only baseline and ablation variants.

## Phase C1 — deterministic Spot order-flow stream state (merged PR #191)

PR [#191](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/191) merged to `main` as `1f953140f18af5555abf4ed7d008789824a96bd2`. PR and post-merge CI passed 332 tests on Python 3.12 and 332 tests on Python 3.14; schema/test and web-check jobs passed. The optional Telegram announce workflow failed due the invalid/self-directed chat target, unrelated to application code.

Implemented in `backend/app/binance_order_flow_state.py`:
- `AggTradeCvdState`: UTC-session seed, Decimal aggressor delta and quote delta, duplicate/out-of-order handling, aggregate-trade ID gap invalidation, paged backfill recovery, and explicit CVD/session completeness.
- UTC rollover preserves CVD's `SINCE_STATE_SEED` scope but marks the new session delta incomplete. Backfill spanning midnight cannot incorrectly restore new-session completeness.
- `BinanceSpotDepthBook`: REST snapshot loading, buffered diff bridge, zero-quantity deletion, update-ID gap detection, crossed/locked-book rejection, and clearing levels on invalidation.
- Thirteen deterministic tests cover hand-computed delta/CVD, duplicates, ID gaps, partial/full backfill, UTC rollover, depth snapshot bridge, deletes, sequence gaps, resync and malformed/crossed books.

Limitations: these are pure state machines only. No WebSocket client, reconnect/backoff, REST backfill network loop, persistent storage or live signal integration is included. The live signal gate remains REST-snapshot based; do not describe persistent CVD or continuous sequence-validated L2 as live-enabled yet.

## Live Binance public-data verification — 2026-11-17 08:39 UTC

A read-only Binance connector check succeeded independently of GitHub Actions:
- Spot exchangeInfo returned 3,703 symbols. Applying status == TRADING, isSpotTradingAllowed == true and Spot permission-set eligibility yielded 1,373 active Spot pairs; 2,330 returned symbols were in BREAK status.
- All 1,373 eligible pairs contained PRICE_FILTER, LOT_SIZE, MARKET_LOT_SIZE and NOTIONAL; none required the legacy MIN_NOTIONAL filter because NOTIONAL was present.
- BTCUSDT returned recent Spot aggregate trades, a 20-level L2 REST snapshot and five 1-minute candles. This verifies current public endpoint access and sample payloads, not a full 1,373-pair scan or a live signal.

### Execution-filter correction — implemented on branch `fix/binance-spot-exchange-order-filters`

The exchange-filter gap identified above is now addressed in this PR:

- Dynamic symbol metadata retains `orderTypes`, base/quote precision, `quotePrecision`, `quoteOrderQtyMarketAllowed`, status/permissions and the complete symbol filter map.
- `PRICE_FILTER.tickSize` is no longer replaced with an invented 1e-8 fallback. A missing/invalid tick makes both entry types ineligible.
- LIMIT selection requires `LIMIT` in `orderTypes`, a valid `PRICE_FILTER`, `LOT_SIZE` and valid `NOTIONAL`/`MIN_NOTIONAL`.
- MARKET selection requires `MARKET` in `orderTypes`, valid `MARKET_LOT_SIZE`, the general `LOT_SIZE`, price metadata and notional metadata.
- Live BTCUSDT `exchangeInfo` was checked directly during this run. Its `MARKET_LOT_SIZE` reports `stepSize=0` and `minQty=0`, while `maxQty` is positive. The implementation records those two sub-rules as disabled and derives effective market quantity step/minimum from `LOT_SIZE`, while intersecting the maximum with `MARKET_LOT_SIZE.maxQty`. This avoids incorrectly disabling MARKET for BTCUSDT and does not invent quantity precision.
- Signals expose the raw/effective exchange constraints, order types, asset precision and whether quote-order-quantity MARKET is allowed. The payload explicitly says quantity validation was not performed because this signal engine does not yet calculate an order quantity; no actual order is placed.
- Entry selection refuses unsupported or incomplete MARKET/LIMIT paths rather than silently assuming the order type is available.
- Candidate entries are checked against enabled PRICE_FILTER min/max and tick alignment; rounded entry, SL and TP1–TP3 are checked again before a signal can be emitted. A rounded level outside exchange price bounds produces WAIT.

Deterministic regression tests cover order-type restrictions, zero-disabled market lot sub-rules, effective MARKET constraints, missing/zero tick rejection, price bounds/tick alignment, and complete exchange metadata. These tests prove filter handling only; they do not make the signal payload an order ticket.

Source references: [Binance Spot filters](https://github.com/binance/binance-spot-api-docs/blob/master/filters.md) and [live BTCUSDT exchangeInfo](https://data-api.binance.vision/api/v3/exchangeInfo?symbol=BTCUSDT).

Completed by PRs #203 and #204: the read-only WebSocket adapter now bridges those state machines, and the live Spot signal gate consumes only sequence-validated stream state.

## Phase C1.1 — Binance Spot order-filter-aware entry selection (merged PR #202)

Branch: `fix/binance-spot-exchange-order-filters`, based on main `5876b9cda4596bad0309574019da5b1d762b9878`.

Changed files:
- `backend/app/signal_engine.py`: preserve exchangeInfo order/precision fields; parse PRICE_FILTER, LOT_SIZE, MARKET_LOT_SIZE and NOTIONAL/MIN_NOTIONAL; stop inventing tick-size fallbacks; gate MARKET/LIMIT selection against the actual orderTypes and valid symbol filters; include raw/effective constraints in signal metadata.
- `backend/tests/test_signal_engine.py`: add order-type gating, zero-disabled MARKET lot sub-rule, no-fallback tick and live-shaped exchangeInfo fixtures.
- `backend/tests/test_signal_pipeline_e2e.py`: make deterministic execution fixtures explicitly declare the exchange order/filter capabilities they assume.
- This roadmap: update verified capabilities and next step.

PR [#202](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/202) merged to main as `b4fba45301e3c456e3dba741e369354650a08a8d`. PR-head Backend CI, Backend/Web CI, Python 3.12, Python 3.14 and web-check all passed. Post-merge Backend CI and Backend/Web CI both passed on main. The optional Telegram update-notification workflow failed because its configured chat target is invalid/self-directed; it is unrelated to signal code and required checks.

Important boundary: a signal carries the applicable constraints but not a computed base/quote order quantity. It must not be described as an exchange-valid order ticket until position sizing is implemented and every min/max/step/notional filter is checked against the actual quantity.


## Live Binance public sample — 2026-11-18 06:57 UTC

A separate read-only Binance connector check verified current Spot public data for BTCUSDT (not a QUANTNEX-generated signal):
- Exchange metadata: `TRADING`, Spot enabled, `LIMIT` and `MARKET` allowed, tick `0.01`, LOT_SIZE step `0.00001`, min notional `5 USDT`.
- MARKET_LOT_SIZE: `stepSize=0`, `minQty=0`, `maxQty=158.28000225`; effective market step/min therefore inherit LOT_SIZE while the market-specific max remains capped.
- 20 recent aggregate trades were returned; latest trade age was about 0.9 seconds at the sampled exchange server time. In that small window aggressive buy base volume was `0.00501 BTC`, aggressive sell volume `0.04784 BTC`, and inferred base delta `-0.04283 BTC`.
- Top-10 L2 quote-notional imbalance was about `-0.978` (ask-heavy) and best spread about `0.00155 bps`. This is a short sample and can change immediately; it is not a directional signal or a backtest result.

The daily GitHub smoke run is a separate rotating 20-pair sample from the dynamic Spot universe. Its latest observed scheduled run succeeded on 2026-11-17, but no same-day full-universe run was available in this audit. The live connector check above validates current BTCUSDT data only.


## Phase C2 — sequence-validated single-symbol Spot WebSocket adapter (merged PR #203)

Branch: `feat/binance-spot-orderflow-websocket`. PR [#203](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/203) merged to `main` on 2026-11-18 as `b88f11237ab0791b261b46139ff3f56cd201d4cd`.

Implemented in `backend/app/binance_order_flow_stream.py`:
- One read-only Binance Spot combined stream per symbol (`@aggTrade` and `@depth@100ms`); it does not open a connection for every exchangeInfo pair.
- Connect-before-seed bootstrap buffers live events while fetching recent aggregate trades and a REST depth snapshot, then bridges buffered depth events by Binance update IDs.
- Trade ID gaps trigger bounded REST `fromId` backfill; unrecoverable gaps leave CVD unavailable.
- Depth sequence gaps, crossed books, invalid messages and buffer overflow invalidate the book and force reconnect/resnapshot.
- CVD is scoped to the bounded bootstrap seed, not a full historical series. UTC session delta remains unavailable unless an independent session-start anchor proves coverage.
- Reconnect backoff/jitter, bounded recent-trade and event buffers, ping/pong, max message/queue sizes, callback isolation and graceful stop are implemented.
- Tests cover combined-stream routing, bootstrap buffering/bridge, trade-gap recovery and depth-gap invalidation.

PR-head Backend CI and Backend/Web CI passed; post-merge main Backend CI and Backend/Web CI passed on commit `b88f112` (Python 3.12, Python 3.14 and web checks). The optional Telegram update-notification workflow failed because its configured chat target is invalid/self-directed; it is not a signal-engine test.

PR #204 subsequently resolved this integration gap: FastAPI lifespan owns the bounded stream manager, and live Binance Spot `build_signal` requires sequence-validated WebSocket state. The eight-stream capacity limit still means all-pair simultaneous streaming is not supported.

## Phase C2.1 — bounded stream manager and signal-pipeline integration (merged PR #204)

Branch: `feat/spot-orderflow-manager-signal-integration`, based on main `b88f11237ab0791b261b46139ff3f56cd201d4cd`. PR [#204](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/204) merged to main as `5fcc8ce16d6fdc2f896dd0751e0c34535c509c38`.

Implemented:
- `backend/app/binance_order_flow_manager.py`: FastAPI-lifespan-owned, shared HTTP client and bounded on-demand LRU manager with at most eight active symbol streams.
- A stream is requested only after the candle setup and execution gates pass; the manager validates symbol tick size/freshness and shuts down cleanly.
- Live Binance Spot `build_signal` now requires a ready stream snapshot with contiguous aggTrade coverage and sequence-validated depth. A bootstrapping, reconnecting, evicted, stale or invalid stream returns WAIT; it never falls back to REST-only depth or candle volume.
- Deterministic end-to-end tests retain injected order-flow fixtures for long/short setup behavior and prove WAIT while the live stream is bootstrapping.
- Backend CI, Python 3.12/3.14 and Web checks passed on PR head; post-merge Backend CI and Backend/Web CI passed. The optional Telegram update-notification workflow failure is unrelated to signal correctness.

Important capacity boundary:
- Eight simultaneous active symbol streams per application process; this is not simultaneous order-flow coverage of all eligible pairs.
- The manager uses LRU eviction. The automatic scanner must revisit a bootstrapping candidate before admitting too many new candidates, otherwise a stream could be evicted before it becomes ready. The next phase below adds that scheduling discipline.

## Phase C2.2 — full-universe automatic signal scanning (merged PR #220)

Branch: `feat/dynamic-auto-signal-universe`. PR [#220](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/220) merged to main as `bb1b27b480d5a715429c5087db99ebc044a45cdf` on 2026-11-19.

- Telegram Auto Signals now defaults to the authoritative eligible Binance Spot universe rather than a fixed BTC/ETH/SOL shortlist.
- It scans a configurable bounded batch of up to 20 pairs per cycle and persists a fair rotation cursor across cycles.
- It retries order-flow stream warm-up candidates before moving on, respecting the manager's eight-stream cap.
- This is full-universe *rotation over time*, not simultaneous candle+order-flow coverage of every pair in one pass.
- PR checks passed: Backend CI, Backend/Web CI (Python 3.12 and 3.14), and Web CI. Post-merge main Backend CI, Backend/Web CI and Web CI passed on the merge commit.
- The latest scheduled live smoke run is still the 2026-11-18 run on the prior core commit: it discovered 1,373 eligible Spot pairs, scanned a rotating 20-pair sample, and returned 20 WAIT results with zero provider errors and zero insufficient-history skips. This is provider/scan-health evidence only; it is not proof of valid signal generation or profitability.

## Latest core checkpoint — 2026-11-19 07:35 UTC

- Main: `bb1b27b480d5a715429c5087db99ebc044a45cdf`.
- The latest main push-triggered Backend CI, Backend/Web CI (Python 3.12 and 3.14) and Web CI all passed. The optional Telegram Update Notifications workflow failed in its single `announce` step; this is a notification-secret/chat-target configuration issue, not a signal-engine check.
- PR #220's dynamic all-eligible-Spot rotation is merged and verified.
- Binance Spot is the only verified crypto signal market. USDⓈ-M Futures and COIN-M Futures are not connected to the signal engine. XAUUSD is a separate MT5/Twelve Data feed, not Binance order flow.
- Live Spot candidates require a sequence-validated public WebSocket AggTrade + diff-depth stream. Trade-side delta is inferred from Binance buyer-is-maker semantics; depth is sequence checked; no candle-volume-derived bid/ask delta is used.
- Persistent full-history CVD and full UTC-session delta are not claimed: current stream state is bounded to the bootstrap/backfill window, and session delta is only complete when a session-start anchor is proven.
- The current strategy rules are still a compact rule-based engine: EMA/RSI/ATR/ADX/MACD, multi-timeframe bias, confirmed swing BOS/MSS, sweep, FVG/IFVG, order block, breaker, support/resistance and premium/discount. VWAP, volume profile, Fibonacci, explicit supply/demand, mitigation blocks and a general strategy registry are not yet integrated. The displayed score is a confluence count, not a calibrated probability.
- Historical replay remains candle-only. It cannot test whether order flow improves expectancy because synchronized historical aggressor trades and depth are not retained. Walk-forward cost assumptions are estimates; no profitability or accuracy uplift is established.
- The latest scheduled live smoke run (2026-11-18 08:32 UTC) scanned 20/1,373 eligible Spot pairs: 20 WAIT, 0 provider errors, 0 insufficient-history skips. It ran before PR #220 and is not a full-universe scan.
- No open PR at this checkpoint is dedicated to the core signal engine; the current work branch below addresses a confirmed entry-zone selection bug.

## Phase C3 — nearest valid directional retracement zone (merged PR #221)

Branch: fix/select-nearest-valid-retracement-zone, based on main bb1b27b480d5a715429c5087db99ebc044a45cdf. PR #221 merged to main as 5c911554325b3c91f2b727fbfba0d1a7450d8a9c on 2026-11-19.

### Finding

The signal engine previously selected the first non-empty zone in a fixed order (FVG, order block, breaker, inverse FVG). If that first zone was too far away or on the wrong side of price, it prevented a nearer valid order-block/breaker zone from being considered. The same first-zone shortcut could also hide a current-price confluence in another available zone.

### Changes

- Validate structure-zone bounds and finite positive prices before scoring or entry use.
- Score current-price zone confluence against every valid directional zone, rather than only the first populated zone.
- Evaluate every favorable directional FVG/order-block/breaker/inverse-FVG candidate and choose the nearest valid midpoint within the configured ATR distance and actual Binance PRICE_FILTER.
- Preserve the existing distance, spread, depth, order-type and exchange-filter gates; no thresholds are loosened.
- Include the selected zone source in the LIMIT-entry rationale.
- Add deterministic BUY and SELL fixtures where a distant first FVG must not hide a nearer valid order block, plus invalid/wrong-side zone rejection.

### Verification

- PR #221 full diff reviewed: four intended files only (signal_engine.py, test_signal_engine.py, AUTOMATION-PROGRESS.md, ORDER-FLOW-ROADMAP.md); no secrets or unrelated changes.
- PR checks passed: 424 backend tests on Python 3.12 and 424 on Python 3.14; schema/preflight job passed; Web CI passed.
- PR mergeability was clean, base was latest main, and PR was squash-merged with expected head SHA.
- Post-merge main was verified at 5c911554325b3c91f2b727fbfba0d1a7450d8a9c. Post-merge Backend CI passed 424 tests, Backend/Web CI passed 424 tests on Python 3.12 and 3.14, and Web check passed.
- The optional Telegram Update Notifications workflow again failed in its announce step. It is a notification configuration issue and not a code/test failure.
- This change fixes zone selection correctness only; no win-rate, expectancy or profitability uplift is claimed.

## Latest verified checkpoint — 2026-11-19 07:41 UTC

- Main: 5c911554325b3c91f2b727fbfba0d1a7450d8a9c; PR #221 is merged and post-merge checks pass.
- Dynamic all-eligible Binance Spot Auto Signals rotation from PR #220 is merged; the eight-stream cap still means coverage is rotated/on-demand, not simultaneous for all symbols.
- Latest available scheduled live smoke run remains 2026-11-18 08:32 UTC on the pre-PR-220 main commit: 1,373 eligible Spot symbols discovered, 20 scanned, 20 WAIT, zero provider errors and zero insufficient-history skips. A newer post-PR-220 live scan was not available in this run.
- Verified crypto signal market: Binance Spot only. USDⓈ-M Futures and COIN-M Futures are not integrated. XAUUSD is separate MT5/Twelve Data.
- Live Spot candidate gate requires sequence-validated WebSocket AggTrade and depth. Trade-side delta is aggressor-side inferred, not a consolidated quoted bid/ask footprint. CVD is bounded to the bootstrap/backfill seed; full UTC-session delta only when anchored. Historical replay remains candle-only.
- Existing methods: EMA/RSI/ATR/ADX/MACD, multi-timeframe bias, BOS/MSS, liquidity sweep, FVG/IFVG, order block, breaker, support/resistance, premium/discount. Still not integrated: general strategy registry, VWAP, volume profile, Fibonacci, explicit supply/demand and mitigation-block methods. Confluence is a rule count, not a calibrated probability.
- No independent out-of-sample evidence yet shows that the live order-flow gate or additional methods improve expectancy. Do not claim performance gains until synchronized historical trade/depth replay and ablation tests exist.

## Next core phase — strategy evidence registry and correlated-feature control

1. Extract existing rules into a modular registry without changing their semantics initially.
2. Emit typed evidence with method, category, side, timeframe, source/provenance, observation time, strength and conflicts.
3. Group correlated observations (EMA trend across timeframes; MACD/RSI/ADX momentum) so they cannot inflate confluence as independent evidence.
4. Preserve current score/decision as a baseline; introduce category-capped alternatives behind replay/ablation evaluation.
5. Add causal tests for each method and explicit unsupported-data states. Add VWAP/volume profile only with clear candle-volume proxy provenance; do not fabricate aggressor delta.
6. Add synchronized historical Spot AggTrade/depth capture and chronological replay so order-flow and strategy-method uplift can be measured out of sample.
7. Keep USDⓈ-M/COIN-M Futures unsupported until independent adapters and fixtures are verified.


## Phase C4 — strategy evidence registry and correlated-feature reporting (merged PR #223)

Branch: feat/strategy-evidence-registry. PR [#223](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/223) merged to main as 0ee25ab7f259af6f690d2583f083d994aae76636 on 2026-11-19.

- Existing EMA trend, MACD, RSI, ADX, BOS/MSS, liquidity sweep, zone location and trend-timeframe checks now emit typed evidence through a modular registry.
- Evidence contains method ID, category, side, timeframe, reason, candle-derived source, as-of observation timestamp and unweighted calibration status.
- Supporting and conflicting baseline evidence are exposed in signal payloads.
- Unique category counts are diagnostic only. They do not mean methods are statistically independent and do not alter live decisions.
- Legacy BUY/SELL reason order, raw confluence counts and min_score threshold are preserved.
- PR CI and post-merge main passed 430 backend tests on Python 3.12 and 3.14; schema/preflight and Web CI passed.
- No accuracy, win-rate or profitability improvement is claimed.

## Phase C5 — rolling VWAP proxy as diagnostic-only registry evidence (PR validation pending)

Branch: feat/vwap-diagnostic-evidence, created from main 0ee25ab7f259af6f690d2583f083d994aae76636.

### Method definition and provenance

- Calculate a rolling 50-closed-bar VWAP proxy using each bar's typical price (H + L + C) / 3 weighted by total OHLCV candle volume.
- Compare the latest 50-bar value with the previous shifted 50-bar value. Emit bullish diagnostic evidence only when close is above the current value and current VWAP is rising; emit bearish evidence only when close is below current VWAP and current VWAP is falling.
- Require at least 51 unique, contiguous, valid closed bars; per-bar volume may be zero but must be non-negative, and each 50-bar window must have positive total volume. A bar is eligible only when its open timestamp plus the primary timeframe duration is no later than the signal as-of timestamp.
- Provenance is explicitly OHLCV_TYPICAL_PRICE_PROXY. The volume is total candle volume, not bid/ask volume, aggressor delta or a true transaction-level volume-at-price profile.
- This is rolling 50-bar VWAP, not session VWAP or anchored VWAP.
- The method is marked DIAGNOSTIC_ONLY and counts_for_baseline=false. It is exposed separately from supporting/conflicting baseline evidence and cannot alter the legacy signal score or thresholds.

### Tests and validation gates

- Deterministic rising and falling candle fixtures verify bullish and bearish diagnostic evidence.
- Tests verify that the legacy baseline raw count remains unchanged, and that incomplete/future candles, timestamp gaps and all-zero-volume inputs produce no VWAP evidence.
- PR and post-merge Backend CI on Python 3.12 and 3.14, schema/preflight and Web CI must pass.
- Review the complete diff to confirm no diagnostic-only method changes the live score or threshold. Do not merge if any relevant check fails.

### Next

1. Add further value methods (session VWAP, volume profile and Fibonacci) only after each has precise causal definitions, data provenance and deterministic fixtures.
2. Build synchronized historical Spot AggTrade/depth capture and replay to evaluate order-flow and method ablations out of sample.
3. Keep USDⓈ-M/COIN-M Futures unsupported until separate market adapters and deterministic fixtures are verified.


## Phase C6 — observed trade volume profile (merged PR #225)

Merged 2026-11-19 as `50b5c0cc8cb324fb9e24b71d95a0c8e86511de48` (PR #225), based on main `0473937ca0e649f7ff0d50f3aaf9f169e1c73706`.

### Implementation

- Calculate volume-at-price from Binance Spot aggregate trades already validated by the order-flow pipeline. Each observed execution is assigned to the exact symbol tick-size bucket; OHLCV candle volume is never used.
- Expose Point of Control (POC), Value Area High (VAH), Value Area Low (VAL), base-asset volume, exact quote notional summed from original execution prices, bucket count and current mid-price location.
- POC is the bucket with the greatest base-asset quantity; equal-volume POC ties select the lower price.
- Value area target is 70% of the observed window's base volume. Expand from POC by selecting the larger adjacent bucket; equal adjacent-volume ties expand toward the lower price.
- The profile is explicitly scoped to `LATEST_AGGTRADE_INPUT_WINDOW` (bounded recent trades, up to the stream/REST input limit). It is not a complete UTC session profile, not a persistent historical profile, and not a cross-venue consolidated profile.
- Include the profile in the signal-safe order-flow summary so it is visible alongside delta, CVD scope, footprint and L2 evidence. It is diagnostic only and does not add score points, override the order-flow gate, or change BUY/SELL thresholds.

### Deterministic validation

- Hand-computed four-price fixture verifies POC=100, VAL=100, VAH=101, base volume=11, exact quote volume=1111.2 and 70% value-area coverage.
- Equal-volume fixture verifies lowest-price POC tie-break and lower-price-first value-area expansion.
- Summary fixture verifies the observed profile scope/provenance survives into the signal payload.
- PR CI passed: 436 backend tests on Python 3.12 and 436 on Python 3.14; backend schema CI and Web checks passed. Post-merge main checks passed with the same 436-test counts.

### Remaining boundary and next phase

- This adds a genuine recent trade-derived volume profile, but not session-anchored or historical profile replay.
- No performance uplift is claimed; profile location is not yet a live scoring factor.
- Next priority remains synchronized historical Spot AggTrade + diff-depth capture with bounded retention and chronological order-flow replay/ablation. Keep the current live score as the baseline until out-of-sample evidence justifies any change.
- USDⓈ-M and COIN-M Futures remain unsupported by the signal engine.


## Phase C7 — replay exchange-filter enforcement (merged PR #226)

PR [#226](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/226) merged to `main` on 2026-11-19 as `9309185290224d8998f1b994e43c87da03aba912`.

- Historical replay now requires the authoritative Binance Spot `PRICE_FILTER` and passes exact tick/min/max values into the same validator used by live entry selection.
- Missing, malformed, zero/negative and non-finite tick metadata fails closed; the generic `1e-8` replay fallback was removed.
- PR-head Backend CI and Backend/Web CI passed; the recorded suite count was 439 tests on Python 3.12 and 439 on Python 3.14.
- The scheduled read-only live smoke run on the merge commit succeeded (see the 2026-11-20 automation checkpoint below). It is provider/scan-health evidence, not strategy-performance evidence.

## Phase C8 — bounded live order-flow feature snapshot capture (merged PR #240)

### Purpose

The live Spot stream already maintains contiguous aggregate-trade state and a sequence-validated L2 book, but the data was discarded when a stream was evicted or the application restarted. That made it impossible to replay the same observed order-flow features chronologically or measure their incremental value against the candle-only baseline.

### Implementation

- Add `order_flow_observations`, a dedicated SQLAlchemy table for public Binance Spot feature snapshots.
- Capture at most one observation per symbol per UTC minute, only after the stream reports fresh contiguous AggTrade coverage, complete CVD since its bounded bootstrap seed, and a bridged sequence-valid depth book.
- Persist aggressor-side delta, CVD scope/status, UTC session-delta completeness, spread/depth imbalance, trade/depth IDs, source provenance, the latest volume profile, the 32 most active footprint buckets, and up to 20 bid/ask levels.
- Keep capture writes off the WebSocket event loop using `asyncio.to_thread`; storage failures are surfaced in manager diagnostics and do not corrupt stream state or force a signal.
- Retain seven days and prune at most hourly. Unique `(market_type, symbol, UTC-minute bucket)` keys make reconnect/eviction retries idempotent.
- Add a strict chronological loader using millisecond capture timestamps and a half-open `[start, end)` interval so a replay cannot include an observation captured after its decision time.

### Scope and limitations

- This is a compact **feature-snapshot recorder**, not a raw tick archive. It does not retain every AggTrade or every depth diff, and it does not claim historical full-session CVD.
- Only active, on-demand streams are sampled. The manager remains capped at eight simultaneous symbols; a full-universe scanner rotates candidates over time.
- Binance Spot only. USDⓈ-M and COIN-M Futures remain unsupported by the signal engine.
- Captured snapshots are not yet wired into walk-forward evaluation. No win-rate, expectancy or profitability uplift is claimed. The next phase must align these snapshots to closed 1m candles and compare candle-only baseline, order-flow gate and ablation variants on chronological out-of-sample windows.

### Verification

- New deterministic tests cover provenance/sequence/freshness rejection, future-dated source rejection, one-per-minute idempotency, strict no-look-ahead time filtering, retention pruning and manager off-loop capture scheduling.
- Implementation/test head `120c7508ddcf1b9824a497e106d306d19c0f160f` passed 464 tests on Python 3.12 and 464 on Python 3.14; backend schema test, automatic startup preflight, compile and Web CI passed. The full diff contains only the eight intended files and no credential/private-key patterns.
- Final PR head `4420ee5ec42ea896eee86adf5256378234277034` passed Backend CI (464 tests), Backend/Web CI (464 tests on Python 3.12 and 464 on Python 3.14), startup preflight, compile, schema test and Web CI. PR #240 merged to `main` as `1b9d14ced78209cfe74de56f779ae2d3210043eb` on 2026-11-20 07:06:58 UTC; post-merge Backend CI, Backend/Web CI on Python 3.12/3.14 and Web check passed on that exact commit. The optional Telegram announce job failed separately due the configured chat target.


## Phase C9 — causal historical replay of captured Spot order-flow snapshots (merged PR #241)

### Purpose

Phase C8 now persists bounded, sequence-validated feature snapshots, but the historical walk-forward endpoint still evaluated a candle-only baseline. This phase adds a separate order-flow-gated replay without changing the live strategy score or the candle-only baseline.

### Implementation on branch `feat/historical-orderflow-replay`

- Upgrade the compact capture payload to version 2 and persist explicit `coverage_complete` and `gap_detected` trade-state flags. The recorder now refuses to store a snapshot unless the trade stream explicitly reports complete coverage and no known gap.
- Load stored observations for the same symbol and requested historical candle window from the local database. The API enables this replay by default and accepts `include_order_flow_replay=false` to disable the additional comparison.
- For each historical decision timestamp, select only the latest observation captured at or before the decision. Recompute trade age from `last_trade_at` and depth age from `depth_observed_at` against the historical decision time; never trust the age measured at capture time.
- Require capture version 2, exact symbol/Spot market, explicit no-gap trade coverage, sequence-validated L2, matching depth update IDs, complete-since-seed CVD, public WebSocket provenance and no candle-volume substitution.
- Missing, stale, future-dated, malformed or non-sequenced snapshots pass an empty override to the existing order-flow gate so a technical candidate becomes WAIT. No candle-only fallback is allowed inside the order-flow-gated variant, and no older snapshot is carried forward across a stale interval.
- Keep the existing `training` and `out_of_sample` fields as the candle-only baseline. Add separate order-flow-gated training/OOS metrics, snapshot coverage counters and descriptive OOS deltas for trade count, expectancy, win rate and drawdown.

### Validation and limitations

- Add deterministic tests for latest-prior selection, source-age recomputation, future exclusion, stale depth, gapped streams, unordered snapshots, historical mode provenance and fail-closed behavior when no snapshot exists.
- Add recorder coverage for version-2 continuity flags and rejection when gap state is unknown.
- This is a descriptive ablation, not a calibrated causal estimate. Snapshots are sparse/non-random because only active managed streams are sampled; at most one is stored per symbol per minute and the manager has an eight-stream cap.
- The seven-day recorder retains compact feature snapshots, not raw AggTrades/depth diffs. CVD remains bounded since the stream seed; full UTC-session delta may be unavailable. Historical execution spread/depth, fees and slippage remain assumed values, not reconstructed from the stored book.
- No win-rate, expectancy, profit-factor or profitability uplift is claimed. Keep the live gate and legacy score unchanged until adequate independent out-of-sample evidence exists.

### Verification

- PR [#241](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/241) merged to main as `388e30e885621e0c74ed2f8e3183f6a66a94e945`.
- Final PR head `b6c49a62b305631dd46bb6721fe98131c133f1a1` passed Backend CI and Backend/Web CI (Python 3.12/3.14 and Web check). Post-merge main Backend CI and Backend/Web CI passed on the merge commit.
- Full diff reviewed: eight intended files only; no secrets, private API credentials or order-placement code.
- The separate Telegram Update Notifications announce job failed due its configured chat target; backend and web checks were successful.
- No live stored-row coverage or order-flow profitability uplift has yet been demonstrated.

### Next steps

1. Align the once-per-minute feature sample with the next UTC candle-decision boundary without relaxing the existing source-age checks.
2. Inspect real stored-row coverage and keep the candle-only baseline separate from the order-flow-gated replay.
3. Keep USDⓈ-M and COIN-M Futures unsupported until their market metadata, feed adapters, filters and deterministic tests are independently implemented.



## Phase C10 — decision-aligned order-flow feature capture (merged PR #242)

### Problem

Historical replay selects only a snapshot captured at or before a candle decision timestamp and recomputes source age at that decision. The prior once-per-minute capture could happen anywhere in the minute. If it occurred after a candle boundary, it was correctly excluded; the previous sample was then commonly older than the 5-second L2 freshness limit. This could suppress replay coverage without indicating a broken live stream.

### Implementation on branch `feat/align-orderflow-replay-capture`

- Sample in the final two seconds before each UTC minute boundary. All currently supported replay timeframes are minute multiples, so a sample captured before that boundary can be used causally at the next 1m/5m/15m/30m/50m/1h decision.
- Project the latest AggTrade and depth source ages to the boundary before accepting the sample. Reject if projected trade age exceeds the existing 15-second limit or projected depth age exceeds the existing 5-second limit.
- Keep at most one row per symbol per UTC minute, existing seven-day retention and bounded background persistence. The sample is still accepted only when trade continuity/CVD and L2 sequence validation pass.
- Expose the alignment window in stream-manager diagnostics.

### Tests and limitations

- Deterministic tests cover the final-two-second window, UTC-aware timestamps, projected freshness at the boundary, non-finite/negative ages and no capture outside the window.
- This improves sampling alignment only; it does not create historical raw trades/depth, increase the eight-stream cap or prove that stored data exists for a given symbol.
- No signal score, threshold, entry rule or execution behavior changes. No win-rate or profitability uplift is claimed.

### Verification

- PR [#242](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/242) merged to main as `0780e71fa5aa60dc67cb14398f07c4af770eb19d`.
- Final PR head `fa8e83c22dc0dc2b8bf5ecd1ca61e1f99c1da5ab` passed Backend CI and Backend/Web CI; Python 3.12 and 3.14 each passed 478 tests, and Web CI passed.
- Post-merge main Backend CI passed and Backend/Web CI passed on the exact merge commit (478 tests on Python 3.12 and 478 on Python 3.14, plus Web check).
- Full diff reviewed: four intended files only (manager, deterministic manager tests and two progress documents); no secret patterns, API credentials or order-placement code.
- The optional Telegram Update Notifications announce workflow failed separately because of the configured chat target. It does not change the successful backend/web test result.

### Next steps

1. Compare actual stored-snapshot coverage at 1m/5m/15m/30m/50m/1h decision timestamps against the previous arbitrary-minute capture, using unchanged strict source-age limits.
2. Verify the backtest endpoint returns real observation counts and separate baseline/order-flow-gated metrics for a symbol with active streams; zero observations must remain an explicit no-data result.
3. Collect representative chronological out-of-sample sessions before interpreting expectancy, profit factor, win rate or drawdown changes.


## Phase C11 — deterministic end-to-end long/short replay fixtures (PR pending)

### Purpose

The prior replay tests verified causal snapshot selection, freshness recomputation, fail-closed behavior and mode provenance, while the live pipeline tests separately verified synthetic long/short setups. This phase closes the gap between those two layers: prove that the historical replay loop can select a prior stored-style order-flow snapshot and generate a real directional signal through the existing `build_signal` engine.

### Implementation

- Make the deterministic replay observation fixture side-aware: BUY scenarios carry positive aggressor delta and positive L2 quote-notional depth imbalance; SELL scenarios carry negative values.
- Build deterministic, timestamped multi-timeframe candle contexts with a confirmed trend, liquidity sweep and BOS/MSS breakout.
- Run both directions through `signal_backtest._simulate_slice` without monkeypatching `build_signal`; use a prior snapshot with fresh source timestamps, sequence-validated depth and complete-since-seed CVD status.
- Include next-minute execution candles so the existing replay fill simulator evaluates the generated MARKET entry.
- Assert exactly one replay signal/trade, matching direction, a prior snapshot match and explicit order-flow confirmation.

### Evidence boundary

- The scenarios are synthetic fixtures designed to prove engine capability and chronological wiring. They are not downloaded historical trades, not live market signals and not an out-of-sample performance sample.
- Passing this test does not establish win rate, expectancy, profit factor, drawdown improvement or profitability.
- Live stored-row coverage remains a separate operational check. The GitHub smoke workflow runs a rotating read-only pair sample and does not inspect the local app database.

### Verification

- The first replay-test run failed on both directions. The test exposed that the historical execution model generated off-tick synthetic bid/ask prices; the live entry selector correctly rejected them at its `PRICE_FILTER` check.
- The replay model now rounds bid down and ask up to the symbol tick, keeps the synthetic book uncrossed (minimum one tick when the assumed spread is zero), and recalculates the effective spread used in fee/slippage evaluation.
- The long and short replay tests now pass through the real `build_signal` path, match a prior fresh snapshot, receive explicit order-flow confirmation and produce one paper MARKET fill each.
- PR [#244](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/244) passed Backend CI and Backend/Web CI: 481 tests passed on Python 3.12 and 481 on Python 3.14; schema checks and Web CI passed.
- No live scoring thresholds, entry rules, freshness limits, data provenance rules or order execution permissions are changed.


## Phase C12 — end-to-end fail-closed replay negatives (merged PR #245)

### Objective

C11 proves that a valid synthetic long and short setup can pass through the real historical replay loop when the prior Order Flow snapshot is fresh, contiguous, sequence-validated and directionally aligned. This phase adds the complementary acceptance evidence: the same valid candle setups must not trade when Order Flow is stale, contradictory or known to contain a trade-ID gap.

### Changes

- Reuse the same deterministic multi-timeframe candle setup and execution model for all positive and negative cases.
- Preserve aligned BUY/SELL fixtures as positive controls.
- Add both-direction negative fixtures where aggressor-side delta and L2 depth imbalance oppose the candle direction.
- Add both-direction stale-depth fixtures; the replay must classify the snapshot as stale and reject the candidate.
- Add a trade-ID-gap fixture; the replay must classify the observation as invalid and reject the candidate.
- Assert zero replay signals and zero paper trades for every negative case, while checking the exact rejection/coverage counters.

### Verification boundary

- These are synthetic deterministic replay fixtures through the actual _simulate_slice and build_signal path. They test the data-integrity vetoes, not profitability.
- No thresholds, signal scoring, execution choice, freshness limits or live trading permissions are changed.
- No raw market history is fabricated and no candle volume is substituted for observed aggressor-side delta.

### Operational findings at this checkpoint

- The latest inspected Live Crypto Signal Smoke run was [#44703341723](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/44703341723) on 2026-11-20 08:32:20 UTC. Binance exchangeInfo returned 1,375 eligible Spot pairs; the rotating 20-symbol sample had 20 successful Binance Spot scans, 0 insufficient-history skips, 0 provider errors and 20 WAIT results.
- This smoke run proves only provider/scan-path health for its 20-pair sample. It does not prove same-cycle full-universe coverage, a valid live setup, local recorder persistence or Order Flow OOS performance.
- Actual local recorder coverage remains unverified because the GitHub runner does not share the user's local application database. The backtest API reports order_flow_capture.status and observation_count; a local run with an active stream is still needed.
- Binance Spot is the only verified crypto signal market. USDⓈ-M and COIN-M Futures are unsupported.

### Next steps

1. Improve the read-only live smoke output so WAIT results expose Order Flow readiness and confirmation diagnostics.
2. Run the backtest endpoint locally while a managed Spot stream is active and inspect actual snapshot count, train/OOS coverage, stale/missing/invalid counts and Order Flow candidate confirmations/rejections.
3. Diagnose any sparse local capture through stream-cap, readiness, boundary alignment and recorder diagnostics; do not relax freshness or sequence requirements.
4. Build an evidence-backed chronological comparison only after enough real aligned observations exist.


## Phase C13 — read-only live smoke Order Flow diagnostics (merged PR #246)

### Objective

The rotating Binance Spot smoke runner previously reported only WAIT/SIGNAL, provider and legacy confluence count. It did not print the already-available compact Order Flow decision payload, so a healthy WAIT could not be distinguished from a stream-readiness failure or an Order Flow veto.

### Changes

- Print a compact Order Flow diagnostic for every successful symbol scan, including WAIT results.
- Include status/accepted, feed mode, stream readiness, trade count, aggressor delta/ratio, CVD value/status, UTC session delta/completeness, trade age, spread and depth imbalance when present.
- Sanitize and bound scalar strings; omit non-finite numeric values and never dump raw source URLs, full footprints or complete order-book levels.
- Add deterministic tests for contradictory Order Flow output and missing/non-finite diagnostics.

### Evidence boundary

- This is observability only. It does not change the live signal gate, score, symbol universe, sample size, freshness limits or execution logic.
- No directional setup means Order Flow can legitimately be NOT_EVALUATED_NO_DIRECTIONAL_SETUP; that is distinct from a stream-not-ready or contradictory-data veto.
- The smoke runner still scans a rotating subset of the dynamic Spot universe and does not access the user's local database.
- No live signal or profitability improvement is claimed.

### Next steps

1. Pass all formatter/smoke tests and Backend CI plus Backend/Web CI on Python 3.12 and 3.14.
2. Inspect the next live smoke output for per-symbol Order Flow statuses; diagnose any NOT_READY/STALE/CONTRADICTED states separately from no-setup WAIT.
3. Verify local recorder observation counts through the backtest endpoint on a running local app with an active managed stream.
4. Build performance comparisons only from representative chronological real Order Flow observations.


### C13 verification update

- PR [#246](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/246) merged as 9d951d18e547cca260378d3c5903870c6da64dab.
- Backend CI and Backend/Web CI passed on the PR head; 487 tests passed on Python 3.12 and 487 on Python 3.14, plus Web CI.
- Post-merge Backend CI and Backend/Web CI passed on the exact main merge commit.
- The optional Telegram Update Notifications announce job failed separately because of the configured chat target; this did not fail backend, schema or Web checks.
- The latest observed live smoke remains run #44703341723 (2026-11-20). The new per-symbol Order Flow diagnostics are merged but have not yet appeared in a subsequent scheduled live smoke output.
- Current verified main commit: 9d951d18e547cca260378d3c5903870c6da64dab.

### C13 next steps

1. Inspect the next scheduled smoke log and classify WAIT rows by NOT_EVALUATED_NO_DIRECTIONAL_SETUP, stream-not-ready/error, stale/invalid or directionally contradicted Order Flow.
2. Run the backtest endpoint on the user's local app while a managed Spot stream is active to inspect actual recorder row count and train/OOS coverage.
3. Diagnose any low capture coverage without relaxing source-age or order-book sequence checks.
4. Gather real chronological Order Flow history before measuring OOS edge or changing the strategy.


## Phase C14 — QUANTNEX VIEW validated Spot Order Flow API

- Add a local read-only GET /api/v1/order-flow/spot/{symbol} endpoint. Validate each symbol against live Binance Spot exchange metadata and use the authoritative PRICE_FILTER tickSize; never invent a tick size.
- Return sequence-validated depth readiness independently from trade-flow readiness. A valid depth book can be displayed while the trade stream/CVD is still warming up; stale or unsequenced depth is withheld.
- Expose best bid/ask, spread, quote-notional top-10 depth, depth imbalance, microprice, up to 100 L2 levels, aggregate-trade buy/sell volume and delta, CVD scope/status, UTC session delta completeness, bounded footprint buckets, freshness and source provenance.
- Replace the browser's separate @depth20@100ms partial-depth socket with 500ms polling of the local manager snapshot. The backend manager owns Binance WebSockets, reconnect/backfill and update-ID sequence validation; the browser does not open a second unsequenced depth stream.
- Keep session delta explicitly unavailable unless full UTC-session trade-ID coverage is anchored; CVD scope is only since the bounded stream seed.
- Endpoint remains public-market-data read-only and local-workspace protected; no orders or live-money execution.
- Deterministic API tests use a fake manager and verify symbol rejection, metadata tick-size use, sequence validation, stale-depth veto, independent readiness, CVD scope and session limitations. Local browser/live-stream smoke remains required.

- The QUANTNEX VIEW chart market selector now loads the complete current Binance Spot symbol list from the exchangeInfo-backed /api/v1/signals/markets endpoint at view entry and refreshes it every 15 minutes while the chart is active. It retains XAUUSD as a separate non-Binance market and uses each selected symbol's authoritative PRICE_FILTER tick size for Order Flow price formatting.


## C14 merge verification — PR #250

- Merged commit: d5758744c61ccedabc6fc71eb70b1c07798cf7c6.
- Web CI passed. Backend CI and Backend/Web CI passed. Python 3.12: 491 passed; Python 3.14: 491 passed, pre-merge and post-merge.
- Browser now uses the validated backend Spot diff-depth manager and actual AggTrade-derived flow. Dynamic Spot symbol list refreshes every 15 minutes while QUANTNEX VIEW is active.
- Full UTC session delta remains unavailable until full-session trade-ID coverage is anchored. CVD is since stream seed. This is not multi-venue quoted bid/ask footprint.
- Live smoke 44884113669 was still in progress at the time of this record. Device/browser rendering remains unverified.
- Telegram announce failed because the configured TELEGRAM_CHAT_ID points to the bot itself; requires a valid private/group destination.
- Supervisor source auto-update interval verified at 300 seconds with rollback. Local supervisor must be running.


### Live smoke after C14 merge — run 44884113669

- Completed successfully; exchangeInfo eligible Spot universe count 1,376.
- Rotating sample size 20; 20 successful scans, zero insufficient-history skips, zero provider errors.
- All 20 were WAIT / NOT_EVALUATED_NO_DIRECTIONAL_SETUP. No live signal was fabricated; Order Flow was not evaluated because there was no directional candidate.
- Sample included non-USDT quote pairs, confirming the smoke selector can rotate beyond BTC/ETH/SOL and beyond USDT quote pairs. It is still only a 20-pair sample, not full-universe coverage.
- This run validates public market-data scan health, not signal quality, browser UI streaming, or profitability.


## Phase C15 — Binance USDⓈ-M Futures in QUANTNEX VIEW

- QUANTNEX VIEW adds a distinct Spot / USDⓈ-M Futures market selector and dynamically populated pair selector.
- Display convention: Spot `[EX-BTCUSDT]`; USDⓈ-M perpetual `[EX-BTCUSDT.P]`. The `.P` suffix is a UI identity label only; API/WebSocket requests use the exchange's actual symbol `BTCUSDT`.
- Futures universe uses Binance `/fapi/v1/exchangeInfo`; only active `TRADING` `PERPETUAL` contracts are included. Delivery contracts are excluded. Metadata retains quote/margin assets, precision and filters.
- Historical candles use `/fapi/v1/klines`; open/incomplete candles and malformed OHLC rows are rejected. Live chart klines use `wss://fstream.binance.com/ws/{symbol}@kline_{interval}`.
- The chart integration was initially chart-only. PR #269 subsequently added a separate USDⓈ-M candle signal engine using the same transparent confluence catalogue. It uses only closed, fresh Futures candles; it does not extend the Spot Order Flow manager or Spot MARKET/LIMIT execution selector. Futures Order Flow, funding/OI/liquidations, historical Futures replay and COIN-M remain separate future work.
- Never interpret a Futures chart as a Spot chart or treat the display suffix as an exchange trading symbol.

- Signal-engine isolation: the chart intelligence controller routes USDⓈ-M selections only to the independent Futures endpoint. Spot analyze/replay/backtest and Spot Order Flow remain blocked for Futures. The Futures engine is monitor-only; its rule score is not a probability and independent OOS performance is not yet established.

- Newly listed perpetual pairs with fewer than 210 closed candles remain chartable; the native chart already labels indicator warm-up. A missing/empty candle response still fails closed.


## Phase C15 merge verification — PR #254

- Merged to main as `28071b133d02169f1391ae7b8823d45a3a0cd632`.
- Pre-merge and post-merge CI successful. Python 3.12: 500 passed; Python 3.14: 500 passed; Web CI passed.
- Active Spot and USDⓈ-M perpetual pairs are discovered separately from their authoritative exchangeInfo endpoints. Display labels are `[EX-SYMBOL]` and `[EX-SYMBOL.P]`.
- USDⓈ-M chart uses Futures REST klines and Futures kline WebSocket. Only closed valid OHLC bars are charted. Newly listed pairs with short candle history remain viewable with indicator warm-up disclosure.
- Spot analysis/replay/backtest/ledger and Spot Order Flow are explicitly blocked while Futures is selected. The later PR #269 adds a separate USDⓈ-M candle-only monitor signal engine; Futures Order Flow and adaptive MARKET/LIMIT selection remain unsupported.
- COIN-M remains excluded. External live Futures API/browser verification remains pending; tests use deterministic mocked exchange metadata and candles.
- Telegram announce failure is unrelated: configured Telegram destination points to the bot itself.

## Phase C16 — continuous Spot Order Flow capture and same-minute auction context (PR #272)

### Implemented on the feature branch

- Start a bounded local capture worker with the FastAPI lifespan. It keeps up to eight configured Binance Spot public streams warm; the default set is BTCUSDT, ETHUSDT, BNBUSDT, SOLUSDT and XRPUSDT. It does not subscribe to every eligible Spot pair simultaneously.
- Reuse the existing sequence-validated Spot AggTrade + diff-depth manager and seven-day recorder. Store at most one compact observation per symbol per UTC minute near the minute boundary. This is a feature-snapshot recorder, not a raw tick archive.
- Expose read-only capture health through `GET /api/v1/order-flow/capture-status`.
- Classify absorption/exhaustion only from observed Binance Spot aggressor delta, sequence-validated L2 depth and a fully closed M1 candle. Candle volume is never substituted for trade-side volume.
- **Correctness fix in this continuation:** the pattern gate now loads the persisted observation for the exact closed M1 candle minute. It recomputes trade/depth age at decision time and rejects missing, stale, cross-minute, naive-timezone or incomplete observations. It no longer compares the closed candle against whichever trade happens to be newest in the next live minute.
- Exhaustion's trade-count baseline now requires at least five consecutive prior UTC minute observations. Gaps or missing coverage disable exhaustion classification rather than biasing the baseline.
- Conflicting same-minute absorption/exhaustion context adds a WAIT veto. No pattern or unavailable recorder data does not fabricate a confirmation; the separate live order-flow gate still requires fresh trade and sequence-validated depth.

### Data scope and limitations

- Aggressor-side delta is inferred from Binance aggregate-trade buyer-is-maker semantics. It is not consolidated multi-venue quoted bid/ask volume.
- CVD remains bounded to the stream bootstrap seed. Stored minute snapshots do not make it a continuous historical CVD series across reconnects.
- Full UTC session delta remains unavailable unless a complete session-start aggregate-trade ID chain is proven.
- The capture worker watches at most eight configured symbols. Dynamic Spot signal discovery/rotation covers the full eligible exchangeInfo universe over time, but continuous Order Flow is not simultaneous for every pair.
- USDⓈ-M Futures still has candle-only signals. Futures Order Flow, funding/open-interest/liquidation analysis and COIN-M remain unsupported.
- No live profitability, win-rate improvement or production-readiness claim is made. The GitHub runner cannot verify the user's local database or a live Windows WebSocket session.

### Deterministic verification added in this continuation

- Exact closed-minute snapshot pairing and recomputed freshness.
- Missing, stale, future and cross-minute observations fail closed.
- Same-minute trade and depth timestamps are mandatory for pattern classification.
- Consecutive-minute baseline requirements prevent sparse recorder rows from being treated as a continuous trade-activity baseline.
- End-to-end Spot signal fixture proves a conflicting same-minute SELL absorption clue vetoes a BUY candidate. Replay fixtures remain synthetic test data, not live signals.

### Next core steps

1. Run Backend CI and Backend/Web CI on Python 3.12 and 3.14 plus Web CI; inspect the full PR diff and post-merge checks before merging.
2. Verify actual local capture status and observation counts on the user's Windows host; the GitHub runner cannot inspect the local database.
3. Add chronological replay over the retained minute feature snapshots with strict train/OOS separation, then compare candle-only baseline, each order-flow feature and combined gates with fees/spread/slippage.
4. Extend the signal method registry only with causal, source-attributed methods and fixtures; keep OHLCV VWAP/volume-profile proxies separate from observed aggressor flow.
5. Add a separate USDⓈ-M Order Flow capability investigation only after Spot capture/replay is reliable; never reuse Spot streams or semantics for Futures.



## Phase C17 — sequential OOS walk-forward validation (merged PR #274)

- PR #274 merged as `5c6ad689eaecbb050d38367285412bda5b3a3076`.
- Spot replay now uses a fixed-rule initial training segment and 2–6 sequential OOS folds (default 3), with open positions and pending LIMIT orders carried across fold boundaries.
- Metrics include Wilson 95% win-rate intervals, descriptive expectancy uncertainty, costs, drawdown, LIMIT expiry/censoring and OOS fold aggregation. The intervals are caveated for serial dependence and strategy selection.
- This is a stronger validation harness, not evidence of profitability. Historical spread/depth and fee/slippage are assumptions; partial TP exits, funding and full raw tick replay remain limitations.

## Phase C18 — dynamic USDⓈ-M smoke coverage (merged PR #277) and reliability follow-up (PR #278)

- PR #277 merged to main as `b4daeb862f90ad142f485035d5eb9422724edc70`. The smoke runner discovers Binance Spot and USDⓈ-M universes separately from their exchangeInfo endpoints and scans independent rotating samples. Spot supports the full eligible exchangeInfo universe over rotation; the daily sample is not a full-universe scan in one run.
- USDⓈ-M eligibility is limited to active `TRADING` `PERPETUAL` contracts. The monitor uses closed 5m candles only and does not reuse Spot Order Flow, select executable MARKET/LIMIT entries, or place orders. COIN-M remains unsupported.
- PR #277's first main CI exposed a test-stub keyword mismatch. PR #278 corrects the stub, adds a regression test and ensures the USDⓈ-M scan continues when Spot metadata fails, without suppressing the Spot failure in the final exit status.
- PR #278 merged to main as `ad3c190ae2ce60280dcba60ef943d3bfb1ce9333`; its mainline follow-up isolates USDⓈ-M scan failures from Spot metadata failures. The 2026-11-22 GitHub-hosted USDⓈ-M metadata request returned HTTP 451, so local-network provider access is still unverified.
- The 2026-11-22 PR live smoke attempt returned HTTP 451 from `/fapi/v1/exchangeInfo` on the GitHub-hosted runner. Keep this as a provider/access failure; do not turn it into a WAIT or success. A local-network USDⓈ-M provider check is still required before claiming live Futures coverage.

## Phase C19 — Order-Flow-aware Spot MARKET/LIMIT selection (merged PR #299)

- PR #299 merged to main as `518d27817447e3a02413ae7fb44e630be55b54e3`, based on `5a1baefb97804777a46390357a0275afa370cb88`.
- Final Spot entry selection runs after the existing live/replay Order Flow confirmation. MARKET urgency requires both observed aggregate-trade aggressor delta and sequence-validated L2 quote-notional depth imbalance to support the candidate direction, in addition to existing spread, depth, drift, order-type, tick and PRICE_FILTER checks.
- If the accepted flow decision has a neutral or opposing component, MARKET is disabled. The selector may use an exchange-valid favorable OB/FVG/Breaker/IFVG midpoint LIMIT if spread, depth and ATR-distance checks pass; otherwise it returns WAIT.
- Missing/rejected/unvalidated flow, wrong market type, invalid aggressor provenance, candle-volume substitution, malformed/non-finite/out-of-range values are hard vetoes. Existing freshness acceptance remains owned by `evaluate_order_flow_confirmation`.
- The selected entry is rounded only after the final flow-aware choice and revalidated against the authoritative symbol PRICE_FILTER. The symbol tick is retained for stream bootstrap.
- Signal and order-flow payloads expose entry-selection evidence, measured delta/depth, directional checks, decision status, support/conflict counts, freshness, depth update ID, provenance and `EXECUTION_HEURISTIC_NOT_CALIBRATED_PROBABILITY`.
- No strategy score, min_score, magnitude threshold or signal-frequency relaxation was added. This is an execution heuristic, not a calibrated probability or predictive-uplift claim.
- Deterministic fixtures cover BUY MARKET with both flow components aligned, BUY LIMIT with neutral depth and a valid FVG retracement, WAIT without a favorable zone, hard WAIT for unvalidated depth/rejected flow, SELL MARKET with aligned components, and low-price PEPEUSDT entry/SL/TP precision for MARKET and LIMIT.
- CI passed before merge and again post-merge: **598 tests on Python 3.12**, **598 tests on Python 3.14**, Backend/Web CI web-check success, Backend CI success, and Telegram update workflow success. The initial branch run caught a missing `pytest` import; it was fixed before the final green run.
- Full diff contained only `signal_engine.py`, its deterministic tests and progress/roadmap docs. Secret scan found no key/token patterns. PR #281's stale 19-commits-behind duplicate was closed after #299 merged.

## Phase C20 — raw-event coverage diagnostics (merged PR #300)

- Current branch: `feat/spot-raw-event-coverage-audit`, based on C19 merge `518d27817447e3a02413ae7fb44e630be55b54e3`.
- `summarize_order_flow_candles` now counts all matching raw rows before using its bounded event sample. If the 5,000-row cap (or 200 events per requested minute) truncates the window, it emits `TRUNCATED_EVENT_WINDOW` with total/loaded counts rather than silently presenting a partial sample as representative.
- It computes observed aggTrade ID gaps across minute boundaries, per-session depth snapshot/update sequence continuity across minute and query-window boundaries, depth U/u gaps/non-advancing updates, stream-session counts and transition counts (a reconnect/restart proxy, not a verified socket-close cause), source counts, REST gap-backfill use and capture-queue-overflow markers.
- The first review caught a false missing-baseline result after a stream's initial minute. The audit now carries the latest prior validated depth update into a mid-session query and keeps sequence state invalid after a gap until a new REST snapshot re-anchors it; it does not require a REST snapshot every minute.
- Every result explicitly includes `coverage_is_complete=false`. Even a contiguous observed sample remains `OBSERVED_PARTIAL_NOT_PROVEN_COMPLETE`; this diagnostic does not assert complete candle/session coverage.
- New deterministic tests cover aggTrade gaps across minute boundaries, valid depth continuity across minute/query boundaries, depth gaps and persistent invalidity across later minutes, invalid REST snapshot bridge, multi-session boundary with REST backfill, bounded-window truncation and invalid limits. Corrected-head CI passed: **607 tests on Python 3.12**, **607 tests on Python 3.14**, schema test passed, Web check passed. A capture-gap regression fixture also verifies depth remains invalid until a new REST snapshot re-anchors it.
- Code commits: `3e5984f056e4bd07cfb6e2231a1b05801ec602de`, `2c144263caaae930341cbd96b1a87b0186521bbb`, `0369b31276530cc29249caedfbb34bc844afdbe1`, `27dbb513017cf84cfd5e9236c46635b3f28ba6ec`, `8678da6ae290337e5d35c07de1937f3a2b458bd7`, `2189d8f51e7741392836bda326fedb815cf953ec`, `d7210b793391ea67ea5e18bd45bcb15a92d965a3`, `8505fe1721288b7340abc46691900c6ab8831326`, `68a84657c5328a85af82584ced72d67b7f62cfad`, `1409dd4bfdc925872212089cd914fa20c9a3d531`, `c8d917f1cbfd699d7d5df167d9956c1a2a366d5a`.
- PR #300 was squash-merged to main as `b5b3eb609fdeff005536345cb406882a3cef3215` on 2026-11-23 07:53:19 UTC. The merge contains the four intended files: `order_flow_raw_recorder.py`, its tests, this roadmap and the durable automation progress log.
- Post-merge main checks passed on the exact merge SHA: [Backend CI #45134362671](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45134362671) and [Backend/Web CI #45134362665](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45134362665), including Python 3.12, Python 3.14 and Web checks.
- The next step is causal event-level replay over retained local capture. Reject truncated, unanchored, capture-gap or sequence-invalid windows; then run candle-only / aggressor-only / L2-only / combined chronological ablations with fees, spread, slippage and realistic LIMIT fills. No performance uplift claim from sparse capture.

### 2026-11-23 live Spot feed sanity check (read-only; not a signal)
- Binance `exchangeInfo` returned 3,711 symbols, of which 1,376 were active/tradable Spot and 526 had USDT quote. BTCUSDT and NEOUSDT each returned 210 5m rows; the last candle was still open and must not enter closed-bar signal analysis.
- A bounded 1,000-row BTCUSDT aggregate-trade sample had contiguous aggregate IDs and inferred taker delta −4.58525 BTC. A separately fetched top-20 REST book had a wide top-20 notional imbalance, but no sequence validation or timestamp synchronization with those trades; it must not be combined into a live flow decision.
- This confirms the public Spot REST data sources were responding at the observation time, not that the strategy emitted a valid live signal or that the order-flow samples were synchronized.

## Phase C21 — causal raw-event Binance Spot replay (PR #301; CI green)

### Implemented on `feat/spot-raw-event-chronological-replay`

- PR #301: https://github.com/adeeshadasuniduwara/QUANTNEX/pull/301. Base is current main `b5b3eb609fdeff005536345cb406882a3cef3215`; latest verified code head `01ec41ca69001f50c81cbc7a273058a97a0997ee`.

- Add `backend/app/order_flow_replay.py` to rebuild bounded flow checkpoints from archived `aggTrade`, `depthSnapshot`, `depthUpdate` and `captureGap` events.
- Use `received_at_ms` as the replay information clock. Only fully completed receive-time buckets are emitted; events arriving later cannot retroactively change an earlier checkpoint. Exchange event timestamps remain separate and are used for freshness.
- Reuse the existing `AggTradeCvdState` for Binance `m=false` buyer-taker / `m=true` seller-taker semantics, contiguous aggregate-trade IDs, CVD since the first captured seed and delayed REST gap recovery. A recovered gap affects only checkpoints after the backfill was received.
- Reuse `BinanceSpotDepthBook` for REST-snapshot-to-diff sequence validation and live L2 reconstruction. Every stream-session change invalidates the prior book; a new session needs a new snapshot plus a bridging diff before depth metrics can be used.
- Expose capture-bucket aggressor delta and quote delta, separate live/bootstrap/backfill volumes, CVD scope/status, UTC session-delta unavailability, sequence-validated L2 metrics, data ages and explicit provenance. OHLCV volume is never substituted for observed trade-side volume.
- A raw capture-gap marker permanently vetoes replay eligibility for the archive window, even if a later depth snapshot restores the book. `coverage_is_complete` remains false; replay eligibility means only that the bounded captured data is internally usable at that checkpoint, not that a full session or all market events were captured.
- Deterministic fixtures cover BUY/SELL aggressor delta, L2 reconstruction, partial receive-bucket exclusion, trade-ID gap veto, delayed REST backfill recovery without retroactive repair of the earlier checkpoint, depth sequence gaps, reconnect resnapshot requirements, capture-gap persistence, stale data, market-type/symbol isolation and future/naive-time rejection.

### Evidence boundary

- This is a research/replay feature, not a production live signal or execution path. It does not create orders, alter live thresholds, claim predictive uplift or claim profitability.
- The first captured trade is only a CVD seed. Full UTC session delta remains null without a proven session-start trade-ID anchor.
- Capture-time delta is explicitly bucketed by receive time; bootstrap and backfill trades are reported separately to avoid treating recovery batches as current-minute activity.
- Raw-event archives may be sparse, bounded or non-random. No walk-forward metrics should be reported until retained data passes the coverage audit and is aligned causally with closed candles.

### Verification / next

- Backend CI passed. Backend/Web CI passed with **621 tests on Python 3.12**, **621 tests on Python 3.14**, and the Web check; standalone compile/schema checks passed.
- Full PR diff contains only the new replay module, its tests and these two progress documents. Secret-pattern scan found no matches and no order-placement references were introduced.
- GitHub reports PR #301 mergeable/clean at the verified code head. The CI fixtures validate the replay logic but do not validate a retained local archive or any live strategy performance.
1. Merge only after refreshing PR #301's exact head/base and green checks; verify the merge commit on main and post-merge checks.
2. Validate reconstructed features against a retained local raw archive and hand-computed trade/book fixtures. Do not claim full session coverage from a stream seed.
3. Adapt the existing chronological walk-forward harness to consume only replay checkpoints available at each decision time, preserving the capture/receive clock and refusing incomplete windows.
4. Compare candle-only, aggressor-only, L2-only and combined ablations on identical chronological folds with explicit fee, spread, slippage and conservative LIMIT fill/expiry assumptions. Report sample size, trade count, win rate, expectancy, profit factor, drawdown and limitations only when supported.
5. Keep USDⓈ-M candle-only and COIN-M unsupported until their own market-specific order-flow adapters and replay fixtures are verified.

### 2026-11-23 latest-main dynamic smoke run — log verified
- [Run #45143589597](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45143589597) ran on main `b5b3eb609fdeff005536345cb406882a3cef3215`. Spot exchangeInfo discovered **1,376 eligible pairs**; the rotating 20-symbol sample completed **20/20** with 0 history skips and 0 Spot provider errors.
- All 20 results were WAIT with `NOT_EVALUATED_NO_DIRECTIONAL_SETUP`; the live Order Flow confirmation gate was not exercised. This is successful bounded live-data ingestion, not evidence of signal quality or profitability.
- USDⓈ-M discovery failed with HTTP 451; **0/20** Futures scans completed and the workflow correctly exited non-zero. This is a GitHub-runner provider-access failure, not a WAIT. Local-network Futures verification remains open.


### C22 — Raw Spot event replay is now a walk-forward input (merged PR #302)

- The chronological backtest can now receive archived raw Binance Spot events and rebuild receive-time checkpoints before the replay. It does not use a feature snapshot generated after the candle decision.
- A raw checkpoint is accepted only when its bounded capture is internally usable: contiguous aggTrade IDs since the seed, no capture-gap marker, fresh trade and depth event timestamps, a valid REST-snapshot/diff bridge, sequence-validated depth, non-empty current receive-bucket trades, and verified aggressor-side provenance.
- At each candle decision, the selector takes only the latest prior checkpoint. It recomputes source ages from event timestamps, rejects event timestamps ahead of the receive-time checkpoint, and never falls back past a later invalid checkpoint.
- The signal confirmation and entry selector receive the adapted raw snapshot with feed_mode=RAW_EVENT_REPLAY. Depth provenance explicitly states that it is reconstructed from archived Spot snapshot/diff events; bounded archive continuity is not equated with full exchange capture.
- load_order_flow_market_events_by_receive_time is separate from the existing event-time loader. It includes late REST backfills according to when they arrived, returns the latest bounded 5,000 rows in chronological receive order and exposes truncated plus total count.
- The walk-forward API defaults to order_flow_replay_source=AUTO: raw events are preferred when present; feature snapshots are used only when the raw archive is empty. A non-empty raw archive that fails replay eligibility is not silently replaced by a more convenient source.
- Raw replay metrics remain a descriptive ablation against the same candle-only chronological folds. Fee, spread, slippage and LIMIT-fill assumptions are unchanged. No strategy profitability or order-flow uplift is asserted.
- Deterministic tests added for raw-event LONG/SHORT signal generation, contradictory flow, stale/future data, capture-gap veto, receive-time ordering of late backfill, truncation and walk-forward API wiring. PR #302 merged as `c69a0589ce1b0effdf1e9b893330f38d135b38fb`; PR and post-merge backend 3.12/3.14, Web and test checks passed.

### C22 limits / next engineering
- Binance Spot only. USDⓈ-M remains candle-only monitor mode (GitHub runner HTTP 451); COIN-M unsupported.
- Raw archive is capped at 5,000 selected events per replay call and the first captured trade is only a CVD seed. The output always declares coverage_is_complete=false; UTC full-session delta is not inferred.
- The current signal gate still uses directional aggressor delta and L2 depth sign confluence. CVD divergence, absorption/exhaustion and order-flow multi-timeframe scoring are not yet calibrated or used as independent predictive votes.
- The raw replay input is now wired through the API but the local retained archive has not been exercised in this run. OOS results must be interpreted with actual eligible checkpoint coverage, not the raw event count alone.
- Next: validate the retained local archive and its eligible checkpoint coverage; the separate C23 aggressor-only/L2-only/combined ablations are now merged.


### C23 — Directional-vote ablations in walk-forward (merged PR #303)
- Added three research-only modes: `AGGRESSOR_ONLY`, `L2_ONLY`, and `COMBINED`.
- The same selected mode now controls both the order-flow confirmation vote and MARKET urgency vote. This avoids an apparent single-component ablation being silently reintroduced by the entry selector.
- Both data streams still have to pass existing freshness, provenance and feed-specific integrity gates in every mode. The experiment removes a directional vote; it does not remove data-quality safeguards.
- Walk-forward runs all three variants across identical chronological folds, with the same spread, fee, slippage and conservative LIMIT fill/expiry assumptions. It reports per-variant trade count, win rate/interval, expectancy/interval, profit factor, max drawdown, net PnL, estimated costs and coverage/confirmation counts against the candle-only baseline.
- The variants are descriptive ablations. They are not calibrated probabilities and do not establish predictive uplift. The strategy's live default remains `COMBINED`.
- Deterministic tests cover opposite-sign delta/depth evidence, each selected directional vote, invalid modes and raw-event replay wiring. PR #303 merged as `f986dbae4d3012e6fbb43d5613d5d028adc74337`; PR and post-merge `test`, backend Python 3.12/3.14 and Web checks passed.

### C23 limitations / next
- Both streams remain required for data integrity in every ablation; the experiment does not show whether either feed alone can operate safely when the other feed is absent.
- The MARKET/LIMIT selector retains spread, liquidity, drift and exchange-filter hard gates in all modes.
- No local retained archive has been evaluated here. Validate with the user's retained Spot archive before interpreting any performance metrics.
- Next: run real retained-archive ablations and report sample size/coverage; then add a causal CVD-divergence classifier using confirmed price pivots and same-boundary CVD observations. Existing absorption/exhaustion logic must be evaluated separately before any combined scoring.


### 2026-11-24 verified checkpoint
- Main is `f986dbae4d3012e6fbb43d5613d5d028adc74337`; PR #302 and PR #303 are merged.
- C22 raw-event walk-forward integration and C23 three-way directional-vote ablations both passed their PR and post-merge CI.
- The next research dependency is a retained local Spot archive with enough complete, causally aligned checkpoints. Do not publish OOS performance from deterministic fixtures or sparse synthetic samples.
- Next code phase: validate stored CVD time-series provenance, then add a confirmed-pivot divergence classifier with deterministic negative cases and ablation metrics.


## C24 research — confirmed-pivot CVD divergence

CVD divergence is implemented as a research-only raw Binance Spot replay feature, not a live signal gate.

- Price pivots use a strict two-left / two-right swing definition by default. A pivot becomes available only after the two right-side candles have closed.
- Each pivot is paired with the latest eligible receive-time CVD checkpoint at or before that candle's close, within a two-second boundary tolerance. The complete comparison interval must contain eligible one-minute checkpoints, sequence-validated depth, contiguous aggTrade state, no capture-gap marker, and one stable cvd_seed_trade_id.
- Bullish: second confirmed price low is lower while its aligned CVD low is higher. Bearish: second confirmed price high is higher while its aligned CVD high is lower.
- Missing/stale/ineligible checkpoints, future observations, sequence/capture gaps, changed CVD seeds, or unavailable pivot boundaries return an explicit unavailable result. A stream-seeded CVD series is never represented as a full UTC session.
- Walk-forward variants now include CVD_DIVERGENCE_ONLY and COMBINED_CVD when raw Spot events are supplied. Combined CVD requires all three directional votes (aggressor delta, L2 depth and CVD divergence). CVD-only is not allowed to trigger MARKET urgency and needs a valid favorable LIMIT zone.
- Existing live default remains the validated aggressor + L2 COMBINED gate. No live strategy threshold or signal frequency was relaxed.
- Deterministic fixtures are added for positive and negative cases. They are not backtest performance evidence; local retained archive coverage and out-of-sample ablations remain required before any predictive-value claim.



## 2026-11-25 — Runner HTTP 451 handling for USDⓈ-M smoke

The GitHub-hosted scheduled smoke log confirmed a distinct provider restriction: Spot metadata returned 1,376 eligible pairs and its 20-pair sample completed, while USDⓈ-M `/fapi/v1/exchangeInfo` returned HTTP 451 before any Futures contract was scanned. This must not be mislabeled as WAIT or Futures validation.

C25 preserves the HTTP status through the USDⓈ-M data and signal exceptions. The smoke runner now emits `FUTURES UNAVAILABLE` and continues to report Spot independently for HTTP 451. HTTP 403/418/429 remain failures; rate limiting is not treated as a harmless skip. If 451 occurs during candle retrieval, the Futures sample stops with an explicit incomplete-coverage message. This improves CI diagnostics only; it does not expand Futures capabilities. USDⓈ-M remains candle-only and requires a local-network provider check; COIN-M remains unsupported.



## 2026-11-25 — Conflict-aware category-balanced strategy evidence

The legacy raw confirmation count can count correlated methods multiple times within TREND and MOMENTUM (for example, 60m EMA plus 60m trend alignment, and MACD direction reused by ADX strength). A separate research diagnostic now gives at most one vote per baseline category when all methods in that category agree. Mixed BUY/SELL evidence neutralizes that category; diagnostic-only OHLCV VWAP evidence is excluded. The balanced count is exposed in the signal evidence payload, but the live raw score and thresholds remain unchanged. The next step is a matched chronological walk-forward ablation against the legacy baseline before considering any live scoring change.



## 2026-11-25 — Matched category-balanced walk-forward ablation

The category-balanced diagnostic now has an internal replay-only decision mode. Its threshold preserves the legacy min-score ratio by mapping 0–10 to 0–5 with `ceil(legacy_min_score × 5 / 10)`. The walk-forward runner compares legacy raw-count and category-balanced candle-only models on the same chronological train/OOS windows and execution-cost assumptions. It reports OOS metrics and deltas but does not change the live/default signal mode. Order Flow variants remain a separate ablation so the score comparison cannot be mistaken for an Order Flow result. Validation on real retained history remains necessary before any live score decision.


## C28 — Independent live Spot Order Flow smoke probe

The live candle smoke now has a separate read-only Order Flow feed-health check. This is necessary because a valid candle WAIT can prevent the signal engine from opening a live stream; therefore a green candle scan alone does not verify aggTrade or diff-depth ingestion.

- Probe symbol selection is dynamic: intersect current Spot exchangeInfo-eligible symbols with Binance /api/v3/ticker/24hr, keep USDT-quoted symbols with finite positive quoteVolume, and rank by descending 24-hour quote volume. The default probe uses one sentinel pair; this is not a static trading shortlist and does not restrict signal eligibility.
- The probe uses the authoritative PRICE_FILTER tickSize and the existing bounded BinanceSpotOrderFlowManager. It requires signal_ready, BINANCE_SPOT, PUBLIC_WEBSOCKET_STREAM, sequence-continuous depth, an order-book payload and candle_volume_used=false.
- The result is kept distinct from signal generation: ORDER FLOW READY is feed-health only; ORDER FLOW NOT READY and ORDER FLOW PROBE ERROR are explicit failures, not market WAITs. Failure contributes to the smoke process exit code.
- Reported CVD remains complete only since the bounded bootstrap seed. Full UTC-session delta is not inferred. The probe does not claim a full-session footprint, does not place orders and does not change the live signal gate.
- CLI controls: --skip-order-flow-probe opts out explicitly; --order-flow-probe-wait-seconds bounds stream bootstrap wait (1–30 seconds).

This check still samples one liquid Spot pair, not every eligible pair. Full dynamic signal-universe coverage and continuous per-symbol Order Flow capture remain separate requirements. USDⓈ-M remains candle-only and COIN-M unsupported.


### C28 merge verification — 2026-11-26

PR #311 was squash-merged as 13e53d6af697d5b262d5cced500cda6cb7acd414. The live smoke runner now performs an independent, dynamic high-volume USDT Spot Order Flow health probe by default. PR and post-merge main CI both passed 675 tests on Python 3.12 and 675 tests on Python 3.14, with Web/schema/compile checks also passing. No live Binance stream result is claimed yet: the next scheduled workflow log must confirm ORDER FLOW READY or expose a provider limitation.


## 2026-11-27 — First post-C28 live Spot Order Flow probe verified

The scheduled run [#45792719695](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45792719695) on main `015d33d392c912a108e105f3f35ba3c5711cf2db` completed its dynamic Binance Spot sample and independent Order Flow probe:

- Spot exchangeInfo discovered **1,381 eligible pairs**; the rotating sample completed **20/20** with **20 WAIT**, no insufficient-history skips and no Spot provider errors.
- All 20 candle decisions reported `NOT_EVALUATED_NO_DIRECTIONAL_SETUP`; therefore the signal path's mandatory Order Flow confirmation gate was not exercised for those 20 candidates.
- The independent probe selected **USDCUSDT** from current eligible USDT pairs by 24-hour quote volume and reported **ORDER FLOW READY**: 1,000 aggregate trades, delta ratio **−0.1447**, spread **0.09989 bps**, L2 depth imbalance **−0.06656**, and CVD approximately **−494,400** (complete only since the bounded stream-state seed).
- This verifies one live Binance Spot public aggTrade stream and sequence-validated L2 book on the GitHub runner at that time. It does not establish full UTC-session CVD, all-pair Order Flow coverage, a qualified signal, or profitability.
- USDⓈ-M exchangeInfo again returned HTTP **451** before contract discovery; no Futures candles were scanned. USDⓈ-M remains candle-only where reachable and COIN-M remains unsupported.

The previous C28 statement that a post-merge live probe result was still pending is superseded by this run. Continue with causal retained-archive validation; do not treat a single sentinel stream as market-wide Order Flow coverage.

## C29 — Explicit signal WAIT reasons (merged PR #314)

- PR [#314](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/314) was squash-merged to `main` as `521e923e73c50b7f3923737adbece64951d0c8ea`.
- `build_signal` now returns an additive `wait_reasons` array. Existing directional candidates rejected by the current primary/trend bias, ADX, RSI, MACD or timeframe-consensus checks name the failed checks. Below-threshold and tied BUY/SELL evidence also receive concise reasons.
- The read-only Spot smoke output prints the engine WAIT reason. No strategy rules, score thresholds, method weights, Order Flow confirmation, MARKET/LIMIT selection, risk, or live execution behavior changed.
- Deterministic end-to-end and smoke-output regression tests were added. PR CI passed **676 tests on Python 3.12** and **676 tests on Python 3.14**, plus schema/compile and Web checks.
- Post-merge main CI passed on the exact merge SHA: [Backend CI #45957721587](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45957721587), [Backend/Web CI #45957721569](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45957721569), and [Telegram Update Notifications #45957721729](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45957721729). Backend suites passed **676 tests on Python 3.12** and **676 tests on Python 3.14**; Web checks passed.
- This makes WAIT outcomes more diagnosable; it does not make a WAIT a successful signal or establish predictive improvement.


## C30 — Bounded local raw-event archive export

- Add a read-only CLI to export retained Binance Spot `aggTrade`, `depthSnapshot`, `depthUpdate` and `captureGap` rows from the existing local database into a manifest-bearing JSON archive.
- Query by receive time (not exchange event time), validate symbol/market/provenance/session identifiers and event timestamps, and preserve chronological receive order.
- Fail closed for empty, truncated, count-mismatched, mixed-symbol/market, malformed or oversized windows. Do not write partial archives.
- Manifest always declares `coverage_is_complete=false`, records capture-gap markers and explicitly limits CVD/session interpretation. This export is an input for research, not a claim of full-session coverage.
- No exchange connection, database schema creation, account credentials, order placement or strategy change is performed by the exporter.
- Local use is documented in `docs/LOCAL-SIGNAL-SMOKE-TEST.md`. The automation Library did not contain the user's retained local archive, so real local OOS metrics remain blocked until an archive is provided.

## C31 — Raw archive no-overwrite race protection

The C30 local Spot archive exporter originally performed an existence check followed by `os.replace`. Although the replacement is atomic, it can overwrite a destination created by another process between those operations. C31 changes publication to a same-directory hard-link create-if-absent operation after the temporary JSON file has been flushed and fsynced. A competing destination causes an explicit failure; existing bytes are preserved. Filesystems that do not permit hard links fail closed rather than reverting to overwrite-capable behavior.

A deterministic test creates the destination during the publication window and verifies the pre-existing contents remain unchanged and the temporary file is cleaned up. This is an archive-integrity safeguard only; it does not change signal strategy, market-data, Order Flow, or execution logic. The local retained archive and raw-event OOS validation remain outstanding.


## C32 — Granular causal structure-zone evidence (in progress)

### Finding
The candle structure engine already emits separate closed-candle fields for bullish/bearish FVGs, order blocks, breaker blocks, ATR-padded support/resistance and premium/discount. The method registry exposed only one combined `zone_location` vote, so the report could not distinguish which structure zone was actually touched or reclaimed. Treating each correlated zone as another live score vote would inflate confluence without evidence.

### Change on `feat/explicit-structure-zone-method-evidence-20261127`
- Add separate registry diagnostics for fair-value-gap zone touches, order-block overlaps, breaker-block reclaims, support-zone touches, resistance-zone touches and premium/discount location.
- Zone-touch/overlap evidence requires the latest fully closed decision price to lie inside a finite, positive, correctly ordered zone. These are not called retests because the registry context does not compare the prior close to prove a transition into the zone. Breaker evidence requires a close beyond the corresponding breaker boundary. Premium/discount evidence records the latest structure range and equilibrium used by the existing structure calculation.
- Every new method is tagged `CLOSED_OHLC_STRUCTURE`, `UNWEIGHTED_DIAGNOSTIC_ONLY` and `counts_for_baseline=false`.
- Preserve the existing single combined `zone_location` baseline reason, legacy raw score, category-balanced score, signal threshold, Order Flow gate, entry selector and all execution safety rules.
- No OHLCV candle volume is interpreted as bid/ask or aggressor flow; no new indicator parameters are introduced.

### Deterministic validation
- Add BUY and SELL fixtures for FVG/OB touches, breaker reclaim, support/resistance touch and premium/discount location.
- Assert the granular methods remain diagnostics, do not enter category-balanced votes and do not change legacy raw confluence.
- Add malformed, reversed, non-finite and untouched-zone negative coverage.

### Next exact steps
1. Run focused `test_signal_methods.py`, full Backend CI on Python 3.12 and 3.14, schema/compile and Web checks.
2. Review the complete diff for method-ID consistency, accidental score changes, secrets and execution-path changes; create a PR against latest `main`.
3. Merge only after all relevant checks pass, then verify the merge commit and post-merge CI.
4. Keep these methods diagnostic-only until matched chronological raw-event OOS/ablation evidence supports any scoring use.
5. Continue the separate retained-local-archive blocker: no real raw-event OOS metrics can be reported until the local Spot archive is supplied and its receive-time coverage passes replay eligibility.


### C32 PR verification update — 2026-11-27
- PR [#318](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/318) was opened against latest `main` base `2725d6ff217125974518d73bdfdb036b2f19b241`.
- The first CI attempt exposed a malformed escaped-newline test import during collection. The import was corrected on the feature branch; the failed run was not treated as a pass.
- The first corrected head passed **692 tests on Python 3.12** and **692 tests on Python 3.14**. After refining method names to say zone touch/overlap rather than claiming a prior-close retest, final-head Backend CI [#45965333915](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45965333915) and Backend/Web CI [#45965333648](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45965333648) passed **692 tests on Python 3.12**, **692 tests on Python 3.14**, compile/schema checks and Web syntax checks.
- Full diff scope remains four intended files: method registry, its deterministic tests, automation progress and Order Flow roadmap. No secrets, provider changes, score changes, order-placement paths or live-trading enablement were added.
- This pre-merge status was superseded by the C32 merge and post-merge verification entry below. Final reviewed PR head: `97969545359b350ee42839b93f1c2acaa5b06f7a`.


### C32 merge and post-merge verification — 2026-11-27
- PR [#318](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/318) was squash-merged as `980ca0b68b2c137f6bd0b1fde827730b87c5d5da`.
- The merged change adds six diagnostic-only methods: FVG zone touch, order-block zone overlap, breaker-block reclaim, support-zone touch, resistance-zone touch and premium/discount location. The legacy baseline `zone_location` vote and live score are unchanged.
- PR and final-head checks passed **692 tests on Python 3.12** and **692 tests on Python 3.14**, plus compile/schema and Web checks.
- Main was verified at merge commit `980ca0b68b2c137f6bd0b1fde827730b87c5d5da`. Post-merge Backend CI [#45965931186](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45965931186) and Backend/Web CI [#45965931064](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45965931064) passed **692 tests on Python 3.12**, **692 tests on Python 3.14**, compile/schema and Web checks. Telegram update workflow [#45965931157](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/45965931157) passed.
- These methods are exposed under signal `strategy_evidence.diagnostic_only` but remain excluded from live scoring and category-balanced votes. They are observations, not calibrated independent predictors.
- C32 is a method-observability/registry improvement, not a predictive-performance milestone. The local retained Spot raw-event archive remains unavailable to this runtime; no raw-event OOS, CVD uplift, win-rate improvement or profitability claim is made.

### Next core-signal work
1. Obtain a bounded local Binance Spot raw-event archive using the documented exporter, inspect manifest/capture gaps and validate receive-time checkpoints.
2. Run the existing matched same-fold candle-only, AGGRESSOR_ONLY, L2_ONLY, COMBINED, CVD_DIVERGENCE_ONLY and COMBINED_CVD comparisons; report sample/coverage and full risk-adjusted metrics.
3. Continue improving the causal method registry only where precise source data, tests and measurable incremental value exist. Keep all new methods diagnostic-only until evidence justifies otherwise.
4. Keep USDⓈ-M HTTP 451 as a provider access blocker, Futures Order Flow unsupported, and COIN-M unsupported until separately verified.


## C33 — Session-scoped depth-event replay identity (2026-11-28)

Depth snapshots and diff-depth updates are now de-duplicated within their stream session, not globally by update ID. Binance depth update IDs may overlap a previous capture session at reconnect/bootstrap; replay must preserve the new session's REST snapshot and first diff because the prior book is intentionally invalidated at the session boundary. Aggregate-trade IDs remain globally de-duplicated per symbol so reconnect duplicates cannot double-count inferred aggressor delta/CVD. Capture-gap markers remain permanent replay vetoes. The change is replay-only and leaves live scoring and execution gates unchanged; deterministic same-update-ID reconnect coverage and CI verification are pending.


### C33 merge verification — 2026-11-28

PR [#322](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/322) merged to `main` as `84db025352679dcf46dad585cf254cc60f4c1782`. PR and post-merge CI passed **693 tests on Python 3.12** and **693 tests on Python 3.14**, plus compile/schema and Web checks. The replay now retains a new stream session's depth snapshot and diff even when their update IDs overlap the preceding session, while aggregate-trade IDs remain de-duplicated across sessions. This is data-integrity/replay correctness only, not predictive uplift.

The latest independently verified scheduled live smoke run (2026-11-28, run `46127980928`) discovered 1,381 eligible Spot pairs and completed a rotating 20-pair sample with 20 WAIT, no Spot provider errors, and one independent USDCUSDT aggTrade + sequence-valid L2 probe READY. Its CVD remained bounded since stream seed. USDⓈ-M returned HTTP 451 before discovery; COIN-M remains unsupported. No local retained Spot archive was found in the Library, so raw-event OOS and order-flow ablation metrics remain unverified.

Next core work: validate a real retained Spot archive and run same-fold cost-adjusted ablations; separately audit the existing bounded USDⓈ-M capture/derivatives modules for integration into the Futures signal engine, with public-provider access and Futures replay tests as hard requirements.

## C34 — USDⓈ-M Order Flow signal gate (2026-11-29, merged PR #325)

- PR [#325](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/325) squash-merged to `main` as `afa24febc995757eadea9a40076c8ebb00b5bb5f`. Pre-merge CI passed 709 tests on Python 3.12 and 709 on Python 3.14, schema validation passed, and the Web check passed. Main contains the merge commit. The available connector returned no post-merge status contexts; do not claim a separate post-merge Actions run.

- Futures candle candidates now require their own live USDⓈ-M aggTrade + sequence-validated L2 snapshot before a directional signal can be emitted.
- The Futures manager retains its five-stream cap but adds on-demand LRU leases for any active symbol discovered by the USDⓈ-M exchange metadata adapter. A leased stream cannot be evicted; if all five slots are leased, the request returns explicit NOT_READY. LRU eviction now waits for pending recorder tasks and drains the full per-symbol raw-event queue; a persistence failure blocks eviction and retains queued events. Deterministic tests cover a 300-event backlog and a failed-persistence retry.
- The gate validates buyer-is-maker aggressor delta, a 60-second observed (not proven complete) trade window, depth freshness/sequence, top-20 quote depth, spread and directional agreement between delta and L2.
- MARKET entry references the current best ask/bid, respects PRICE_FILTER tick size and orderTypes, records lot/notional constraints, and screens estimated spread + taker fee + slippage. LIMIT fills are not modeled; a failed MARKET gate is WAIT.
- Futures HTTP 403/418/429/451 is now preserved through the WebSocket stream and classified as provider failure, not a successful WAIT.
- Remaining explicit gaps: no Futures CVD/full-session delta; open-interest REST context is not integrated into signal eligibility; forceOrder is a sample only; no Futures LIMIT fill model; COIN-M unsupported.
- Live provider limitation: latest inspected Actions run (2026-11-28, run 46127980928) received HTTP 451 from USDⓈ-M exchangeInfo. No live Futures integration claim is made until a reachable public-provider run succeeds.
- See `docs/BINANCE-ORDER-FLOW-CAPABILITY-MATRIX.md` and `docs/USDM-FUTURES-SIGNAL-ENGINE.md`.

## C35 — USDⓈ-M eligible-universe hardening (2026-11-29, merged PR #327)

- PR [#327](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/327) squash-merged to `main` as `940b01486f112915397bd389489b12381489197a`. Backend CI passed 714 tests on Python 3.12; Backend/Web CI passed 714 tests on Python 3.12 and Python 3.14 and `web-check` passed. Main contains the merge commit. No separate post-merge status context was returned.

- Live Binance exchangeInfo schema review showed active `PERPETUAL` rows can include `underlyingType=INDEX`, `underlyingType=PREMARKET`, and quote assets outside the Futures signal engine's USD-equivalent cost model (`BTC`, `USD1`, `U`, etc.). C34's initial filter admitted these rows to the symbol map even though some would later be rejected at the MARKET gate.
- Tighten discovery to `status=TRADING`, `contractType=PERPETUAL`, `underlyingType=COIN`, and quote asset `USDT` or `USDC`; persist the underlying type/subtype metadata and recheck the same contract class at the entry gate.
- Deterministic fixtures cover index, premarket, dated, non-trading, unsupported-quote and missing-underlying rows. This is a correctness filter, not a static shortlist.
- Binance connector's exchangeInfo response was timestamped 2026-11-28 07:48:36 UTC and therefore stale by about 23.8 hours at inspection; it showed 8 active perpetual rows outside the supported class/quote filter, but no current universe count is claimed from that cached metadata.
- Independent read-only Binance connector spot check did return current BTCUSDT aggTrades (1,000 events), REST L2 top-20, mark/index/funding and OI timestamps on 2026-11-29. This confirms connector access only, not QUANTNEX's GitHub-runner runtime; the runner's USDⓈ-M exchangeInfo remains HTTP 451.


## C36 — USDⓈ-M session-scoped depth archive and causal replay (2026-11-29, PR validation pending)

### Finding
The USDⓈ-M stream built a valid in-memory L2 book from a REST snapshot and Futures `pu`-linked diffs, but only the diff events were archived. A retained raw-event export therefore lacked the REST snapshot anchor needed to reconstruct the book. In addition, the shared event table's uniqueness key excludes stream-session ID, so a depth update ID reused after reconnect could be mistaken for a global duplicate.

### Changes on `feat/usdm-orderflow-archive-replay-c36-20261129`
- Normalize and archive each REST depth snapshot with its original `lastUpdateId`, receive-time timestamp, REST source and current stream-session ID before applying buffered diffs.
- Scope depth snapshot and depth-diff event keys to `session_id:update_id`, preserving identical exchange update IDs from distinct reconnect sessions in the existing unique-key schema.
- Harden Futures raw-event validation for session-scoped snapshots/diffs and explicit aggregate-trade `REST_GAP_BACKFILL` provenance.
- Add a receive-time replay engine for archived USDⓈ-M events. It computes aggressor delta/CVD, optional UTC session delta from an explicit first-trade anchor, session-global trade deduplication, conflict detection, optional gap-backfill recovery and snapshot-bridged `pu`-validated L2 metrics.
- Keep replay-only metrics out of live signal scoring. The current Futures signal gate still uses observed rolling 60-second delta and L2; no CVD/full-session claim is added to live signal output.
- Add deterministic tests for known CVD/session arithmetic, cross-session duplicate IDs, unrecovered and backfilled gaps, UTC rollover, depth snapshot bridge, `pu` gap invalidation, same-ID reconnect rebootstrap, missing snapshots, conflicting duplicates and recorder provenance.

### Validation status
- PR CI and full diff review are pending. No local test run is claimed because this runtime cannot clone the GitHub repository; use the repository's PR Actions checks as the executable validation source.
- Live USDⓈ-M provider verification remains blocked by the GitHub runner's previously observed HTTP 451. This phase does not treat provider restriction as WAIT or as a successful live Futures scan.
- The archive can replay a gap only when explicit REST backfill rows exist. A production REST gap-backfill collector and live CVD/session-delta integration remain follow-up work.
- No OOS profitability, win-rate or predictive improvement is claimed.

### Next exact steps
1. Run Backend CI, Backend/Web CI on Python 3.12 and 3.14, compile and schema checks; fix any failures before review.
2. Review the complete PR diff for receive-time ordering, session-scoped event keys, recorder compatibility, replay fail-closed behavior and no execution-path changes.
3. Merge only after all required checks pass and mergeability/base are verified; then verify main and post-merge CI.
4. Add a bounded Futures REST aggTrade gap-backfill collector with rate-limit and UTC-anchor coverage tests; retain explicit provenance and fail closed on incomplete backfill.
5. Run real retained Futures archive replay and matched chronological, cost-adjusted ablations only after a reachable public provider run and sufficient raw-event coverage.


## C37 — Bounded USDⓈ-M aggTrade backfill and live CVD continuity (2026-11-30, PR/CI validation pending)

- Add a public-only `/fapi/v1/aggTrades` collector using inclusive `fromId` pages, exact ID continuity, a maximum of 5,000 rows/five pages and a shared one-request-per-second throttle. No API key is required.
- Probe the first aggregate trade at or after UTC midnight using `startTime` only. Do not combine `startTime` with `fromId`; the official endpoint documents those as separate query modes and a maximum page size of 1,000. [Binance USDⓈ-M Compressed/Aggregate Trades List](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Compressed-Aggregate-Trades-List)
- Treat the first trade ID as an anchor only. A full UTC session prefix is accepted only when every aggregate ID from the anchor through the current stream head fits the explicit 1,000-trade bootstrap cap and every trade timestamp belongs to the requested UTC date. Otherwise session delta stays unavailable; no partial prefix is presented as complete.
- On a live trade-ID gap, request the missing inclusive IDs only, normalize with buyer-is-maker semantics and `REST_GAP_BACKFILL` provenance, then apply the backfill plus the observed successor to the CVD state. The existing replay can consume the persisted rows.
- Preserve HTTP 418/429/403/451 and retry/used-weight diagnostics. A per-event-loop shared cooldown applies the provider Retry-After deadline to all active Futures symbol streams; a conservative 60-second cooldown is used when the header is absent. Do not retry immediately or rotate hosts after a rate-limit/provider block.
- Mark the live rolling 60-second trade window `INCOMPLETE_TRADE_ID_GAP` or `OUT_OF_ORDER_TRADE_ID` until the sequence is repaired. The Futures signal gate's exact coverage contract therefore rejects incomplete trade flow.
- This does not change Futures score calibration, entry choice, fees, order placement or live signal threshold. CVD/session values are provenance/continuity diagnostics, not independently predictive votes.
- Limits: 48-hour conservative session-anchor age, 1,000-trade session bootstrap cap, 5,000-trade gap recovery cap, bounded page count and a shared 1-second REST request interval. A provider block or oversized gap remains a hard incomplete state.
- Live USDⓈ-M remains unverified on the GitHub runner because the latest scheduled run returned HTTP 451 at exchangeInfo. COIN-M remains unsupported. No OOS profitability claim is made.


## Live smoke checkpoint — 2026-11-30
- Scheduled run [#18](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46394543182) completed successfully on main commit 5c66b34.
- Dynamic Spot exchangeInfo discovered 1,381 eligible pairs; 20 rotating Spot pairs loaded and all returned WAIT below the required 8/10 candle-confluence threshold. No live directional signal was generated.
- The independent BTCUSDT Spot Order Flow probe reached READY with 1,000 observed aggTrades, sequence-valid L2, delta ratio +0.6504, spread 0.001685 bps and depth imbalance +0.02599. CVD remained scoped since the stream seed.
- USDⓈ-M exchangeInfo returned HTTP 451 from the runner; no Futures live universe scan completed. The workflow's green conclusion is not evidence of Futures availability or signal profitability.


## C38 — USDⓈ-M stream/replay parity fixture (2026-12-01)

The live Futures stream and offline causal replay now receive a shared deterministic integration fixture on the C38 branch. The fixture starts from a live aggTrade after UTC midnight, proves the session-start anchor and full prefix, then skips an aggregate-trade ID and recovers it through the bounded REST collector. It replays the actual normalized events queued by the stream and compares live CVD/session delta against replay, including final trade ID and continuity. Hand-computed aggressor delta is +2 quantity and quote delta is +210; duplicate handling and both backfill recovery transitions are asserted. The fixture uses a fake HTTP client and fixed UTC clock; it does not connect to Binance or affect live scoring.

This is a cross-component accounting/continuity check, not a predictive-performance result. PR #332 final-head CI and full diff review passed; it was squash-merged and post-merge checks passed (see verification below). USDⓈ-M public runner access remains HTTP 451, COIN-M is unsupported, and Futures LIMIT fills plus cost-adjusted chronological OOS/paper evidence remain outstanding. Do not use CVD/session delta as a predictive vote based only on this parity test.


### C38 first-head PR validation — 2026-12-01

PR [#332](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/332) first head `076946f5e9cb556c7af7d8e322f782dad0b710f3` passed Backend CI and Backend/Web CI: Python 3.12, Python 3.14 and Web checks all succeeded. The compare against main was 3 ahead / 0 behind with only the stream integration test and the two progress documents changed. GitHub reported the PR clean and mergeable. The documentation-updated final head `4ae849ea06f6f4af6b2793cf484f8a0b6b480b30` also passed Backend CI and Backend/Web CI, then PR #332 was merged and post-merge checks passed (see below). No production signal, order-placement or scoring behavior changed.


### C38 merge and post-merge verification — 2026-12-01

PR [#332](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/332) merged to main as `bf58163dc2611ae25b296fc235b6b34e859b4891`. Final PR-head Backend CI [#46596619798](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46596619798) and Backend/Web CI [#46596619827](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46596619827) passed. Post-merge Backend CI [#46596886289](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46596886289), Backend/Web CI [#46596886297](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46596886297), and Telegram update notification [#46596886231](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46596886231) passed. The only code change is a deterministic stream/replay parity test; live signal scoring and execution remain unchanged.

Next: extend parity through a second reconnect and UTC rollover; then validate on a reachable USDⓈ-M public provider and a retained raw-event archive. Do not use CVD/session delta as a predictive vote without cost-adjusted, chronological OOS/ablation evidence. HTTP 451, COIN-M, Futures LIMIT fills and raw-event OOS remain explicit limitations.



## C39 — USDⓈ-M reconnect and UTC-rollover stream/replay parity (2026-12-02)

C39 adds a deterministic regression for the remaining multi-session continuity boundary. The fixture drives one live stream state through three distinct WebSocket session IDs, completes a first-day UTC session prefix, crosses midnight, then simulates both a rate-limited new-day anchor (HTTP 429 with Retry-After) and an empty new-day anchor response. It reconnects again on the same UTC date to prove that a failed anchor is not retried on every reconnect and that the previous day's anchor is never reused.

The captured normalized events are replayed through the causal USDⓈ-M replay engine. Hand-computed quantity CVD is 0 (+2 -1 +3 -4) and observed quote delta is +9 (+200 -101 +306 -396). The expected final trade ID is 103; symbol-global CVD remains continuous, while new-session delta remains null/incomplete because no complete day-two anchor was proven. The test is deterministic, uses a fixed UTC clock and fake REST responses, and makes no live network request.

This is accounting/continuity evidence only. It does not make CVD/session delta a predictive vote, change the Futures live signal gate, add LIMIT execution, enable orders or demonstrate profitability. The first CI attempt found a separate pre-existing anchor fixture that had aged beyond the collector's 48-hour window; that fixture now pins its UTC clock and uses a session date within the documented window. The corrected test-bearing head passed Backend CI [#46833676932] (752 passed, Python 3.12, compile/schema) and Backend/Web CI [#46833676930] (752 passed on Python 3.12 and Python 3.14; Web checks passed). A docs-only final-head commit is being checked again before merge.

### Latest live smoke checkpoint — 2026-12-01
- Scheduled run [#46702672851](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46702672851) completed successfully on main commit `9d8aae9db2dbedbeec930034d88fac50d37e179e`.
- Binance Spot `exchangeInfo` discovered 1,385 eligible pairs. The rotating 20-pair Spot sample loaded successfully and returned 20 WAIT results; no provider errors or live directional signals were reported.
- CKBTRY reached 8/10 candle confluence but remained WAIT because the execution layer found no safe MARKET entry or technically justified LIMIT retracement under spread/liquidity/cost constraints. This is a useful example of the execution veto remaining active rather than forcing a signal.
- One USDCUSDT Spot Order Flow probe reached READY with 1,000 observed aggTrades and sequence-valid L2: delta ratio -0.3419, spread 0.09993 bps, depth imbalance -0.3086. CVD scope is since state seed, not complete UTC-session coverage.
- USDⓈ-M exchangeInfo returned HTTP 451 from the GitHub runner; no live Futures universe scan completed. The successful workflow conclusion means the smoke job handled the provider restriction without a fatal job error; it is not evidence of live Futures availability or profitability.



### C39 merge and post-merge verification — 2026-12-02

PR [#334](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/334) merged to `main` as `fb89487355419bb07750d83051f5c81595f508ca`, and the fetched main branch ref matched that SHA. Final PR-head Backend CI [#46833987087](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46833987087) and Backend/Web CI [#46833986929](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46833986929) passed. Post-merge Backend CI [#46834184139](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46834184139), Backend/Web CI [#46834184169](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46834184169), and Telegram notification [#46834184266](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46834184266) also passed. Both Python versions reported 752 tests passed. C39 changes only deterministic tests and documentation; no signal scoring or execution behavior changed.


## C40 — USDⓈ-M receive-time raw archive loader for causal replay (2026-12-02)

The USDⓈ-M raw recorder previously exposed only an exchange-event-time query. That is insufficient for a receive-time replay window containing a late REST gap-backfill row: the row's exchange timestamp may precede the live successor even though the backfill became available later. Spot already has a separate receive-time loader; C40 brings equivalent bounded semantics to the USDⓈ-M archive.

- Add a receive-time query that filters on `received_at_ms`, reports `total_count`, `returned_count` and `truncated`, and returns the newest bounded subset in chronological receive order. The event-time loader remains unchanged.
- Test persistence into the actual `OrderFlowMarketEvent` table with a late backfill predecessor, a live successor and later events across three stream sessions/UTC rollover.
- Replay the loaded archive with an explicit first-day UTC anchor; assert hand-computed quantity CVD 0, quote delta +9, one recovered trade-ID gap, final ID 103 and unavailable new-day session delta without a complete anchor.
- Truncation and invalid symbol/time/limit arguments are covered. This remains research/archive functionality only; replay is not wired into live signal eligibility.
- Code-bearing PR-head Backend CI [#46834872902](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46834872902) passed compile/schema and 757 tests on Python 3.12. Backend/Web CI [#46834873179](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46834873179) passed 757 tests on Python 3.12 and 3.14 plus Web checks. A docs-only final-head update is being rechecked before merge. USDⓈ-M GitHub-runner access remains HTTP 451, COIN-M remains unsupported, and no OOS profitability result is claimed.


## C41 — USDⓈ-M receive-time archive replay CLI (2026-12-02)

The C40 recorder change exposed a bounded receive-time query, but there was no supported operator path to replay that local archive. C41 adds a research-only CLI:

```bash
cd backend
python replay_usdm_order_flow_archive.py --symbol BTCUSDT \
  --start 2026-12-01T00:00:00Z --end 2026-12-02T00:00:00Z \
  --output exports/BTCUSDT-usdm-replay.json
```

Optional UTC session completeness checks require both `--session-start-trade-id` and `--session-date-utc YYYY-MM-DD`. Supplying only one is an error. Without the pair, CVD is seeded from the first retained trade and no full-session delta is asserted.

The CLI:
- Reads the local USDⓈ-M archive by receive time; it does not connect to Binance or call a live provider.
- Rejects truncated or count-inconsistent query results, unknown time basis, empty ranges, mixed market/symbol data, out-of-window events and invalid session anchors.
- Emits the raw normalized events plus replay CVD, aggressor delta, trade-ID integrity/backfill, stream sessions, UTC session-delta completeness and sequence-validated L2 metrics.
- Always labels archive coverage `BOUNDED_LOCAL_CAPTURE_NOT_PROVEN_COMPLETE`, even when the query itself is not truncated. It does not turn local query completeness into an exchange-capture guarantee.
- Writes JSON atomically without overwriting an existing path.

Deterministic test fixture expectation: quantity CVD 0, observed quote delta +9, one REST gap recovery, final aggTrade ID 103 across three stream sessions; next-day UTC session delta remains unavailable without a complete second-day anchor. This is replay accounting only, not a valid signal or a predictive-performance result.

No live signal eligibility, scoring, thresholds, exchange discovery, order execution, fees, funding, fills or paper/live permissions change. The CLI does not solve the GitHub runner's USDⓈ-M HTTP 451 restriction, the seven-day archive retention limit or the absence of a coverage-audited historical dataset. The next research step is to synchronize candles, aggTrades and L2 by receive time, identify capture gaps, and only then run cost-adjusted chronological OOS/ablation evaluation.


## C41 merge and post-merge verification — 2026-12-02

- PR [#336](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/336) was squash-merged as `638966cd3541602dde1160151f788366b442412a`; `main` was verified at the same SHA.
- PR-head Backend/Web CI passed 766 tests on Python 3.12 and 3.14 plus Web checks. Post-merge Backend CI passed; post-merge Backend/Web CI passed 766 tests on both Python versions plus Web checks. Telegram Update Notifications completed successfully.
- This is a replay-operator capability only. It does not connect historical order-flow replay to the live signal engine or establish predictive value.

## C42 — next signal-quality checkpoint

The live Spot scanner already refreshes Binance's full eligible Spot universe dynamically and rotates 20 symbols per 180-second default cycle when Auto Signals is enabled with Telegram connected. At the last verified 1,385-pair count, nominal rotation is about 70 cycles / 3.5 hours plus network and stream warm-up time. Do not raise throughput without rate-limit and latency evidence.

The current `build_signal` historical-candle override is explicitly candle-only unless historical aggressor trades and synchronized L2 are supplied. Therefore C42 must build a receive-time-aligned research dataset that joins closed candles, aggTrades and sequence-valid L2 at the same decision boundary, with capture gaps and stream seeds preserved. Then exercise the full long/short decision path with deterministic replay fixtures and run chronological, cost-adjusted OOS ablations. Keep the default `COMBINED` delta+L2 gate and `LEGACY_RAW` confluence unchanged until measured evidence supports a calibrated alternative. USDⓈ-M remains manual/MARKET-only pending provider reachability and a validated LIMIT fill model; COIN-M remains unsupported.


## Phase C42 — synchronized Spot candle/order-flow replay at the signal boundary (PR #338 open; CI pending)

Branch: `feat/spot-synchronized-replay-signal-c42-20261202`, based on main `8fd728558bf26389e9371546f3c6977afd529c12`.

### Research join contract

- New module: `backend/app/signal_research_dataset.py`.
- Input is a chronological closed-candle window plus receive-time checkpoints emitted by `replay_spot_order_flow_events`; both must refer to the same Binance Spot symbol.
- For each candle, select only the latest checkpoint whose `decision_at_ms` is at or before that candle's close. A later checkpoint is never eligible, even if it is otherwise valid.
- Require a fresh boundary match (2 seconds default, maximum 5 seconds), matching symbol/market, `RAW_EVENT_REPLAY`, `RECEIVED_AT_MS`, completed receive-time bucket, contiguous aggTrade state from a stable CVD seed, non-regressing trade IDs, no capture-gap marker, sequence-validated depth, consistent depth update ID, fresh trade/depth event times and explicit Binance buyer-is-maker aggressor provenance.
- The output explicitly says `archive_coverage_complete=false`, `coverage_is_complete=false`, and `session_delta_is_full_session=false`. It does not infer bid/ask executed volume or CVD from candle volume.
- The latest snapshot is withheld unless every candle supplied to the join is aligned and the latest candle boundary is fresh at the requested decision time.
- The normalized replay snapshot can be passed to the existing `build_signal` path through `candles_override`, `order_flow_override` and `order_flow_mode_override=RAW_EVENT_REPLAY`. This is a research/test entry point, not the live provider path.

### Deterministic end-to-end evidence being added

- Raw-event fixtures use Binance-shaped Spot aggTrade buyer-is-maker flags and a REST depth snapshot bridged by a contiguous diff update.
- Long and short cases pass replay-derived aggressor delta and sequence-validated depth through the actual signal decision function and verify the full signal/entry payload.
- Negative cases verify contradictory delta veto, raw capture-gap veto, depth sequence-gap veto, stale trade rejection, future-checkpoint exclusion and stale candle-boundary rejection.
- Fixture results are synthetic test/replay outcomes only. They do not establish a live trade, full-session coverage or strategy performance.

### CI feedback and fixture correction

- The first PR head failed three newly added end-to-end tests (770 other backend tests passed). The test execution context supplied half-tick quotes, which the existing Binance PRICE_FILTER correctly vetoed before Order Flow ran.
- The fixtures now source bid/ask, mid, spread and side depth from the replayed sequence-validated book and use tick-aligned quotes. Production decision rules are unchanged. CI rerun is pending on the updated PR head.

### Limitations and next research phase

- The current fixture validates one aligned decision boundary. It is not a multi-day retained archive and is not a chronological walk-forward dataset.
- The live Spot collector still has bounded stream/archive retention and cannot prove complete exchange capture. The signal gate continues to require the live stream's own freshness and sequence gates.
- USDⓈ-M public exchangeInfo remains HTTP 451 on the inspected GitHub runner; its separate signal path remains MARKET-only pending validated LIMIT fill modelling. COIN-M is unsupported.
- Next: build a multi-minute/multi-session archive dataset with stable receive-time checkpoints and explicit UTC rollover; measure full-window coverage; run candle-only, aggressor-only, L2-only and combined ablations with fees, spread, slippage and limit non-fill/partial-fill assumptions. Do not claim predictive uplift until chronological out-of-sample results support it.
