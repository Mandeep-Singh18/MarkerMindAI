# MarketMind AI

Algorithmic market-analysis, quantitative research, and **paper-trading only** platform focused on:
1. **Bitcoin perpetual futures (`BTCUSD`)** on Delta Exchange India.
2. **Tokenised gold perpetual futures (`XAUTUSD`)** on Delta Exchange India.

> **Safety Notice:** Real-money order placement is **disabled** (`REAL_ORDER_PLACEMENT_ENABLED=false`). All execution is paper-only.

## Current Status: Phase 12 — Advanced Strategy Research & Final Audit

Phases 1–11 provide the implemented foundation, including the quarantined 1m sandbox. Phase 12 adds experimental strategy research and read-only audit reporting; it does not enable experimental strategies in the core paper baseline or promote models into Phase 10.

Completed foundation and safety capabilities:
- Modular monolith backend (`FastAPI`, `Pydantic`, `AsyncIO`, `SQLAlchemy`, `Parquet`, `DuckDB`).
- Independent `ExchangeAdapter` interface and `DeltaAdapter` (Delta Exchange India public REST API).
- Verified live contract discovery for `BTCUSD` (ID `27`, max leverage `200x`) and `XAUTUSD` (ID `131253`, max leverage `100x`).
- Historical candle downloader with pagination, incremental sync, strict OHLCV validation, duplicate detection, missing-candle reporting, and staleness detection.
- Separate raw and processed Parquet storage plus relational database schema (SQLite for local dev, PostgreSQL/TimescaleDB via Docker Compose).
- REST API endpoints for health, data health, products (including verified leverage limits), live tickers, historical candles, overview, and sync.
- Next.js + TypeScript + TradingView Lightweight Charts Phase 1 dashboard showing real `BTCUSD` and `XAUTUSD` market data.
- Automated `pytest` test suite covering configuration safety, validation, Delta adapter parsing, storage, DuckDB querying, and API endpoints.

Phase 10 research capabilities:
- Triple-Barrier labels use causal Phase 5 features, conservative same-bar SL-first ordering, and Phase 7 fee/GST, FX, funding, and slippage assumptions.
- Logistic Regression, Random Forest, and LightGBM use chronological purged walk-forward folds; preprocessing is fitted on training data and probability calibration uses validation data only.
- Local SQLite model registry, JSON/joblib artifacts, prediction journal, feature/Brier drift monitoring, and an explicit Champion–Challenger gate. Models are never auto-promoted.
- Read-only/research endpoints live under `/api/v1/ml`; the dashboard shows only registered metrics and identifies small samples.
- Keep `PAPER_TRADING_ONLY=true` and `REAL_ORDER_PLACEMENT_ENABLED=false`. No model output bypasses the Phase 7 Risk Gate.

Phase 11 sandbox capabilities:
- Experimental `scalp_momentum_burst` and `scalp_micro_reversion` baselines with a mandatory fee-to-target gate, causal 1m features, and maker-first, taker-only, and hybrid simulations.
- Uses the Delta India Decimal contract and fee helpers with 18% GST, USD/INR 85, 8h BTCUSD / 4h XAUTUSD funding, explicit 100x XAUTUSD leverage cap, next-bar candle latency, partial fills, and conservative liquidation/stop/target ordering.
- Optional recorded L2 replay is distinguished from `LOW_FIDELITY_CANDLE_PROXY`; candle touches alone never count as limit fills. The currently verified public recorder captures trades/candles, not replayable L2 depth.
- `/api/v1/scalping/*` writes only to `scalp_runs`, `scalp_orders`, `scalp_trades`, and `scalp_evaluations`. It never writes to paper, backtest, or Phase 10 model tables.
- The dashboard labels the sandbox experimental and quarantined. XAUTUSD carries `SMALL_SAMPLE_WARNING`; leverage above 100x is flagged `UNSUPPORTED_EXCHANGE_LEVERAGE`.

Phase 12 research capabilities:
- Experimental `vwap_reversion`, `liquidity_sweep`, and `fvg_retest` strategies are opt-in only; default routing remains core-only.
- Research evaluates Delta India BTCUSD/XAUTUSD 15m and 1h with the existing Phase 7 backtester and Risk Gate, 25x `risk_sized`, chronological 70/30 out-of-sample split, capped holding horizon, block-bootstrap risk-of-ruin, multiple-testing adjustment, parameter sensitivity, and 1.0x/1.5x slippage sensitivity.
- `PROMOTED_FOR_PAPER_TRIAL` is a research verdict only. Strategies remain `experimental=true` and disabled in the default paper baseline; XAUTUSD results retain `SMALL_SAMPLE_WARNING`.
- Run `python backend/scripts/evaluate_advanced_strategies.py` to generate `backend/data/reports/advanced_strategies.json`, and `python backend/scripts/system_audit.py` to generate JSON and Markdown audit reports. Audit results must be reviewed as reported; `UNVERIFIED` is not a pass.
- Read-only report endpoints are `GET /api/v1/research/advanced-strategies` and `GET /api/v1/system/audit`.

## Quick Start (Local Dev)

### 1. Backend
```powershell
cd backend
.\.venv\Scripts\python.exe scripts\download_history.py --symbols BTCUSD,XAUTUSD --timeframes 15m,1h,4h,1d --lookback 200
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload
```

API docs: http://127.0.0.1:8000/docs

### 2. Frontend
```powershell
cd frontend
npm install
npm run dev
```

Dashboard: http://localhost:3000

### 3. Run Tests
```powershell
cd backend
.\.venv\Scripts\pytest.exe -v
```

### 4. Generate Phase 12 Research & Audit Reports
```powershell
cd backend
.\.venv\Scripts\python.exe scripts\evaluate_advanced_strategies.py
.\.venv\Scripts\python.exe scripts\system_audit.py
```

### 5. Docker Compose (PostgreSQL/TimescaleDB + Backend + Frontend)
```powershell
docker compose up --build
```

## Documentation
- [ARCHITECTURE.md](ARCHITECTURE.md)
- [PRD.md](PRD.md)
- [docs/DEVELOPMENT_LOG.md](docs/DEVELOPMENT_LOG.md)
- [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md)
