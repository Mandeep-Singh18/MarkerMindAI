from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pandas as pd
import pytest
from sqlalchemy import inspect, text

from app.adapters.delta import DeltaAdapter
from app.backtest.engine import BacktestEngine
from app.core.config import Settings
from app.main import create_app
from app.risk.margin_calculator import calculate_fee_with_gst
from app.scalping.execution_model import (
    ExecutionConfig,
    LOW_FIDELITY_CANDLE_PROXY,
    TAPE_L2_REPLAY,
    load_recorded_tape,
    simulate_entry,
)
from app.scalping.ml_quarantine import promote_scalping_model_to_core, purged_scalping_folds
from app.scalping.micro_features import build_micro_features
from app.scalping.runner import LEVERAGE_SCENARIOS, _find_exit, run_experiment
from app.scalping.strategies import fee_to_target_gate
from app.services.risk_backtest_service import default_fallback_spec
from app.storage.models import (
    BacktestRunRecord,
    ModelRegistryRecord,
    PaperEquitySnapshotRecord,
)


def _candles(count: int = 80) -> pd.DataFrame:
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = []
    price = 100.0
    for index in range(count):
        price += 0.15 if index % 5 else -0.10
        rows.append(
            {
                "timestamp_utc": pd.Timestamp(base + timedelta(minutes=index)),
                "open": price - 0.05,
                "high": price + 0.20,
                "low": price - 0.20,
                "close": price,
                "volume": 1000.0 + index,
            }
        )
    return pd.DataFrame(rows)


def test_micro_features_are_causal_and_tape_columns_are_optional() -> None:
    candles = _candles(80)
    baseline = build_micro_features(candles)
    mutated = candles.copy()
    mutated.loc[50:, ["open", "high", "low", "close", "volume"]] = 5000.0
    changed = build_micro_features(mutated)
    pd.testing.assert_frame_equal(
        baseline.iloc[:50].reset_index(drop=True),
        changed.iloc[:50].reset_index(drop=True),
        check_dtype=False,
    )
    assert "bid_ask_imbalance" not in baseline.columns
    assert "volume_delta" not in baseline.columns
    assert list(baseline["timestamp_utc"]) == list(candles["timestamp_utc"])


def test_maker_taker_gst_math_and_fee_to_target_gate() -> None:
    spec = default_fallback_spec("BTCUSD")
    _, _, taker = calculate_fee_with_gst(
        Decimal("100"), spec.taker_fee_rate, Decimal("0.18"), fee_includes_gst=False
    )
    _, _, maker = calculate_fee_with_gst(
        Decimal("100"), spec.maker_fee_rate, Decimal("0.18"), fee_includes_gst=False
    )
    assert taker == Decimal("0.059000")
    assert maker == Decimal("0.023600")
    allowed, cost = fee_to_target_gate(
        price=Decimal("50000"),
        expected_target_move=Decimal("1"),
        spec=spec,
        spread_bps=Decimal("2"),
        slippage_bps=Decimal("2"),
    )
    assert allowed is False
    assert cost > 0


def test_candle_execution_requires_trade_through_and_applies_next_bar_latency() -> None:
    frame = pd.DataFrame(
        [
            {"timestamp_utc": pd.Timestamp("2026-12-01T00:00:00Z"), "open": 100, "high": 101, "low": 99, "close": 100, "volume": 100},
            {"timestamp_utc": pd.Timestamp("2026-12-01T00:01:00Z"), "open": 100, "high": 101, "low": 99.99, "close": 100, "volume": 100},
            {"timestamp_utc": pd.Timestamp("2026-12-01T00:02:00Z"), "open": 100, "high": 101, "low": 99.98, "close": 100, "volume": 100},
            {"timestamp_utc": pd.Timestamp("2026-12-01T00:03:00Z"), "open": 100, "high": 101, "low": 99.98, "close": 100, "volume": 100},
        ]
    )
    config = ExecutionConfig(order_expiry_bars=3)
    maker = simulate_entry(
        candles=frame,
        signal_index=0,
        side="LONG",
        reference_price=Decimal("100"),
        requested_lots=2,
        fill_mode="maker_first",
        config=config,
    )
    assert maker.status == "FILLED"
    assert maker.fill_index == 2  # A mere touch at 99.99 on bar 1 did not fill.
    assert maker.maker_lots == 2
    taker = simulate_entry(
        candles=frame,
        signal_index=0,
        side="LONG",
        reference_price=Decimal("100"),
        requested_lots=1,
        fill_mode="taker_only",
        config=config,
    )
    assert taker.fill_index == 1
    assert taker.fill_price is not None and taker.fill_price > Decimal("100")


