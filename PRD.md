# MarketMind AI — Product Requirements Summary (PRD)

- **Primary Instruments:** `BTCUSD` and `XAUTUSD` perpetual futures on Delta Exchange India.
- **Secondary Provider (Phase 2):** Binance public market data for comparison/benchmarking only (separate identities, never merged OHLCV).
- **Timeframes:** `1m` (experimental), `15m`, `1h`, `4h`, `1d`.
- **Virtual Account Placeholder:** ₹9,000 (configurable).
- **Risk Rules (Phase 7+):**
  - `0.25%` risk per trade, `1%` max daily loss, `0.50%` max combined open risk.
  - Max `2` concurrent positions (`1` per instrument initially), `1x` max effective gross exposure.
  - Pause after `3` consecutive losses. No martingale, no averaging down, no auto leverage increases.
- **Leverage Research Scenarios:** `25x`, `50x`, `75x`, `100x`, `125x`, `150x`, `175x`, `200x` — starting paper trading at `25x`, constrained by actual exchange contract limits (`BTCUSD` max `200x`, `XAUTUSD` max `100x`).
- **Safety:** `PAPER_TRADING_ONLY=true`, `REAL_ORDER_PLACEMENT_ENABLED=false`.
