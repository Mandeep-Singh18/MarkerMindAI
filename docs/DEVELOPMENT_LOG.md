# Development Log

## Phase 1 — Foundation & Delta Data Integration (2026-12-26)
- Verified installed toolchain: Python 3.12.3, Node v22.17.1, npm 11.6.2, Docker 27.5.1, Docker Compose v2.32.4, Git 2.44.0.
- Probed live Delta Exchange India public REST API (`https://api.india.delta.exchange`):
  - Filtered `/v2/products?contract_types=perpetual_futures` returns 250 perpetuals in ~0.31s.
  - Confirmed `BTCUSD` (id `27`, max leverage `200x`) and `XAUTUSD` (id `131253`, max leverage `100x`).
  - Verified ticker timestamps are Unix **microseconds** and candle times are Unix **seconds**.
  - Verified candles are returned descending (newest first) as dicts `{open, high, low, close, time, volume}`.
- Built modular monolith backend (`FastAPI`, `Pydantic`, `httpx`, `SQLAlchemy`, `Parquet`, `DuckDB`).
- Built strict OHLCV data validator with duplicate removal, gap detection, and staleness tracking.
- Built Next.js + TypeScript + TradingView Lightweight Charts Phase 1 dashboard with `PAPER TRADING ONLY` badge.
- Added automated `pytest` suite covering config safety, validator, Delta adapter, storage, DuckDB, and REST API.

## Phase 2 — Binance Secondary Data Integration & Feed Benchmarking (2026-12-26)
- Implemented public read-only `BinanceAdapter` (`https://fapi.binance.com`, zero API keys, zero orders) under `binance_usdm` exchange identity.
- Discovered live Binance USD-M perpetuals: `BTCUSDT`, `XAUTUSDT`, `PAXGUSDT` (all `TRADING`).
- Tagged `XAUTUSDT` and `PAXGUSDT` explicitly with `CRYPTO_GOLD_USDT_BASIS_NOT_SPOT_XAU` warning (tokenized crypto gold quoted in USDT, NOT spot XAU/USD; does not remove stablecoin depeg risk).
- Isolated Binance raw/processed Parquet storage under `data/raw/binance/` and `data/processed/binance/`; never merges OHLCV with Delta `ohlcv_candles`.
- Built `FeedBenchmarkService` using Python `Decimal` for prices, spreads, basis (bps & %), funding normalization, OI ratio, skew (>5s warning), staleness flags, and overlapping UTC close-price correlation.
- **Real-data anomaly caught & fixed:** Delta Exchange India `/v2/tickers/{symbol}` returns `funding_rate` in **percent units** (`"0.005"` = `0.005%` per 8h), while Binance `/fapi/v1/premiumIndex` returns `lastFundingRate` as a **decimal fraction** (`"0.00005000"` = `0.005%` per 8h). `compute_funding_comparison_decimal()` now divides Delta's percent-unit rate by `100` before comparison.
- Added read-only routes: `GET /api/v1/benchmark/overview`, `GET /api/v1/benchmark/spread`, `GET /api/v1/benchmark/health`.
- Added `BenchmarkPanel` to the Next.js dashboard.

## Phase 3 — Historical Database, Data Quality Reports & Tape Recorder (2026-12-26)
- Added `save_raw_json()` with provenance metadata (`source_env`, `endpoint`, `fetched_at_utc`, `row_count`) alongside raw/processed Parquet.
- Fixed chunk-boundary off-by-one bug in `DeltaAdapter.get_historical_candles_with_raw()` (`cursor = chunk_end` instead of `chunk_end + tf.seconds`), eliminating the 1-bar chunk gap completely.
- Backfilled 1m + deeper history across `BTCUSD` and `XAUTUSD` (all 22 Delta + Binance datasets: 0 duplicates, 0 bad OHLC, 0 non-aligned timestamps, 0 gaps, 0 weekend breaks, all `fresh`).
- Verified `XAUTUSD` earliest available data on Delta India: `2026-04-17T00:00:00+00:00` (254 daily bars, trades 24/7 with zero weekend/daily gaps).
- Built `DataQualityService`, `scripts/data_quality_report.py`, `scripts/export_dataset.py` (DuckDB Parquet export + SHA-256 manifest JSON), and read-only endpoints `/api/v1/data/quality`, `/api/v1/data/gaps`, `/api/v1/data/exports`.
- Built lightweight `scripts/record_tape.py` for `wss://public-socket.india.delta.exchange` using verified accepted channels (`trades`, `candlestick_1m`); captured 15 live messages in 3.5s. Note: `all_trades`, `l2_orderbook`, `l2_updates`, `l1_orderbook`, and `v2/ticker` returned `subscription forbidden on this invalid channel` on the unauthenticated public socket.