def test_wick_exit_order_is_liquidation_then_stop_then_take_profit() -> None:
    spec = default_fallback_spec("BTCUSD")
    frame = _candles(3)
    frame.loc[0, ["high", "low"]] = [51500, 48000]
    liquidation = _find_exit(
        candles=frame,
        side="LONG",
        entry_index=0,
        entry_price=Decimal("50000"),
        stop_distance=Decimal("500"),
        target_distance=Decimal("1000"),
        spec=spec,
        leverage=25,
        lots=1,
        config=ExecutionConfig(),
    )
    assert liquidation is not None and liquidation["exit_reason"] == "LIQUIDATION"

    frame.loc[0, ["high", "low"]] = [51500, 49400]
    stop = _find_exit(
        candles=frame,
        side="LONG",
        entry_index=0,
        entry_price=Decimal("50000"),
        stop_distance=Decimal("500"),
        target_distance=Decimal("1000"),
        spec=spec,
        leverage=25,
        lots=1,
        config=ExecutionConfig(),
    )
    assert stop is not None and stop["exit_reason"] == "STOP_LOSS"

    frame.loc[0, ["high", "low"]] = [51100, 49900]
    target = _find_exit(
        candles=frame,
        side="LONG",
        entry_index=0,
        entry_price=Decimal("50000"),
        stop_distance=Decimal("500"),
        target_distance=Decimal("1000"),
        spec=spec,
        leverage=25,
        lots=1,
        config=ExecutionConfig(),
    )
    assert target is not None and target["exit_reason"] == "TAKE_PROFIT"


def test_tape_fidelity_requires_depth_coverage_and_trade_features_are_real_only(tmp_path: Path) -> None:
    candles = _candles(60)
    tape_dir = tmp_path / "delta_tape"
    tape_dir.mkdir()
    trade_path = tape_dir / "trade.jsonl"
    trade = {
        "channel": "trades",
        "symbol": "BTCUSD",
        "exchange_timestamp_utc": candles.iloc[0]["timestamp_utc"].isoformat(),
        "payload": {"sy": "BTCUSD", "p": "100", "s": 2, "side": "buy", "type": "trades"},
    }
    trade_path.write_text(json.dumps(trade) + "\n", encoding="utf-8")
    trade_only = load_recorded_tape(tape_dir, "BTCUSD", candles)
    assert trade_only.has_usable_l2 is False
    assert trade_only.feature_frame() is not None
    assert trade_only.feature_frame().iloc[0]["volume_delta"] == 2

    with trade_path.open("a", encoding="utf-8") as handle:
        for _, row in candles.iterrows():
            book = {
                "channel": "l2_orderbook",
                "symbol": "BTCUSD",
                "exchange_timestamp_utc": (row["timestamp_utc"] + pd.Timedelta(seconds=30)).isoformat(),
                "payload": {
                    "sy": "BTCUSD",
                    "bids": [[99.9, 10]],
                    "asks": [[100.1, 8]],
                    "type": "l2_orderbook",
                },
            }
            handle.write(json.dumps(book) + "\n")
    l2 = load_recorded_tape(tape_dir, "BTCUSD", candles)
    assert l2.has_usable_l2
    assert l2.l2_coverage == 1.0
    assert TAPE_L2_REPLAY != LOW_FIDELITY_CANDLE_PROXY


