# MarketMind AI — Architecture (Modular Monolith)

## Design Philosophy
MarketMind AI starts as a clean modular monolith — no premature microservices. Every component has clear interfaces, strict UTC timestamps, immutable data provenance, and hard safety boundaries keeping real-money trading disabled.

## Phase 1 Module Layout
```
backend/
  app/
    core/          # Pydantic env-based config & structured JSON logging
    schemas/       # Normalized internal models (ProductSpec, TickerSnapshot, Candle, ValidationReport)
    adapters/      # ExchangeAdapter ABC + DeltaAdapter (Delta Exchange India)
    data_quality/  # OHLCV integrity, deduplication, gap detection, staleness checks
    storage/       # SQLAlchemy models (PG/TimescaleDB + SQLite), raw/processed Parquet, DuckDB
    ml/            # Triple-Barrier labels, purged CV, calibrated models, registry, drift, promotion gate
    services/      # HistoricalCollector & MarketService orchestration
    api/routes/    # FastAPI routes, including read-only/research /api/v1/ml endpoints
  scripts/         # CLI historical downloader
  tests/           # Pytest suite (unit + integration)

frontend/
  src/
    lib/api.ts              # Typed REST client
    components/             # CandlestickChart, InstrumentCard, DataHealthPanel
    app/                    # Next.js App Router dashboard
```

## Verified Delta Exchange India Endpoints
- Live Public REST: `https://api.india.delta.exchange`
  - `GET /v2/products?contract_types=perpetual_futures`
  - `GET /v2/tickers/{symbol}`
  - `GET /v2/history/candles?symbol=...&resolution=...&start=...&end=...`
- Live Public WebSocket (Phase 4): `wss://public-socket.india.delta.exchange`
- Demo REST: `https://cdn-ind.testnet.deltaex.org`
- Demo Public WebSocket: `wss://socket-ind-pub.testnet.deltaex.org`

### Key Contract Spec Differences Discovered Live
| Contract | Product ID | Contract Value | Tick Size | Initial Margin | Maint. Margin | Max Leverage | Taker Fee | Maker Fee |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `BTCUSD` | 27 | `0.001 BTC` | `0.5` | `0.5%` | `0.25%` | **200x** | `0.05%` | `0.02%` |
| `XAUTUSD` | 131253 | `0.001 XAUT` | `0.01` | `1.0%` | `0.50%` | **100x** | `0.01%` | `0.01%` |

Note: `XAUTUSD` caps leverage at **100x**, so research scenarios above `100x` (`125x`–`200x`) are automatically filtered out by `ProductSpec.supported_leverage_scenarios()`.

## Roadmap (Phases 2–12)
- **Phase 2:** Binance secondary data adapter & cross-exchange feed benchmarking.
- **Phase 3:** Full TimescaleDB historical ingestion, data-quality reports, dataset export.
- **Phase 4:** Live WebSocket market monitor with order-book sequence validation & REST fallback.
- **Phase 5:** Technical analysis feature library & measurable market regime engine.
- **Phase 6:** Strategy library (Trend Pullback, Range Mean Reversion, Volatility Breakout) & router.
- **Phase 7:** Backtesting engine & independent risk engine (including 25x–200x margin/liquidation modeling).
- **Phase 8:** Realistic paper execution engine with fills, slippage, fees, funding & liquidation.
- **Phase 9:** Trading Mentor dashboard (Learn / Think First / Independent Trader modes).
- **Phase 10:** Walk-forward ML engine & Champion-Challenger promotion pipeline.
- **Phase 11:** 1-minute scalping execution research.
- **Phase 12:** Advanced strategies & long-term validation.

### Phase 10 ML Safety & Evaluation
- Event labels are barrier-based and cost-adjusted (18% GST, configured USD/INR, contract fee schedule, 8h BTCUSD / 4h XAUTUSD funding cadence, and conservative slippage).
- Expanding walk-forward folds exclude an explicit `max_horizon_bars` embargo between train, validation, and test; calibration is fit on validation only.
- Local model artifacts are paired with JSON metadata and SQLite registry/evaluation/prediction/drift tables. Prediction rows are inserted before outcomes are resolved.
- `POST /api/v1/ml/train` creates Challengers only. Promotion is a separate manual request and checks sample size, OOS validation, Brier score, net expectancy, profit factor, and drawdown.
- Calibrated probability and model/drift identifiers are optional advisory evidence; no strategy selection or Phase 7 risk decision is overridden.
