from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pandas as pd

from app.adapters.delta import DeltaAdapter
from app.backtest.engine import BacktestEngine, OpenPosition, check_intrabar_exit
from app.core.config import Settings
from app.main import create_app
from app.risk.margin_calculator import (
    ContractSpecDecimal,
    calculate_fee_with_gst,
    calculate_liquidation_prices,
    estimate_funding_cost_usd,
    maintenance_margin_rate_for_notional,
)
from app.risk.risk_gate import PortfolioState, RiskGate, RiskPolicy
from app.services.risk_backtest_service import default_fallback_spec


def _btc_spec() -> ContractSpecDecimal:
    return default_fallback_spec("BTCUSD")


def _xaut_spec() -> ContractSpecDecimal:
    return default_fallback_spec("XAUTUSD")


def test_decimal_margin_gst_funding_and_liquidation() -> None:
    btc = _btc_spec()
    xaut = _xaut_spec()

    # Fee + 18% GST (conservative: FEE_INCLUDES_GST=false)
    base, gst, total = calculate_fee_with_gst(
        Decimal("1000"), Decimal("0.0005"), Decimal("0.18"), fee_includes_gst=False
    )
    assert base == Decimal("0.500000")
    assert gst == Decimal("0.090000")
    assert total == Decimal("0.590000")

    # Tiered maintenance margin scaling above $100k notional
    assert maintenance_margin_rate_for_notional(btc, Decimal("50000")) == Decimal("0.0025")
    assert maintenance_margin_rate_for_notional(btc, Decimal("150000")) > Decimal("0.0025")

    # 8h (BTCUSD) vs 4h (XAUTUSD) funding intervals
    f_btc = estimate_funding_cost_usd(Decimal("1000"), Decimal("0.0001"), Decimal("8"), 8, "LONG")
    f_xaut = estimate_funding_cost_usd(Decimal("1000"), Decimal("0.0001"), Decimal("8"), 4, "LONG")
    assert f_btc == Decimal("0.100000")
    assert f_xaut == Decimal("0.200000")  # twice as many intervals in 8h

    # Isolated bankruptcy & fee-adjusted liquidation price for BTCUSD LONG @ 200x
    bk, liq, dist_pct = calculate_liquidation_prices(
        side="LONG",
        entry_price=Decimal("50000"),
        leverage=Decimal("200"),
        mm_rate=Decimal("0.0025"),
        exit_fee_rate=Decimal("0.0005"),
        gst_rate=Decimal("0.18"),
        fee_includes_gst=False,
    )
    assert bk == Decimal("49750.0000")
    assert liq > bk  # liquidation triggers before bankruptcy due to MM + exit fee
    assert dist_pct < Decimal("0.50")  # at 200x isolated, liq distance is < 0.5%


def test_leverage_scenarios_and_xaut_cap() -> None:
    gate = RiskGate(RiskPolicy())
    btc = _btc_spec()
    xaut = _xaut_spec()
    state = PortfolioState(equity_inr=Decimal("90000"), available_margin_inr=Decimal("90000"))

    # XAUTUSD allows 25..100, rejects 125..200 with explicit UNSUPPORTED_EXCHANGE_LEVERAGE
    for lev in (25, 50, 75, 100):
        dec = gate.evaluate(xaut, state, "LONG", Decimal("3600"), Decimal("3590"), Decimal("3630"), lev)
        assert not any("UNSUPPORTED_EXCHANGE_LEVERAGE" in r for r in dec.rejection_reasons)
    for lev in (125, 150, 175, 200):
        dec = gate.evaluate(xaut, state, "LONG", Decimal("3600"), Decimal("3590"), Decimal("3630"), lev)
        assert dec.approved is False
        assert any("UNSUPPORTED_EXCHANGE_LEVERAGE" in r for r in dec.rejection_reasons)

    # BTCUSD allows 25..200 exchange-wise
    for lev in (25, 50, 75, 100, 125, 150, 175, 200):
        dec = gate.evaluate(btc, state, "LONG", Decimal("50000"), Decimal("49950"), Decimal("50150"), lev)
        assert not any("UNSUPPORTED_EXCHANGE_LEVERAGE" in r for r in dec.rejection_reasons)