## Phase 4 — Live Market Monitor (2026-12-26)
- Added `DeltaLiveMonitor` (`app/services/live_monitor.py`) and Decimal schemas (`app/schemas/live.py`) running inside FastAPI's asyncio lifespan (no Redis/Kafka/microservices).
- Subscribes to verified public Delta WS channels (`trades`, `candlestick_1m`) with exponential backoff + jitter, plus automatic REST fallback polling (`3s`) for mark/index/bid/ask/spread/funding/OI.
- Exposed `GET /api/v1/live/snapshot` and `WS /api/v1/live/stream` (1s throttled JSON push).
- Added `LiveMonitorStrip` to the Next.js dashboard connecting to `WS /api/v1/live/stream` with auto-reconnect and REST snapshot fallback.
- Verified: `25 passed`, live Delta WS + REST fallback snapshot `LIVE`, and `next build` succeeded cleanly.

## Phase 5 — Technical Analysis & Market Regime Detection (2026-12-26)
- Implemented strictly causal feature engine (`app/analysis/features.py`): EMA (20/50/200), SMA(20), RSI(14), MACD(12/26/9), ADX(14)/±DI, ROC(10), ATR(14)/ATR%, Bollinger Bands(20,2), rolling volatility percentile, daily UTC-anchored VWAP, RVOL(20), delayed-confirmation swing highs/lows (`left_bars=3, right_bars=3`), HH/HL/LH/LL, BOS, CHoCH, rejection candle flags, and per-contract funding intervals (`8h` BTCUSD, `4h` XAUTUSD).
- Implemented deterministic `classify_regime_at_row()` (`app/analysis/regime.py`) across `STRONG_UPTREND`, `STRONG_DOWNTREND`, `SIDEWAYS`, `VOLATILITY_EXPANSION`, `VOLATILITY_COMPRESSION`, `UNSTABLE`, `INSUFFICIENT_DATA` with deterministic rule scores and supporting/opposing evidence.
- Added `AnalysisService` and read-only endpoints `/api/v1/analysis/features`, `/api/v1/analysis/regime`, `/api/v1/analysis/overview`.
- Added `MultiTimeframeRegimePanel` to Next.js dashboard.
- Verified: `29 passed` (including `test_strict_no_look_ahead_bias`), live multi-timeframe regime snapshot on Delta data, and `next build` succeeded cleanly.

## Phase 6 — Strategy Library & Automatic Strategy Router (2026-12-27)
- Defined common `Strategy` ABC, `SignalCandidate` (exact `Decimal` entry/zone/SL/targets/R:R), `SignalAction` (`LONG`, `SHORT`, `WATCH`, `NO_TRADE`), and `StrategyContext` (`app/strategies/base.py`).
- Implemented 3 versioned deterministic strategies:
  - `trend_pullback` v1.0.0 (`app/strategies/trend_pullback.py`)
  - `range_mean_reversion` v1.0.0 (`app/strategies/range_mean_reversion.py`)
  - `volatility_breakout` v1.0.0 (`app/strategies/volatility_breakout.py`)
- Implemented `StrategyRouter` (`app/strategies/router.py`) with `UNSTABLE`/`INSUFFICIENT_DATA`/stale-feed halts, `1m` quarantine, `CONFLICTING_SIGNALS` blocking, and logged rejected alternatives.
- Added `signal_journal` SQLite table (`app/storage/models.py`) persisting every scan before future outcomes are known.
- Added `StrategyService` (`app/services/strategy_service.py`) and read-only routes `/api/v1/strategies`, `/api/v1/signals/scan`, `/api/v1/signals/latest`.
- Added `TradeScannerPanel` (`frontend/src/components/TradeScannerPanel.tsx`) to the Next.js dashboard.
- Verified: `35 passed` (including `test_strategy_signal_no_look_ahead` and conflict/safety halts), live scan returned clean `NO_TRADE` with exact rejection reasons on fresh Delta candles (`BTCUSD`/`XAUTUSD` `15m`/`1h`).

