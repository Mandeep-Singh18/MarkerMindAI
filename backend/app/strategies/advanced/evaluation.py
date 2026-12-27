from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.analysis.features import compute_features
from app.backtest.engine import BacktestEngine
from app.backtest.metrics import compute_risk_of_ruin_bootstrap
from app.risk.margin_calculator import ContractSpecDecimal
from app.risk.risk_gate import RiskPolicy
from app.services.risk_backtest_service import HTF_MAP, default_fallback_spec
from app.strategies.advanced import ADVANCED_STRATEGIES
from app.strategies.range_mean_reversion import RangeMeanReversionStrategy
from app.strategies.router import StrategyRouter
from app.strategies.trend_pullback import TrendPullbackStrategy
from app.strategies.volatility_breakout import VolatilityBreakoutStrategy

SYMBOLS = ("BTCUSD", "XAUTUSD")
TIMEFRAMES = ("15m", "1h")
STARTING_EQUITY_INR = Decimal("9000")
LEVERAGE = 25
MAX_HOLDING_BARS = 24
TRAIN_FRACTION = 0.70
MONTE_CARLO_SIMS = 1000
FAMILY_SIZE = len(ADVANCED_STRATEGIES) * len(SYMBOLS) * len(TIMEFRAMES)

CORE_STRATEGIES = (
    TrendPullbackStrategy,
    RangeMeanReversionStrategy,
    VolatilityBreakoutStrategy,
)


def _parameter_variants(strategy_id: str) -> tuple[dict[str, Any], ...]:
    variants: dict[str, tuple[dict[str, Any], ...]] = {
        "vwap_reversion": ({"band_sigma": Decimal("1.25")}, {"band_sigma": Decimal("1.75")}),
        "liquidity_sweep": ({"rvol_threshold": 1.25}, {"rvol_threshold": 1.75}),
        "fvg_retest": ({"lookback_bars": 6}, {"lookback_bars": 14}),
    }
    return variants[strategy_id]


