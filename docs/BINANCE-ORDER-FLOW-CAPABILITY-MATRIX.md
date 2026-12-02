# Binance Order Flow Capability Matrix

This matrix separates observed exchange data from derived metrics and from unsupported or incomplete features. It reflects the current QUANTNEX adapters, not a claim that every Binance market is continuously streamed.

| Capability | Binance Spot | Binance USDⓈ-M Futures | Binance COIN-M Futures |
|---|---|---|---|
| Dynamic eligible-symbol discovery | Verified via Spot `exchangeInfo` | Adapter filters `TRADING` `PERPETUAL` + `underlyingType=COIN` + quote `USDT`/`USDC`; excludes INDEX/PREMARKET and unsupported quote assets. GitHub runner currently HTTP 451 | Unsupported |
| Closed OHLCV candles | Supported | Supported by separate Futures kline adapter | Unsupported |
| Aggregate trades | Public aggTrade stream | Public aggTrade stream | Not implemented |
| Aggressor-side delta | Buyer-is-maker semantics; observed trade stream | Buyer-is-maker semantics; observed rolling 60-second stream window | Not implemented |
| Full quoted bid/ask executed volume | Not provided by aggTrade; do not infer from candles | Not provided by aggTrade; do not infer from candles | Not implemented |
| L2 order book | REST snapshot + diff-depth stream with sequence validation | REST snapshot + diff-depth stream with snapshot bridge and continuous `pu` chain; REST bootstrap snapshots and session-scoped diffs are archived for causal replay | Not implemented |
| Top-of-book spread/depth/imbalance | Derived from sequence-valid quoted L2 | Derived from sequence-valid quoted L2; used by Futures MARKET gate | Not implemented |
| CVD | Spot state-seeded CVD and replay checkpoints; completeness depends on capture continuity | Live stream tracks CVD since a contiguous seed; bounded REST ID-gap recovery (≤5,000 IDs) restores continuity only after exact contiguous backfill. UTC-session prefix is live-complete only when the midnight anchor through stream head fits the 1,000-trade bootstrap cap; otherwise session delta remains unavailable. Not a scoring vote | Not implemented |
| Session delta | UTC session only when full raw-event coverage is proven; otherwise unavailable/partial | Live snapshot exposes UTC session delta only after first-trade-at/after-midnight anchor plus complete contiguous prefix (≤1,000 trades); otherwise unavailable. Replay still requires explicit anchor and complete archive coverage | Not implemented |
| Footprint buckets | Built from archived Spot raw events with explicit provenance | Futures raw event archive/footprint route exists; coverage is observed archive only and not a full-session guarantee | Not implemented |
| Absorption/exhaustion | Derived proxies only when trade and L2 evidence are available; not independently predictive | Not integrated into Futures signal gate | Not implemented |
| Mark/index/funding | Not applicable to Spot | Public mark-price stream provides current mark/index/funding context; context only | Not implemented |
| Open interest | Not applicable | Separate public REST adapter exists; not yet integrated into Futures signal eligibility/scoring | Not implemented |
| Liquidations | Not applicable | Public forceOrder sample; not total market liquidations | Not implemented |
| Adaptive MARKET/LIMIT selection | Spot signal path has cost-aware MARKET/LIMIT selection and paper-only references | MARKET-only gate in current phase; no validated LIMIT fill/partial-fill model, so failure returns WAIT | Not implemented |
| Local causal archive replay | Spot raw-event archive export/replay tooling | Receive-time archive query plus research-only replay CLI; replay is not signal eligibility | Unsupported |
| Concurrent stream coverage | Bounded on-demand Spot LRU manager | Bounded on-demand Futures LRU manager, max 5 active streams | Unsupported |

## Provenance and safety rules

