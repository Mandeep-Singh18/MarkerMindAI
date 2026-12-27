from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

import numpy as np

from app.risk.margin_calculator import HUNDRED, ZERO, q_dec

BARS_PER_YEAR: dict[str, int] = {
    "1m": 525600,
    "15m": 35040,
    "1h": 8760,
    "4h": 2190,
    "1d": 365,
}


def compute_risk_of_ruin_bootstrap(
    trade_returns: list[float],
    ruin_drawdowns: tuple[float, float] = (0.50, 0.80),
    n_sims: int = 300,
    block_size: int = 3,
    seed: int = 42,
) -> dict[str, float]:
    """Deterministic block-bootstrap Monte Carlo Risk of Ruin estimator."""
    n = len(trade_returns)
    if n < 5:
        return {f"ruin_prob_{int(dd * 100)}pct": 0.0 for dd in ruin_drawdowns}

    rng = np.random.default_rng(seed)
    arr = np.asarray(trade_returns, dtype=float)
    effective_block = max(1, min(block_size, n))
    num_blocks = max(1, math.ceil(n / effective_block))
    max_start = max(1, n - effective_block + 1)

    hits = {dd: 0 for dd in ruin_drawdowns}
    for _ in range(n_sims):
        sampled: list[float] = []
        for _b in range(num_blocks):
            idx = int(rng.integers(0, max_start))
            sampled.extend(arr[idx : idx + effective_block].tolist())
        sampled = sampled[:n]

        equity = 1.0
        peak = 1.0
        max_dd = 0.0
        for r in sampled:
            equity *= max(0.0, 1.0 + r)
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak if peak > 0 else 1.0
            if dd > max_dd:
                max_dd = dd
            if equity <= 0.0:
                max_dd = 1.0
                break
        for dd_thresh in ruin_drawdowns:
            if max_dd >= dd_thresh:
                hits[dd_thresh] += 1

    return {
        f"ruin_prob_{int(dd * 100)}pct": round((hits[dd] / n_sims) * 100.0, 2)
        for dd in ruin_drawdowns
    }


def compute_backtest_metrics(
    starting_equity_inr: Decimal,
    ending_equity_inr: Decimal,
    equity_curve: list[float],
    trades: list[dict[str, Any]],
    timeframe: str,
) -> dict[str, Any]:
    """Compute cost-adjusted backtest performance metrics."""
    net_pnl = ending_equity_inr - starting_equity_inr
    net_pnl_pct = (
        (net_pnl / starting_equity_inr) * HUNDRED if starting_equity_inr > ZERO else ZERO
    )

    n_trades = len(trades)
    pnls = [float(Decimal(t["net_pnl_inr"])) for t in trades]
    r_multiples = [float(t["r_multiple"]) for t in trades if t.get("r_multiple") is not None]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    liquidations = sum(1 for t in trades if t.get("exit_reason") == "LIQUIDATION")

    win_rate = (len(wins) / n_trades * 100.0) if n_trades > 0 else 0.0
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = round(gross_profit / gross_loss, 4) if gross_loss > 0 else None
    expectancy = round(sum(pnls) / n_trades, 2) if n_trades > 0 else 0.0
    avg_r = round(sum(r_multiples) / len(r_multiples), 3) if r_multiples else 0.0
    liq_freq_pct = round((liquidations / n_trades * 100.0), 2) if n_trades > 0 else 0.0

    # Max drawdown from equity curve
    peak = float(starting_equity_inr)
    max_dd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (peak - eq) / peak
            if dd > max_dd:
                max_dd = dd
    max_dd_pct = round(max_dd * 100.0, 2)

    # Bar-level returns for Sharpe / Sortino
    sharpe = None
    sortino = None
    calmar = None
    ann_factor = BARS_PER_YEAR.get(timeframe, 8760)
    if len(equity_curve) >= 3:
        eq_arr = np.asarray(equity_curve, dtype=float)
        prev = eq_arr[:-1]
        valid = prev > 0
        bar_rets = np.where(valid, (eq_arr[1:] - prev) / np.where(valid, prev, 1.0), 0.0)
        std = float(np.std(bar_rets))
        mean = float(np.mean(bar_rets))
        if std > 1e-12:
            sharpe = round((mean / std) * math.sqrt(ann_factor), 3)
        downside = bar_rets[bar_rets < 0]
        if len(downside) >= 2:
            d_std = float(np.std(downside))
            if d_std > 1e-12:
                sortino = round((mean / d_std) * math.sqrt(ann_factor), 3)
        if max_dd > 1e-6:
            total_ret = float(net_pnl_pct) / 100.0
            calmar = round(total_ret / max_dd, 3)

    trade_rets = [float(t["return_on_equity"]) for t in trades]
    ror = compute_risk_of_ruin_bootstrap(trade_rets)

    total_fees = sum((Decimal(t["fees_gst_inr"]) for t in trades), ZERO)
    total_funding = sum((Decimal(t["funding_inr"]) for t in trades), ZERO)
    total_slippage = sum((Decimal(t["slippage_inr"]) for t in trades), ZERO)

    return {
        "starting_equity_inr": str(q_dec(starting_equity_inr, "0.01")),
        "ending_equity_inr": str(q_dec(ending_equity_inr, "0.01")),
        "net_pnl_inr": str(q_dec(net_pnl, "0.01")),
        "net_pnl_pct": str(q_dec(net_pnl_pct, "0.01")),
        "trades_count": n_trades,
        "wins_count": len(wins),
        "losses_count": len(losses),
        "liquidations_count": liquidations,
        "liquidation_freq_pct": liq_freq_pct,
        "win_rate_pct": f"{win_rate:.2f}",
        "profit_factor": f"{profit_factor:.4f}" if profit_factor is not None else None,
        "expectancy_inr": f"{expectancy:.2f}",
        "average_r": avg_r,
        "max_drawdown_pct": f"{max_dd_pct:.2f}",
        "sharpe_ratio": f"{sharpe:.3f}" if sharpe is not None else None,
        "sortino_ratio": f"{sortino:.3f}" if sortino is not None else None,
        "calmar_ratio": f"{calmar:.3f}" if calmar is not None else None,
        "total_fees_gst_inr": str(q_dec(total_fees, "0.01")),
        "total_funding_inr": str(q_dec(total_funding, "0.01")),
        "total_slippage_inr": str(q_dec(total_slippage, "0.01")),
        **ror,
    }