def test_pre_liquidation_stop_gate_and_min_lot_rejection() -> None:
    gate = RiskGate(RiskPolicy(risk_per_trade_pct=Decimal("0.25"), usd_to_inr=Decimal("85")))
    btc = _btc_spec()

    # 1. BTCUSD 200x isolated rejects a 0.5% stop (liq distance < 0.5%)
    big_state = PortfolioState(equity_inr=Decimal("500000"), available_margin_inr=Decimal("500000"))
    dec_liq = gate.evaluate(
        btc,
        big_state,
        "LONG",
        Decimal("50000"),
        Decimal("49750"),  # 0.5% stop
        Decimal("50750"),
        leverage=200,
        sizing_mode="risk_sized",
    )
    assert dec_liq.approved is False
    assert any("PRE_LIQUIDATION_STOP_GATE" in r for r in dec_liq.rejection_reasons)

    # 2. ₹9,000 @ 0.25% (= ₹22.50 risk budget) rejects BTCUSD 1 lot when stop costs > ₹22.50
    small_state = PortfolioState(equity_inr=Decimal("9000"), available_margin_inr=Decimal("9000"))
    dec_lot = gate.evaluate(
        btc,
        small_state,
        "LONG",
        Decimal("50000"),
        Decimal("49500"),  # 1 lot loss = 500 * 0.001 * 85 = ₹42.50 > ₹22.50
        Decimal("51500"),
        leverage=25,
        sizing_mode="risk_sized",
    )
    assert dec_lot.approved is False
    assert any("MIN_LOT_EXCEEDS_RISK_BUDGET" in r for r in dec_lot.rejection_reasons)


def test_portfolio_risk_limits_daily_open_max_and_pause() -> None:
    gate = RiskGate(RiskPolicy())
    xaut = _xaut_spec()

    # Daily loss limit (1% of 90000 = 900)
    s_daily = PortfolioState(
        equity_inr=Decimal("90000"),
        available_margin_inr=Decimal("90000"),
        daily_realized_pnl_inr=Decimal("-950"),
    )
    d1 = gate.evaluate(xaut, s_daily, "LONG", Decimal("3600"), Decimal("3580"), Decimal("3650"), 25)
    assert not d1.approved and any("DAILY_LOSS_LIMIT" in r for r in d1.rejection_reasons)

    # 3 consecutive losses pause
    s_pause = PortfolioState(
        equity_inr=Decimal("90000"),
        available_margin_inr=Decimal("90000"),
        consecutive_losses=3,
    )
    d2 = gate.evaluate(xaut, s_pause, "LONG", Decimal("3600"), Decimal("3580"), Decimal("3650"), 25)
    assert not d2.approved and any("CONSECUTIVE_LOSS_PAUSE" in r for r in d2.rejection_reasons)

    # Max 1 position per instrument
    s_dup = PortfolioState(
        equity_inr=Decimal("90000"),
        available_margin_inr=Decimal("90000"),
        open_positions_by_symbol={"XAUTUSD": 1},
    )
    d3 = gate.evaluate(xaut, s_dup, "LONG", Decimal("3600"), Decimal("3580"), Decimal("3650"), 25)
    assert not d3.approved and any("MAX_POSITIONS_PER_INSTRUMENT" in r for r in d3.rejection_reasons)

    # Combined open risk limit (0.50%)
    s_open = PortfolioState(
        equity_inr=Decimal("90000"),
        available_margin_inr=Decimal("90000"),
        open_risk_inr=Decimal("440"),  # max = 450
    )
    d4 = gate.evaluate(xaut, s_open, "LONG", Decimal("3600"), Decimal("3580"), Decimal("3650"), 25)
    assert not d4.approved and any("COMBINED_OPEN_RISK_LIMIT" in r for r in d4.rejection_reasons)