def test_xaut_unsupported_scenarios_are_never_clamped_and_ml_stays_quarantined() -> None:
    result = run_experiment(_candles(60), default_fallback_spec("XAUTUSD"))
    unsupported = [
        row
        for row in result["evaluations"]
        if row["leverage"] > 100
    ]
    assert {row["leverage"] for row in unsupported} == {125, 150, 175, 200}
    assert all(row["status"] == "UNSUPPORTED_EXCHANGE_LEVERAGE" for row in unsupported)
    assert result["small_sample_warning"] is True
    assert all(
        row["metrics"]["edge_after_costs"] == "UNSUPPORTED_EXCHANGE_LEVERAGE"
        for row in unsupported
    )

    folds = purged_scalping_folds(500, horizon_bars=10, n_splits=3)
    assert folds and all(fold.embargo_gap == 10 for fold in folds)
    with pytest.raises(PermissionError, match="promotion.*blocked"):
        promote_scalping_model_to_core()


async def test_scalping_api_persists_only_quarantined_tables(
    test_settings: Settings,
    mock_adapter: DeltaAdapter,
) -> None:
    path = Path(test_settings.parquet_data_dir) / "processed" / "delta_india" / "BTCUSD" / "1m.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    _candles(80).to_parquet(path, index=False)
    app = create_app(settings=test_settings, adapter=mock_adapter)
    session_factory = app.state.session_factory
    with session_factory() as session:
        session.add(
            BacktestRunRecord(
                record_type="historical_backtest",
                symbol="BTCUSD",
                timeframe="1h",
                strategy_id="router",
                leverage=25,
                sizing_mode="risk_sized",
                supported_leverage=True,
                starting_equity_inr="9000",
                ending_equity_inr="9000",
                net_pnl_inr="0",
                net_pnl_pct="0",
                trades_count=0,
                rejections_count=0,
                liquidations_count=0,
                max_drawdown_pct="0",
                win_rate_pct="0",
                metrics_json={},
            )
        )
        session.add(
            ModelRegistryRecord(
                id="phase10-sentinel",
                model_name="sentinel",
                version="1",
                symbol="BTCUSD",
                timeframe="1h",
                artifact_path="not-loaded",
                metadata_json={},
                is_champion=True,
            )
        )
        session.add(
            PaperEquitySnapshotRecord(
                ledger="live_paper",
                equity_inr="9000",
                available_margin_inr="9000",
                margin_used_inr="0",
                unrealized_pnl_inr="0",
                daily_realized_pnl_inr="0",
                consecutive_losses=0,
            )
        )
        session.commit()

    protected_tables = (
        "backtest_runs",
        "paper_orders",
        "paper_positions",
        "paper_trades",
        "paper_equity_snapshots",
        "model_registry",
        "model_evaluations",
        "prediction_journal",
        "drift_alerts",
    )
    with app.state.engine.connect() as connection:
        before = {
            table: connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
            for table in protected_tables
        }

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/scalping/run", json={"symbol": "BTCUSD"})
        assert response.status_code == 200, response.text
        run_body = response.json()
        assert run_body["namespace"] == "scalping"
        assert run_body["fidelity"] == LOW_FIDELITY_CANDLE_PROXY
        assert len(run_body["evaluations"]) == 96

        runs = await client.get("/api/v1/scalping/runs")
        compare = await client.get("/api/v1/scalping/compare?symbol=BTCUSD")
        xaut_compare = await client.get("/api/v1/scalping/compare?symbol=XAUTUSD")
        assert runs.status_code == compare.status_code == xaut_compare.status_code == 200
        assert runs.json()["runs"][0]["run_id"] == run_body["run_id"]
        assert compare.json()["comparisons"][0]["maker_first"] is not None
        assert xaut_compare.json()["small_sample_warning"] is True
        assert xaut_compare.json()["comparisons"][4]["status"] == "UNSUPPORTED_EXCHANGE_LEVERAGE"

    with app.state.engine.connect() as connection:
        after = {
            table: connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
            for table in protected_tables
        }
        sandbox_tables = set(inspect(connection).get_table_names())
    assert before == after
    assert {"scalp_runs", "scalp_orders", "scalp_trades", "scalp_evaluations"}.issubset(sandbox_tables)