1. Binance aggTrade `m=false` means the buyer was taker (aggressive buyer) and the seller was maker; `m=true` means the buyer was maker and the seller was taker (aggressive seller). The signal-side volume interpretation is therefore aggressive buy for `m=false` and aggressive sell for `m=true`.
2. Aggressor-side delta is not consolidated venue-wide bid/ask volume. L2 quoted depth is a separate observation.
3. OHLCV volume is never substituted for buyer/seller trade volume.
4. A depth sequence gap invalidates the book until a new REST snapshot bridge and continuous sequence are established.
5. Futures rolling 60-second delta is marked `OBSERVED_STREAM_WINDOW_NOT_PROVEN_COMPLETE`; it is not CVD or full UTC-session delta.
6. Futures liquidation data is a sample of public forceOrder messages and must not be described as total market liquidation volume.
7. Missing/stale/cross-market data, poor spread/depth, conflicting aggressor/L2 direction, invalid exchange filters or a provider restriction must not be converted into a directional signal.
8. The USDⓈ-M live signal gate currently requires aligned aggressor delta and L2 imbalance, spread <= 10 bps, and at least 5,000 quote units on each side. These are inherited conservative execution guards, not a measured Futures profitability threshold.
9. USDⓈ-M MARKET costs use a 10 bps/side taker-fee placeholder and 2.5 bps/side slippage placeholder plus observed spread. Replace these with the user's actual fee tier and calibrated slippage before any future execution consideration. No real order placement is enabled.
10. USDⓈ-M replay can compute CVD since a contiguous seed and UTC session delta only from an explicit session-start trade ID; the live signal snapshot still exposes only its observed rolling 60-second window.\n11. Futures REST depth snapshots are archived with receive-time provenance and session-scoped event keys; diff-depth events use the same session-scoped identity so update IDs reused after reconnect are not globally collapsed.\n12. C37 adds a bounded public `/fapi/v1/aggTrades` REST collector for inclusive ID-gap recovery (maximum 5,000 IDs/five pages) and UTC session-prefix bootstrapping (maximum 1,000 IDs). HTTP 418/429/403/451 establishes a shared per-event-loop Retry-After cooldown across Futures streams; incomplete ranges remain ineligible.\n13. Integrated open interest, adaptive LIMIT fills and COIN-M remain explicit gaps.

## Live verification status

- Latest inspected scheduled run: 2026-11-30, run ID 46394543182.
- Spot exchangeInfo returned 1,381 eligible pairs; the rotating candle smoke sample loaded 20/20 successfully. All 20 returned WAIT below the 8/10 threshold; no live directional signal was generated.
- One independent BTCUSDT Spot Order Flow probe reached READY with 1,000 observed aggregate trades and sequence-validated L2 (delta ratio +0.6504, spread 0.001685 bps, depth imbalance +0.02599). CVD scope was since the stream seed, not a full-session proof.
- USDⓈ-M exchangeInfo returned HTTP 451 from the GitHub runner. No Futures live universe or live Futures signal scan was completed. This is a provider restriction, not WAIT or evidence of a functioning live Futures pipeline.
- Binance connector read-only spot check on 2026-11-29 returned 1,000 BTCUSDT aggTrades, a 20-level REST book, fresh mark/index/funding and OI responses. The 1,000-trade sample (07:34:38–07:37:03 UTC) had 61.532 BTC aggressive-buy volume and 45.243 BTC aggressive-sell volume (delta +16.289 BTC, ratio +0.1526); this is a bounded sample, not complete CVD/session delta. Its exchangeInfo payload had `serverTime=2026-11-28T07:48:36Z` (~23.8 hours old), so no current universe count is inferred from that cached metadata. Connector access does not verify QUANTNEX's GitHub-runner runtime.
- Deterministic tests are not a substitute for public-provider verification or chronological cost-adjusted OOS/paper evaluation.


## C37 live Futures continuity boundary

The USDⓈ-M stream now maintains a separate aggTrade CVD state. A gap triggers a bounded inclusive `fromId` recovery request; missing rows plus the observed successor are applied in exchange-ID order. A 418/429/403/451 response, oversized range, incomplete page or invalid sequence leaves CVD incomplete. The live signal gate rejects the trade-flow snapshot while that gap or an out-of-order ID remains unresolved.