## Phase 7 — Backtesting & Risk Management Engine (2026-12-27)
- Implemented exact Decimal margin/cost/liquidation calculator (`app/risk/margin_calculator.py`) using Delta specs (`BTCUSD`: 0.001 lot, 200x max, 0.25% tiered MM, 8h funding; `XAUTUSD`: 0.001 lot, 100x max, 0.50% MM, 4h funding; `USD_TO_INR_DELTA=85`; `GST_RATE=0.18`, `FEE_INCLUDES_GST=false`).
- Implemented independent `RiskGate` (`app/risk/risk_gate.py`) enforcing `0.25%` risk/trade, `0.50%` combined open risk, `1%` daily loss limit, max 2 concurrent / 1 per instrument, min-lot check, Pre-Liquidation Stop Gate, 3-consecutive-loss pause, and explicit `UNSUPPORTED_EXCHANGE_LEVERAGE` (never silently clamped).
- Implemented event-driven `BacktestEngine` (`app/backtest/engine.py`) and metrics/block-bootstrap Monte Carlo Risk of Ruin (`app/backtest/metrics.py`) with isolated `risk_sized` vs `fixed_margin_test` modes and conservative intrabar exit ordering (Liquidation → SL → TP).
- Added SQLite tables `risk_rejection_journal` and `backtest_runs` (`historical_backtest` strictly separated from future `live_paper`).
- Exposed endpoints: `POST /api/v1/risk/evaluate`, `GET /api/v1/risk/rejections`, `POST /api/v1/backtest/run`, `GET /api/v1/backtest/runs`.
- Added `RiskLeverageLabPanel` to Next.js dashboard.
- Verified: `42 passed`, `next build` succeeded, and 13 real-data backtest runs persisted and compared across `25x`–`200x`.

## Phase 8 — Internal Paper Trading Engine (`live_paper`) (2026-12-27)
- Added isolated `live_paper` SQLite tables (`paper_orders`, `paper_positions`, `paper_trades`, `paper_equity_snapshots`, `execution_journal`) never mixed with `historical_backtest`.
- Implemented `order_models.py`, `execution_sim.py` (realistic limit crossing buffer + partial fills, market spread + slippage, maker/taker fees + 18% GST), `position_monitor.py` (strictly mark-price SL/TP/liquidation + liquidation penalty + GST + 4h/8h funding accrual), and `paper_engine.py` (`25x` baseline, RiskGate-gated, pause/resume/step/close_position).
- Exposed `/api/v1/paper/status`, `/api/v1/paper/positions`, `/api/v1/paper/orders`, `/api/v1/paper/trades`, `POST /api/v1/paper/control`.
- Added `PaperTradingJournalPanel` to Next.js dashboard and restored all routers cleanly in `app/main.py`.
- Verified: `47 passed`, `next build` succeeded, and live-paper dry-step smoke check confirmed `25x` baseline and zero fake trades.

## Phase 9 — Trading Mentor Mode & Explainable Decision Reports (2026-12-27)
- Added isolated mentor SQLite tables (`mentor_sessions`, `mentor_predictions`, `user_trade_ideas`, `mentor_mistakes`).
- Built `evidence_builder.py` (immutable `DecisionEvidence` JSON snapshot), `explainer.py` (deterministic 12-point plain-English report + automated `verify_explanation_numbers()` guard that rejects hallucinated/tampered numbers), and `mentor_service.py` (Learn Mode, Think First masking + alignment scoring, Independent Trader Mode with Phase 7 RiskGate check, recurring mistake tracking).
- Exposed `/api/v1/mentor/report`, `/api/v1/mentor/think-first/submit`, `/api/v1/mentor/ideas`, `/api/v1/mentor/progress`.
- Added `TradingMentorPanel` to the Next.js dashboard with mode switcher and expandable Verified Evidence JSON.
- Verified: `49 passed`, live 12-point report verified for `BTCUSD 1h`.

## Phase 10 — Machine Learning & Self-Improvement (2026-12-27)
- Added Triple-Barrier labels using causal Phase 5 features, conservative same-bar SL-first fills, and Phase 7 contract fees, 18% GST, USD/INR, funding cadence, and slippage assumptions.
- Added expanding purged walk-forward validation with an explicit 24-bar embargo for the BTCUSD 1h smoke run; scaler/imputer/model fit on train only, sigmoid calibration on validation only, and test rows never enter fitting or calibration.
- Implemented Logistic Regression, Random Forest, and LightGBM, SQLite registry/evaluation/prediction/drift tables, joblib + metadata JSON artifacts, feature importance, PSI/KS drift, rolling Brier checks, and explicit promotion gates.
- Routed model research entries through the existing Phase 7 `BacktestEngine` and `RiskGate`; model output remains optional advisory evidence in strategy/mentor payloads and cannot change live routing or risk approval.
- Added controlled `/api/v1/ml/*` research endpoints and the dashboard Model Performance & Champion–Challenger panel. 1m training remains deferred to Phase 11.
- BTCUSD 1h smoke run: 2,119 stored rows; 3 purged OOS folds. Logistic Regression: 2 trades, Brier 0.5319, PF 1.2231, expectancy +0.1030 R, max DD 0.33%; Random Forest: 0 trades, Brier 0.5239; LightGBM: 0 trades, Brier 0.5211. All three are below the 100-trade minimum and returned `HOLD_INSUFFICIENT_SAMPLE`; none was promoted.
- Persisted 3 final challenger artifacts and 3,267 OOS prediction journal rows; no predictions remain unresolved in this historical smoke run.
- Verified: `58 passed` (`pytest -v`, including purged CV and no-look-ahead coverage) and `npm run build` succeeded.