def test_conservative_intrabar_exit_ordering() -> None:
    pos = OpenPosition(
        symbol="BTCUSD",
        side="LONG",
        lots=1,
        quantity_asset=Decimal("0.001"),
        entry_price=Decimal("50000"),
        stop_loss=Decimal("49500"),
        target_price=Decimal("51000"),
        liquidation_price=Decimal("49700"),
        margin_used_inr=Decimal("200"),
        entry_fee_gst_inr=Decimal("2"),
        entry_slippage_inr=Decimal("1"),
        est_risk_loss_inr=Decimal("45"),
        entry_bar_index=1,
        entry_time_utc=datetime.now(timezone.utc),
    )
    # All three (liq, SL, TP) inside the same bar -> LIQUIDATION wins
    reason, px = check_intrabar_exit(pos, bar_high=Decimal("51500"), bar_low=Decimal("49400"))
    assert reason == "LIQUIDATION" and px == Decimal("49700")

    # SL and TP inside same bar (no liq) -> STOP_LOSS wins
    pos_safe = OpenPosition(**{**pos.__dict__, "liquidation_price": Decimal("48000")})
    reason2, px2 = check_intrabar_exit(pos_safe, bar_high=Decimal("51500"), bar_low=Decimal("49400"))
    assert reason2 == "STOP_LOSS" and px2 == Decimal("49500")


def test_backtest_no_look_ahead_and_unsupported_leverage() -> None:
    base = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    rows = [
        {
            "timestamp_utc": pd.Timestamp(base + timedelta(hours=i)),
            "open": 3600.0 + i * 0.5,
            "high": 3603.0 + i * 0.5,
            "low": 3597.0 + i * 0.5,
            "close": 3601.0 + i * 0.5,
            "volume": 100.0,
        }
        for i in range(90)
    ]
    df = pd.DataFrame(rows)
    engine = BacktestEngine()
    xaut = _xaut_spec()

    # Unsupported leverage on XAUTUSD returns explicit flag without clamping
    res_unsup = engine.run(xaut, df, "1h", leverage=150)
    assert res_unsup["supported_leverage"] is False
    assert res_unsup["status"] == "UNSUPPORTED_EXCHANGE_LEVERAGE"

    # Mutate future tail strictly after index 79 -> prefix run must match
    r1 = engine.run(xaut, df.iloc[:80].copy(), "1h", leverage=25)
    df_mut = df.copy()
    df_mut.loc[80:, ["open", "high", "low", "close"]] = 9999.0
    r2 = engine.run(xaut, df_mut.iloc[:80].copy(), "1h", leverage=25)
    assert r1["metrics"]["net_pnl_inr"] == r2["metrics"]["net_pnl_inr"]
    assert r1["metrics"]["trades_count"] == r2["metrics"]["trades_count"]


async def test_phase7_api_endpoints(test_settings: Settings, mock_adapter: DeltaAdapter) -> None:
    p_root = Path(test_settings.parquet_data_dir)
    d = p_root / "processed" / "delta_india" / "BTCUSD"
    d.mkdir(parents=True, exist_ok=True)
    base = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    pd.DataFrame(
        [
            {
                "timestamp_utc": pd.Timestamp(base + timedelta(hours=i)),
                "open": 49000.0 + i * 5.0,
                "high": 49020.0 + i * 5.0,
                "low": 48980.0 + i * 5.0,
                "close": 49005.0 + i * 5.0,
                "volume": 150.0,
            }
            for i in range(80)
        ]
    ).to_parquet(d / "1h.parquet", index=False)

    app = create_app(settings=test_settings, adapter=mock_adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Dry-run risk evaluation (persists to risk_rejection_journal)
        r_eval = await client.post(
            "/api/v1/risk/evaluate",
            json={
                "symbol": "BTCUSD",
                "side": "LONG",
                "entry_price": "50000",
                "stop_loss": "49750",
                "target_price": "50750",
                "leverage": 200,
                "sizing_mode": "risk_sized",
                "equity_inr": "500000",
            },
        )
        assert r_eval.status_code == 200
        assert r_eval.json()["approved"] is False
        assert r_eval.json()["paper_trading_only"] is True

        r_rej = await client.get("/api/v1/risk/rejections")
        assert r_rej.status_code == 200
        assert r_rej.json()["count"] == 1

        # 2. Run backtest and list saved runs
        r_bt = await client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "BTCUSD",
                "timeframe": "1h",
                "strategy_id": "router",
                "leverage": 25,
                "sizing_mode": "risk_sized",
            },
        )
        assert r_bt.status_code == 200
        assert r_bt.json()["record_type"] == "historical_backtest"

        r_runs = await client.get("/api/v1/backtest/runs")
        assert r_runs.status_code == 200
        assert r_runs.json()["count"] == 1
