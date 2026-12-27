# Known Limitations (Phases 10–12)

1. **ML is research-only:** Training uses stored Delta Parquet data. Model predictions are advisory and do not place, size, or approve orders.
2. **Promotion is intentionally conservative:** A Challenger with fewer than the configured minimum out-of-sample trades (default 100), non-positive net expectancy, PF ≤ 1, worse Brier score, or excessive drawdown is held/rejected. Promotion never happens automatically.
3. **Short histories need caution:** XAUTUSD history and low-trade-count evaluation buckets are explicitly sample-limited; they are not made reliable by calibration or an aggregate score.
4. **Funding is an estimate:** Barrier labels use the configured Phase 7 funding rate assumption and contract settlement cadence (8h BTCUSD, 4h XAUTUSD); realized future funding can differ.
5. **Local development uses SQLite by default:** PostgreSQL/TimescaleDB setup remains available through `database.py` and `docker-compose.yml`.
6. **1-minute research remains quarantined:** The data pipeline supports 1m candles, but default strategy routing still disables 1m trading pending Phase 11.
7. **Real-money trading:** Permanently disabled (`PAPER_TRADING_ONLY=true`, `REAL_ORDER_PLACEMENT_ENABLED=false`).
8. **XAUTUSD history depth:** Delta India XAUTUSD history begins around 2026-04-17, materially shorter than BTCUSD. Phase 12 reports explicitly mark XAUTUSD with `SMALL_SAMPLE_WARNING`; the configured trade-count threshold does not make sparse data statistically sufficient.
9. **1m execution fidelity:** The public Phase 3 recorder captures trades and 1m candles, not replayable L2 order-book depth. Candle-based Phase 11 results are `LOW_FIDELITY_CANDLE_PROXY`, not observed queue position or guaranteed fills. Do not equate candle touches with limit-order fills.
10. **GST fee convention:** The research and risk calculations use `FEE_INCLUDES_GST=false`, 18% GST, and USD/INR 85 as configured assumptions. Verify Delta's applicable fee/GST treatment independently before interpreting fee estimates as realized charges; promotional fee offers are excluded from core risk math.
11. **Phase 10 promotion state:** The recorded BTCUSD 1h smoke run had fewer than the 100-trade minimum for every model. All remained `HOLD_INSUFFICIENT_SAMPLE`; no model is promoted.
12. **Phase 12 strategy status:** Advanced strategy verdicts are derived from stored Delta India candles and the specified historical evaluation design. `PROMOTED_FOR_PAPER_TRIAL` is not live or automatic promotion; experimental candidates remain excluded from default routing and require extended paper validation.
13. **Audit scope:** The local audit scans workspace text and available SQLite/Parquet data. A tracked-file secret scan may be `UNVERIFIED` when the detected Git root does not track the workspace; `UNVERIFIED` is never equivalent to a clean result. The audit does not prove that external infrastructure or credentials are absent.