def _load_frame(data_root: Path, symbol: str, timeframe: str) -> tuple[pd.DataFrame | None, str | None]:
    path = data_root / "processed" / "delta_india" / symbol / f"{timeframe}.parquet"
    if not path.is_file():
        return None, f"Missing Delta India dataset: {path.name}."
    frame = pd.read_parquet(path)
    required = {"timestamp_utc", "open", "high", "low", "close", "volume"}
    missing = required.difference(frame.columns)
    if missing:
        return None, f"Dataset is missing required columns: {', '.join(sorted(missing))}."
    frame = frame.copy()
    frame["timestamp_utc"] = pd.to_datetime(frame["timestamp_utc"], utc=True, errors="coerce")
    if frame["timestamp_utc"].isna().any():
        return None, "Dataset contains invalid timestamps."
    frame = frame.sort_values("timestamp_utc").reset_index(drop=True)
    if frame["timestamp_utc"].duplicated().any():
        return None, "Dataset contains duplicate timestamps; evaluation refused."
    numeric = frame[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
    values = numeric.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        return None, "Dataset contains non-finite OHLCV values."
    invalid = (
        (numeric[["open", "high", "low", "close"]] <= 0).any(axis=1)
        | (numeric["volume"] < 0)
        | (numeric["high"] < numeric["low"])
        | (numeric["high"] < numeric[["open", "close"]].max(axis=1))
        | (numeric["low"] > numeric[["open", "close"]].min(axis=1))
    )
    if invalid.any():
        return None, f"Dataset contains {int(invalid.sum())} invalid OHLCV rows."
    return frame, None


def _empty_metrics() -> dict[str, Any]:
    return {
        "trades_count": 0,
        "net_pnl_inr": None,
        "net_pnl_pct": None,
        "expectancy_inr": None,
        "average_r": None,
        "profit_factor": None,
        "max_drawdown_pct": None,
        "total_fees_gst_inr": None,
        "total_funding_inr": None,
        "total_slippage_inr": None,
        "ruin_prob_50pct": None,
        "ruin_prob_80pct": None,
    }


def _bootstrap_expectancy_lower_bound(trades: list[dict[str, Any]]) -> float | None:
    returns = np.asarray([float(trade["r_multiple"]) for trade in trades], dtype=float)
    if len(returns) < 5:
        return None
    block_size = min(3, len(returns))
    blocks = int(np.ceil(len(returns) / block_size))
    max_start = len(returns) - block_size + 1
    rng = np.random.default_rng(42)
    means = np.empty(MONTE_CARLO_SIMS, dtype=float)
    for simulation in range(MONTE_CARLO_SIMS):
        sample = []
        for _ in range(blocks):
            start = int(rng.integers(0, max_start))
            sample.extend(returns[start : start + block_size])
        means[simulation] = float(np.mean(sample[: len(returns)]))
    return round(float(np.quantile(means, 0.05 / FAMILY_SIZE)), 4)


def _run_backtest(
    *,
    data_root: Path,
    symbol: str,
    timeframe: str,
    strategy: Any,
    experimental: bool,
    slippage_multiplier: Decimal = Decimal("1"),
    minimum_rows: int = 300,
) -> dict[str, Any]:
    frame, load_warning = _load_frame(data_root, symbol, timeframe)
    if frame is None:
        return {
            "metrics": _empty_metrics(),
            "trades": [],
            "warning": load_warning,
            "training_rows": 0,
            "oos_rows": 0,
            "oos_start_utc": None,
            "oos_end_utc": None,
            "split_index": None,
            "data_rows": 0,
        }
    if len(frame) < minimum_rows:
        return {
            "metrics": _empty_metrics(),
            "trades": [],
            "warning": f"Only {len(frame)} rows; at least {minimum_rows} are required for an OOS split.",
            "training_rows": 0,
            "oos_rows": 0,
            "oos_start_utc": None,
            "oos_end_utc": None,
            "split_index": None,
            "data_rows": len(frame),
        }

    split_index = int(len(frame) * TRAIN_FRACTION)
    oos_rows = len(frame) - split_index
    if split_index < 60 or oos_rows <= MAX_HOLDING_BARS:
        return {
            "metrics": _empty_metrics(),
            "trades": [],
            "warning": "Chronological split leaves insufficient warmup or exit bars.",
            "training_rows": split_index,
            "oos_rows": oos_rows,
            "oos_start_utc": None,
            "oos_end_utc": None,
            "split_index": split_index,
            "data_rows": len(frame),
        }

    features = compute_features(frame)
    htf_name = HTF_MAP[timeframe]
    htf_frame, _ = _load_frame(data_root, symbol, htf_name)
    if htf_frame is None:
        htf_frame = pd.DataFrame()

    cutoff_index = len(frame) - MAX_HOLDING_BARS
    strategy.entry_cutoff_utc = frame.iloc[cutoff_index]["timestamp_utc"].to_pydatetime()
    router = StrategyRouter(strategies=[strategy], include_experimental=experimental)
    policy = RiskPolicy(
        usd_to_inr=Decimal("85"),
        gst_rate=Decimal("0.18"),
        fee_includes_gst=False,
        slippage_bps=Decimal("2") * slippage_multiplier,
    )
    engine = BacktestEngine(policy=policy, router=router)
    result = engine.run(
        spec=default_fallback_spec(symbol),
        df=frame,
        timeframe=timeframe,
        leverage=LEVERAGE,
        starting_equity_inr=STARTING_EQUITY_INR,
        sizing_mode="risk_sized",
        warmup_bars=split_index,
        htf_df=htf_frame,
        htf_name=htf_name,
        include_trades=True,
        max_holding_bars=MAX_HOLDING_BARS,
        features_df=features,
    )
    trades = result.get("trades", [])
    returns = [float(trade["return_on_equity"]) for trade in trades]
    risk_of_ruin = compute_risk_of_ruin_bootstrap(
        returns,
        ruin_drawdowns=(0.50, 0.80),
        n_sims=MONTE_CARLO_SIMS,
        block_size=3,
    )
    metrics = dict(result["metrics"])
    metrics.update(risk_of_ruin)
    return {
        "metrics": metrics,
        "trades": trades,
        "warning": None,
        "training_rows": split_index,
        "oos_rows": oos_rows,
        "oos_start_utc": frame.iloc[split_index]["timestamp_utc"].isoformat(),
        "oos_end_utc": frame.iloc[-1]["timestamp_utc"].isoformat(),
        "split_index": split_index,
        "data_rows": len(frame),
    }


def _result_row(
    *,
    strategy_id: str,
    strategy_name: str,
    strategy_version: str,
    strategy_type: str,
    symbol: str,
    timeframe: str,
    run: dict[str, Any],
    minimum_trades: int,
    status: str | None = None,
) -> dict[str, Any]:
    metrics = run["metrics"]
    trades = int(metrics["trades_count"])
    sample_warning = symbol == "XAUTUSD" or trades < minimum_trades
    warnings = []
    if trades < minimum_trades:
        warnings.append(f"{trades} OOS trades; {minimum_trades} required.")
    if symbol == "XAUTUSD":
        warnings.append("SMALL_SAMPLE_WARNING")
    if run["warning"]:
        warnings.append(run["warning"])
    if status is None:
        if trades < minimum_trades:
            status = "HOLD_INSUFFICIENT_SAMPLE"
        elif metrics["average_r"] is None or float(metrics["average_r"]) <= 0:
            status = "REJECTED_NEGATIVE_EDGE"
        else:
            status = "REQUIRES_ROBUSTNESS_GATE"
    return {
        "strategy_id": strategy_id,
        "strategy_name": strategy_name,
        "strategy_version": strategy_version,
        "strategy_type": strategy_type,
        "symbol": symbol,
        "timeframe": timeframe,
        "leverage": LEVERAGE,
        "sizing_mode": "risk_sized",
        "data_rows": run["data_rows"],
        "training_rows": run["training_rows"],
        "oos_rows": run["oos_rows"],
        "oos_start_utc": run["oos_start_utc"],
        "oos_end_utc": run["oos_end_utc"],
        "minimum_trade_count": minimum_trades,
        "sample_size_warning": sample_warning,
        "warnings": warnings,
        "metrics": metrics,
        "verdict": status,
    }


def _parameter_sensitivity(
    *,
    strategy_class: type,
    strategy_id: str,
    symbol: str,
    timeframe: str,
    data_root: Path,
) -> list[dict[str, Any]]:
    results = []
    for params in _parameter_variants(strategy_id):
        run = _run_backtest(
            data_root=data_root,
            symbol=symbol,
            timeframe=timeframe,
            strategy=strategy_class(**params),
            experimental=True,
        )
        results.append(
            {
                "parameters": {key: str(value) for key, value in params.items()},
                "trade_count": run["metrics"]["trades_count"],
                "expectancy_r": run["metrics"]["average_r"],
                "profit_factor": run["metrics"]["profit_factor"],
                "net_pnl_inr": run["metrics"]["net_pnl_inr"],
                "warning": run["warning"],
            }
        )
    return results


def _aggregate_strategy(
    strategy_id: str,
    rows: list[dict[str, Any]],
    robust_rows: list[dict[str, Any]],
    minimum_trades: int,
) -> dict[str, Any]:
    trade_count = sum(row["metrics"]["trades_count"] for row in rows)
    pnl = sum(
        (Decimal(row["metrics"]["net_pnl_inr"]) for row in rows if row["metrics"]["net_pnl_inr"] is not None),
        Decimal("0"),
    )
    traded = [row for row in rows if row["metrics"]["trades_count"]]
    all_trades = [trade for row in robust_rows for trade in row.pop("_trades", [])]
    avg_r = (
        sum(float(trade["r_multiple"]) for trade in all_trades) / len(all_trades)
        if all_trades
        else None
    )
    wins = [Decimal(trade["net_pnl_inr"]) for trade in all_trades if Decimal(trade["net_pnl_inr"]) > 0]
    losses = [Decimal(trade["net_pnl_inr"]) for trade in all_trades if Decimal(trade["net_pnl_inr"]) < 0]
    pf = float(sum(wins) / abs(sum(losses))) if losses else None
    worst_dd = max(
        (float(row["metrics"]["max_drawdown_pct"]) for row in traded if row["metrics"]["max_drawdown_pct"] is not None),
        default=None,
    )
    cost_pass = all(row["cost_sensitivity_passed"] for row in robust_rows)
    parameter_pass = all(row["parameter_sensitivity_passed"] for row in robust_rows)
    bootstrap_pass = all(
        row["multiple_testing_adjusted_expectancy_lower_bound_r"] is not None
        and row["multiple_testing_adjusted_expectancy_lower_bound_r"] > 0
        for row in robust_rows
    )
    any_well_sampled_negative = any(
        row["metrics"]["trades_count"] >= minimum_trades
        and row["metrics"]["average_r"] is not None
        and float(row["metrics"]["average_r"]) <= 0
        for row in rows
    )
    if any_well_sampled_negative or (trade_count >= minimum_trades and (avg_r is None or avg_r <= 0)):
        verdict = "REJECTED_NEGATIVE_EDGE"
    elif trade_count < minimum_trades:
        verdict = "HOLD_INSUFFICIENT_SAMPLE"
    elif not cost_pass or not parameter_pass:
        verdict = "REJECTED_NEGATIVE_EDGE"
    elif not bootstrap_pass:
        verdict = "HOLD_INSUFFICIENT_SAMPLE"
    else:
        verdict = "PROMOTED_FOR_PAPER_TRIAL"
    return {
        "strategy_id": strategy_id,
        "trade_count": trade_count,
        "net_pnl_inr": str(pnl.quantize(Decimal("0.01"))),
        "expectancy_r": round(avg_r, 4) if avg_r is not None else None,
        "profit_factor": round(pf, 4) if pf is not None else None,
        "max_drawdown_pct": round(worst_dd, 2) if worst_dd is not None else None,
        "minimum_trade_count": minimum_trades,
        "sample_size_warning": trade_count < minimum_trades or any(
            item["symbol"] == "XAUTUSD" for item in rows
        ),
        "cost_sensitivity_passed": cost_pass,
        "parameter_sensitivity_passed": parameter_pass,
        "multiple_testing_adjusted_expectancy_passed": bootstrap_pass,
        "verdict": verdict,
        "paper_baseline_enabled": False,
        "experimental": True,
    }


def evaluate_advanced_strategies(
    data_root: Path,
    minimum_trades: int = 100,
) -> dict[str, Any]:
    if minimum_trades < 1:
        raise ValueError("minimum_trades must be positive.")
    evaluations: list[dict[str, Any]] = []
    robust_rows: list[dict[str, Any]] = []
    summaries = []

    for strategy_class in ADVANCED_STRATEGIES:
        strategy_rows: list[dict[str, Any]] = []
        strategy_robust_rows: list[dict[str, Any]] = []
        for symbol in SYMBOLS:
            for timeframe in TIMEFRAMES:
                baseline = _run_backtest(
                    data_root=data_root,
                    symbol=symbol,
                    timeframe=timeframe,
                    strategy=strategy_class(),
                    experimental=True,
                )
                row = _result_row(
                    strategy_id=strategy_class.strategy_id,
                    strategy_name=strategy_class.name,
                    strategy_version=strategy_class.version,
                    strategy_type="EXPERIMENTAL",
                    symbol=symbol,
                    timeframe=timeframe,
                    run=baseline,
                    minimum_trades=minimum_trades,
                )
                trades = baseline["trades"]
                row["metrics"]["ruin_prob_50pct"] = baseline["metrics"].get("ruin_prob_50pct")
                row["metrics"]["ruin_prob_80pct"] = baseline["metrics"].get("ruin_prob_80pct")
                row["multiple_testing_adjusted_expectancy_lower_bound_r"] = (
                    _bootstrap_expectancy_lower_bound(trades)
                )
                row["multiple_testing_family_size"] = FAMILY_SIZE
                row["parameter_sensitivity"] = _parameter_sensitivity(
                    strategy_class=strategy_class,
                    strategy_id=strategy_class.strategy_id,
                    symbol=symbol,
                    timeframe=timeframe,
                    data_root=data_root,
                )
                row["parameter_sensitivity_passed"] = bool(row["parameter_sensitivity"]) and all(
                    item["trade_count"] > 0
                    and item["expectancy_r"] is not None
                    and float(item["expectancy_r"]) > 0
                    for item in row["parameter_sensitivity"]
                )
                high_cost = _run_backtest(
                    data_root=data_root,
                    symbol=symbol,
                    timeframe=timeframe,
                    strategy=strategy_class(),
                    experimental=True,
                    slippage_multiplier=Decimal("1.5"),
                )
                row["cost_sensitivity"] = [
                    {"slippage_multiplier": "1.0", "metrics": baseline["metrics"]},
                    {"slippage_multiplier": "1.5", "metrics": high_cost["metrics"]},
                ]
                row["cost_sensitivity_passed"] = all(
                    result["metrics"]["trades_count"] > 0
                    and result["metrics"]["average_r"] is not None
                    and float(result["metrics"]["average_r"]) > 0
                    for result in (baseline, high_cost)
                )
                row["verdict"] = (
                    "HOLD_INSUFFICIENT_SAMPLE"
                    if baseline["metrics"]["trades_count"] < minimum_trades
                    else "REJECTED_NEGATIVE_EDGE"
                    if baseline["metrics"]["average_r"] is None
                    or float(baseline["metrics"]["average_r"]) <= 0
                    else "REQUIRES_ROBUSTNESS_GATE"
                )
                strategy_rows.append(row)
                evaluations.append(row)
                strategy_robust_rows.append(
                    {
                        "cost_sensitivity_passed": row["cost_sensitivity_passed"],
                        "parameter_sensitivity_passed": row["parameter_sensitivity_passed"],
                        "multiple_testing_adjusted_expectancy_lower_bound_r": row[
                            "multiple_testing_adjusted_expectancy_lower_bound_r"
                        ],
                        "_trades": trades,
                    }
                )
        robust_rows.extend(strategy_robust_rows)
        summaries.append(
            _aggregate_strategy(
                strategy_class.strategy_id,
                strategy_rows,
                strategy_robust_rows,
                minimum_trades,
            )
        )

    for strategy_class in CORE_STRATEGIES:
        for symbol in SYMBOLS:
            for timeframe in TIMEFRAMES:
                run = _run_backtest(
                    data_root=data_root,
                    symbol=symbol,
                    timeframe=timeframe,
                    strategy=strategy_class(),
                    experimental=False,
                )
                evaluations.append(
                    _result_row(
                        strategy_id=strategy_class.strategy_id,
                        strategy_name=strategy_class.name,
                        strategy_version=strategy_class.version,
                        strategy_type="CORE",
                        symbol=symbol,
                        timeframe=timeframe,
                        run=run,
                        minimum_trades=minimum_trades,
                        status="CORE_BASELINE",
                    )
                )

    return {
        "status": "COMPLETED",
        "generated_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
        "data_source": "backend/data/processed/delta_india only",
        "paper_trading_only": True,
        "real_order_placement_enabled": False,
        "evaluation_design": {
            "symbols": list(SYMBOLS),
            "timeframes": list(TIMEFRAMES),
            "leverage": LEVERAGE,
            "sizing_mode": "risk_sized",
            "starting_equity_inr": str(STARTING_EQUITY_INR),
            "chronological_split": "70% history / 30% out-of-sample",
            "maximum_holding_bars": MAX_HOLDING_BARS,
            "slippage_sensitivity": ["1.0x", "1.5x"],
            "monte_carlo_simulations": MONTE_CARLO_SIMS,
            "block_size_trades": 3,
            "multiple_testing_family_size": FAMILY_SIZE,
            "multiple_testing_adjusted_alpha": round(0.05 / FAMILY_SIZE, 8),
            "minimum_trade_count": minimum_trades,
            "cost_assumptions": {
                "usd_to_inr": "85",
                "gst_rate": "0.18",
                "fee_includes_gst": False,
                "btc_funding_interval_hours": 8,
                "xaut_funding_interval_hours": 4,
            },
        },
        "strategy_summary": summaries,
        "evaluations": evaluations,
    }