The stream probes the first aggTrade at/after UTC midnight using `startTime` only. The probe is not itself session coverage. Session delta becomes available only if the entire anchor-to-current prefix is retrieved (maximum 1,000 IDs) and every row is contiguous and belongs to the same UTC date. Otherwise the stream reports the anchor status and keeps session delta null. These continuity values are diagnostics, not an added predictive score.

The GitHub Actions runner still returns HTTP 451 for USDⓈ-M exchangeInfo, so live Futures behaviour remains unverified there. C37 backfill now shares provider cooldown across Futures streams and has deterministic recovery/rate-limit tests. Deterministic tests do not replace a reachable public-provider run or cost-adjusted out-of-sample evidence.



## Latest scheduled smoke observation — 2026-12-01

- Run [#46702672851](https://github.com/adeeshadasuniduwara/QUANTNEX/actions/runs/46702672851) completed on main commit `9d8aae9db2dbedbeec930034d88fac50d37e179e`.
- Spot `exchangeInfo` discovered 1,385 eligible pairs. The 20-symbol rotating Spot candle sample completed 20/20 without provider errors; all 20 returned WAIT below the required 8/10 threshold. CKBTRY reached 8/10 but was still vetoed because no safe MARKET entry or technically justified LIMIT retracement met execution checks.
- One independent USDCUSDT Spot Order Flow probe reached READY: 1,000 observed aggregate trades, sequence-valid L2, delta ratio -0.3419, spread 0.09993 bps and depth imbalance -0.3086. CVD is scoped since state seed only; this is not proof of full UTC-session coverage.
- USDⓈ-M `exchangeInfo` returned HTTP 451 from the GitHub runner. No live Futures universe was scanned. This provider restriction is not a WAIT result and does not establish Futures live readiness.
- The 20-symbol sample is smoke coverage only, not a full-universe scan. A green smoke workflow does not prove profitability or predictive value.


## USDⓈ-M archive replay CLI — 2026-12-02

`backend/replay_usdm_order_flow_archive.py` reads the local USDⓈ-M archive using `received_at_ms`, rejects truncated/count-inconsistent windows, and writes normalized events plus replay diagnostics. The query can be non-truncated while exchange capture coverage remains unproven. The CLI is offline/local and cannot verify live provider availability. Replay output remains `NOT_EVALUATED_REPLAY_ONLY`; it is not used by the live signal engine.


## C41 merge verification — 2026-12-02

- The local USDⓈ-M receive-time archive replay CLI merged in PR [#336](https://github.com/adeeshadasuniduwara/QUANTNEX/pull/336), commit `638966cd3541602dde1160151f788366b442412a`.
- Post-merge Backend CI and Backend/Web CI passed; Backend/Web ran 766 tests on Python 3.12 and 766 on Python 3.14, with Web checks passing. Telegram Update Notifications succeeded.
- This does not change the verified live market-type boundary: Spot automatic scanning is dynamic/rotating, USDⓈ-M live runner discovery remains HTTP 451 and signal entry is MARKET-only, and COIN-M is unsupported.


## Research-only synchronized signal replay join — C42

The Spot raw-event replay checkpoints can now be joined to supplied closed candles through \`backend/app/signal_research_dataset.py\`.

- **Verified by code/tests when CI passes:** exact symbol/market match; receive-time decision clock; latest checkpoint at or before candle close; no future checkpoint leakage; configurable boundary tolerance; stable CVD seed; contiguous aggregate-trade IDs; sequence-validated depth; freshness and provenance gates; no candle-volume substitution.
- **Signal-path integration:** normalized research snapshot is accepted by the existing Spot \`build_signal\` override path with an explicit \`RAW_EVENT_REPLAY\` data mode. It does not replace the live WebSocket manager.
- **Coverage boundary:** \`archive_coverage_complete=false\`; a bounded capture is not proof that all exchange events were retained. CVD is since capture seed, not full history. UTC session delta is only available when its separate session-start anchor is proven.
- **Not established:** a live replay signal, full-session footprint, complete historical archive, cost-adjusted OOS edge, win-rate improvement or profitability. USDⓈ-M and COIN-M capabilities are unchanged.
