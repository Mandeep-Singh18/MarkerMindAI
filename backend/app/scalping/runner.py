from __future__ import annotations

from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd

from app.risk.margin_calculator import (
    CONTRACT_FUNDING_INTERVAL_HOURS,
    ContractSpecDecimal,
    calculate_fee_with_gst,
    calculate_liquidation_prices,
    compute_lots_for_fixed_margin,
    compute_lots_for_risk_budget,
    estimate_funding_cost_usd,
    maintenance_margin_rate_for_notional,
)
from app.scalping.execution_model import (
    ExecutionConfig,
    FillMode,
    LOW_FIDELITY_CANDLE_PROXY,
    TAPE_L2_REPLAY,
    TapeReplay,
    simulate_entry,
)
from app.scalping.micro_features import build_micro_features
from app.scalping.strategies import ScalpSignal, STRATEGY_VERSIONS, generate_signal

USD_TO_INR_DELTA = Decimal("85")
GST_RATE = Decimal("0.18")
FEE_INCLUDES_GST = False
LEVERAGE_SCENARIOS = (25, 50, 75, 100, 125, 150, 175, 200)
SIZING_MODES = ("risk_sized", "fixed_margin_test")
FILL_MODES: tuple[FillMode, ...] = ("maker_first", "taker_only", "hybrid")
MAX_HOLD_BARS = 30


def run_experiment(
    candles: pd.DataFrame,
    spec: ContractSpecDecimal,
    *,
    starting_equity_inr: Decimal = Decimal("9000"),
    execution_config: ExecutionConfig | None = None,
    tape: TapeReplay | None = None,
    minimum_sample_size: int = 100,
) -> dict[str, Any]:
    """Run isolated experimental strategies without invoking core paper/backtest services."""
    if starting_equity_inr <= 0:
        raise ValueError("starting_equity_inr must be positive.")
    if len(candles) < 60:
        raise ValueError("At least 60 one-minute candles are required.")
    if minimum_sample_size < 1:
        raise ValueError("minimum_sample_size must be positive.")

    candles = candles.reset_index(drop=True).copy()
    config = execution_config or ExecutionConfig()
    fidelity = TAPE_L2_REPLAY if tape is not None and tape.has_usable_l2 else LOW_FIDELITY_CANDLE_PROXY
    tape_features = tape.feature_frame() if tape is not None else None
    features = build_micro_features(
        candles,
        spread_bps=float(config.spread_bps),
        tape_features=tape_features,
    )
    signal_maps = {
        strategy_id: {
            index: signal
            for index in range(20, len(features) - 1)
            if (
                signal := generate_signal(
                    strategy_id,
                    features,
                    index,
                    spec,
                    spread_bps=config.spread_bps,
                    slippage_bps=config.slippage_bps,
                )
            ) is not None
        }
        for strategy_id in STRATEGY_VERSIONS
    }

    evaluations: list[dict[str, Any]] = []
    for strategy_id, signals in signal_maps.items():
        for leverage in LEVERAGE_SCENARIOS:
            for sizing_mode in SIZING_MODES:
                for fill_mode in FILL_MODES:
                    evaluations.append(
                        _run_scenario(
                            candles=candles,
                            signals=signals,
                            spec=spec,
                            strategy_id=strategy_id,
                            leverage=leverage,
                            sizing_mode=sizing_mode,
                            fill_mode=fill_mode,
                            starting_equity_inr=starting_equity_inr,
                            config=config,
                            tape=tape if fidelity == TAPE_L2_REPLAY else None,
                            fidelity=fidelity,
                            minimum_sample_size=minimum_sample_size,
                        )
                    )

    return {
        "namespace": "scalping",
        "symbol": spec.symbol,
        "timeframe": "1m",
        "fidelity": fidelity,
        "small_sample_warning": spec.symbol.upper() == "XAUTUSD",
        "unsupported_leverage_scenarios": [
            leverage for leverage in LEVERAGE_SCENARIOS if Decimal(str(leverage)) > spec.max_leverage
        ],
        "configuration": {
            "usd_to_inr_delta": str(USD_TO_INR_DELTA),
            "gst_rate": str(GST_RATE),
            "fee_includes_gst": FEE_INCLUDES_GST,
            "funding_interval_hours": CONTRACT_FUNDING_INTERVAL_HOURS.get(
                spec.symbol.upper(), spec.funding_interval_hours
            ),
            "latency_ms": config.latency_ms,
            "latency_proxy": "next_bar" if fidelity == LOW_FIDELITY_CANDLE_PROXY else "tape_timestamp",
            "order_expiry_bars": config.order_expiry_bars,
            "spread_bps": str(config.spread_bps),
            "slippage_bps": str(config.slippage_bps),
            "starting_equity_inr": str(starting_equity_inr),
            "maximum_hold_bars": MAX_HOLD_BARS,
        },
        "evaluations": evaluations,
    }


def _run_scenario(
    *,
    candles: pd.DataFrame,
    signals: dict[int, ScalpSignal],
    spec: ContractSpecDecimal,
    strategy_id: str,
    leverage: int,
    sizing_mode: str,
    fill_mode: FillMode,
    starting_equity_inr: Decimal,
    config: ExecutionConfig,
    tape: TapeReplay | None,
    fidelity: str,
    minimum_sample_size: int,
) -> dict[str, Any]:
    scenario_key = f"{strategy_id}:{leverage}x:{sizing_mode}:{fill_mode}"
    if Decimal(str(leverage)) > spec.max_leverage:
        return {
            "scenario_key": scenario_key,
            "strategy_id": strategy_id,
            "strategy_version": STRATEGY_VERSIONS[strategy_id],
            "leverage": leverage,
            "sizing_mode": sizing_mode,
            "fill_mode": fill_mode,
            "supported_leverage": False,
            "status": "UNSUPPORTED_EXCHANGE_LEVERAGE",
            "fidelity": fidelity,
            "metrics": _empty_metrics(starting_equity_inr, "UNSUPPORTED_EXCHANGE_LEVERAGE"),
            "orders": [],
            "trades": [],
        }

    equity = starting_equity_inr
    equity_curve = [equity]
    trades: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []
    index = 20
    while index < len(candles) - 1:
        signal = signals.get(index)
        if signal is None:
            index += 1
            continue

        lots = _size_position(
            sizing_mode=sizing_mode,
            spec=spec,
            entry_price=signal.reference_price,
            stop_loss=signal.stop_loss,
            leverage=leverage,
            equity=equity,
        )
        if lots < spec.min_lots:
            index += 1
            continue

        entry = simulate_entry(
            candles=candles,
            signal_index=index,
            side=signal.side,
            reference_price=signal.reference_price,
            requested_lots=lots,
            fill_mode=fill_mode,
            config=config,
            tape=tape,
        )
        orders.append(
            {
                "scenario_key": scenario_key,
                "order_type": "ENTRY",
                "side": signal.side,
                "status": entry.status,
                "requested_lots": entry.requested_lots,
                "filled_lots": entry.filled_lots,
                "fill_mode": fill_mode,
                "maker_lots": entry.maker_lots,
                "taker_lots": entry.taker_lots,
                "limit_price": str(signal.reference_price),
                "average_fill_price": str(entry.fill_price) if entry.fill_price is not None else None,
                "note": entry.note,
                "fidelity": fidelity,
            }
        )
        if entry.fill_price is None or entry.fill_index is None or entry.filled_lots == 0:
            index = max(index + 1, index + config.order_expiry_bars + 1)
            continue

        exit_result = _find_exit(
            candles=candles,
            side=signal.side,
            entry_index=entry.fill_index,
            entry_price=entry.fill_price,
            stop_distance=abs(signal.reference_price - signal.stop_loss),
            target_distance=signal.expected_target_move,
            spec=spec,
            leverage=leverage,
            lots=entry.filled_lots,
            config=config,
        )
        if exit_result is None:
            break
        trade = _settle_trade(
            candles=candles,
            signal=signal,
            entry=entry,
            exit_result=exit_result,
            spec=spec,
            leverage=leverage,
            lots=entry.filled_lots,
            equity_before=equity,
        )
        trade.update(
            {
                "scenario_key": scenario_key,
                "strategy_id": strategy_id,
                "strategy_version": STRATEGY_VERSIONS[strategy_id],
                "leverage": leverage,
                "sizing_mode": sizing_mode,
                "fill_mode": fill_mode,
                "fidelity": fidelity,
            }
        )
        trades.append(trade)
        equity = max(Decimal("0"), equity + Decimal(trade["net_pnl_inr"]))
        equity_curve.append(equity)
        orders.append(
            {
                "scenario_key": scenario_key,
                "order_type": "EXIT",
                "side": "SHORT" if signal.side == "LONG" else "LONG",
                "status": "FILLED",
                "requested_lots": entry.filled_lots,
                "filled_lots": entry.filled_lots,
                "fill_mode": "maker_first" if exit_result["exit_reason"] == "TAKE_PROFIT" else "taker_only",
                "maker_lots": entry.filled_lots if exit_result["exit_reason"] == "TAKE_PROFIT" else 0,
                "taker_lots": 0 if exit_result["exit_reason"] == "TAKE_PROFIT" else entry.filled_lots,
                "limit_price": str(exit_result["reference_exit_price"]),
                "average_fill_price": str(exit_result["execution_exit_price"]),
                "note": exit_result["exit_reason"],
                "fidelity": fidelity,
            }
        )
        index = exit_result["exit_index"] + 1

    metrics = _compute_metrics(
        trades=trades,
        equity_curve=equity_curve,
        starting_equity=starting_equity_inr,
        fidelity=fidelity,
        minimum_sample_size=minimum_sample_size,
    )
    return {
        "scenario_key": scenario_key,
        "strategy_id": strategy_id,
        "strategy_version": STRATEGY_VERSIONS[strategy_id],
        "leverage": leverage,
        "sizing_mode": sizing_mode,
        "fill_mode": fill_mode,
        "supported_leverage": True,
        "status": "COMPLETED",
        "fidelity": fidelity,
        "metrics": metrics,
        "orders": orders,
        "trades": trades,
    }


def _size_position(
    *,
    sizing_mode: str,
    spec: ContractSpecDecimal,
    entry_price: Decimal,
    stop_loss: Decimal,
    leverage: int,
    equity: Decimal,
) -> int:
    if sizing_mode == "risk_sized":
        risk_lots = compute_lots_for_risk_budget(
            spec=spec,
            entry_price=entry_price,
            stop_loss=stop_loss,
            risk_budget_inr=equity * Decimal("0.0025"),
            fx_usd_to_inr=USD_TO_INR_DELTA,
        )
        margin_lots = compute_lots_for_fixed_margin(
            spec=spec,
            entry_price=entry_price,
            margin_budget_inr=equity * Decimal("0.95"),
            leverage=leverage,
            fx_usd_to_inr=USD_TO_INR_DELTA,
        )
        return min(risk_lots, margin_lots)
    margin_budget = equity * Decimal("0.05")
    return compute_lots_for_fixed_margin(
        spec=spec,
        entry_price=entry_price,
        margin_budget_inr=margin_budget,
        leverage=leverage,
        fx_usd_to_inr=USD_TO_INR_DELTA,
    )


def _find_exit(
    *,
    candles: pd.DataFrame,
    side: str,
    entry_index: int,
    entry_price: Decimal,
    stop_distance: Decimal,
    target_distance: Decimal,
    spec: ContractSpecDecimal,
    leverage: int,
    lots: int,
    config: ExecutionConfig,
) -> dict[str, Any] | None:
    side_u = side.upper()
    stop = entry_price - stop_distance if side_u == "LONG" else entry_price + stop_distance
    target = entry_price + target_distance if side_u == "LONG" else entry_price - target_distance
    quantity = spec.contract_value * Decimal(lots)
    notional = entry_price * quantity
    mm_rate = maintenance_margin_rate_for_notional(spec, notional)
    _, liquidation_price, _ = calculate_liquidation_prices(
        side=side_u,
        entry_price=entry_price,
        leverage=Decimal(leverage),
        mm_rate=mm_rate,
        exit_fee_rate=spec.taker_fee_rate,
        gst_rate=GST_RATE,
        fee_includes_gst=FEE_INCLUDES_GST,
    )
    last_index = min(len(candles) - 1, entry_index + MAX_HOLD_BARS)
    buffer = config.crossing_buffer_bps / Decimal("10000")
    for idx in range(entry_index, last_index + 1):
        bar = candles.iloc[idx]
        high, low = Decimal(str(bar["high"])), Decimal(str(bar["low"]))
        if side_u == "LONG":
            if low <= liquidation_price:
                reason, reference_exit = "LIQUIDATION", liquidation_price
            elif low <= stop:
                reason, reference_exit = "STOP_LOSS", stop
            elif high > target * (Decimal("1") + buffer):
                reason, reference_exit = "TAKE_PROFIT", target
            else:
                reason = ""
                reference_exit = Decimal("0")
        else:
            if high >= liquidation_price:
                reason, reference_exit = "LIQUIDATION", liquidation_price
            elif high >= stop:
                reason, reference_exit = "STOP_LOSS", stop
            elif low < target * (Decimal("1") - buffer):
                reason, reference_exit = "TAKE_PROFIT", target
            else:
                reason = ""
                reference_exit = Decimal("0")
        if reason:
            opening_price = Decimal(str(bar["open"]))
            if reason == "TAKE_PROFIT":
                reference_exit = (
                    max(reference_exit, opening_price)
                    if side_u == "LONG"
                    else min(reference_exit, opening_price)
                )
            else:
                reference_exit = (
                    min(reference_exit, opening_price)
                    if side_u == "LONG"
                    else max(reference_exit, opening_price)
                )
            return _exit_price_result(
                idx, reason, reference_exit, side_u, config
            )
        if idx == last_index or idx - entry_index >= MAX_HOLD_BARS:
            close = Decimal(str(bar["close"]))
            return _exit_price_result(idx, "TIMEOUT", close, side_u, config)
    return None


def _exit_price_result(
    index: int,
    reason: str,
    reference_price: Decimal,
    side: str,
    config: ExecutionConfig,
) -> dict[str, Any]:
    if reason == "TAKE_PROFIT":
        execution_price = reference_price
    else:
        half_spread = config.spread_bps / Decimal("20000")
        slippage = config.slippage_bps / Decimal("10000")
        multiplier = (
            Decimal("1") - half_spread - slippage
            if side == "LONG"
            else Decimal("1") + half_spread + slippage
        )
        execution_price = reference_price * multiplier
    return {
        "exit_index": index,
        "exit_reason": reason,
        "reference_exit_price": reference_price,
        "execution_exit_price": execution_price,
    }


def _settle_trade(
    *,
    candles: pd.DataFrame,
    signal: ScalpSignal,
    entry: Any,
    exit_result: dict[str, Any],
    spec: ContractSpecDecimal,
    leverage: int,
    lots: int,
    equity_before: Decimal,
) -> dict[str, Any]:
    side = signal.side
    direction = Decimal("1") if side == "LONG" else Decimal("-1")
    quantity = spec.contract_value * Decimal(lots)
    entry_price = entry.fill_price
    reference_exit = exit_result["reference_exit_price"]
    execution_exit = exit_result["execution_exit_price"]
    reference_gross_usd = (reference_exit - signal.reference_price) * direction * quantity
    actual_gross_usd = (execution_exit - entry_price) * direction * quantity
    entry_maker_lots = entry.maker_lots
    entry_taker_lots = entry.taker_lots
    if entry_maker_lots + entry_taker_lots == 0:
        if entry.is_maker:
            entry_maker_lots = lots
        else:
            entry_taker_lots = lots
    maker_entry_price = entry.maker_average_price or entry_price
    taker_entry_price = entry.taker_average_price or entry_price
    maker_entry_fee = _fee_inr(
        maker_entry_price * spec.contract_value * Decimal(entry_maker_lots),
        spec.maker_fee_rate,
    )
    taker_entry_fee = _fee_inr(
        taker_entry_price * spec.contract_value * Decimal(entry_taker_lots),
        spec.taker_fee_rate,
    )
    exit_is_maker = exit_result["exit_reason"] == "TAKE_PROFIT"
    exit_fee = _fee_inr(
        execution_exit * quantity,
        spec.maker_fee_rate if exit_is_maker else spec.taker_fee_rate,
    )
    maker_fee = maker_entry_fee + (exit_fee if exit_is_maker else Decimal("0"))
    taker_fee = taker_entry_fee + (exit_fee if not exit_is_maker else Decimal("0"))
    held_seconds = (
        pd.Timestamp(candles.iloc[exit_result["exit_index"]]["timestamp_utc"])
        - pd.Timestamp(candles.iloc[entry.fill_index]["timestamp_utc"])
    ).total_seconds()
    holding_hours = Decimal(str(max(0.0, held_seconds) / 3600))
    funding = estimate_funding_cost_usd(
        notional_usd=entry_price * quantity,
        funding_rate_per_interval=Decimal("0.00005"),
        holding_hours=holding_hours,
        interval_hours=CONTRACT_FUNDING_INTERVAL_HOURS.get(
            spec.symbol.upper(), spec.funding_interval_hours
        ),
        side=side,
    ) * USD_TO_INR_DELTA
    fees = maker_fee + taker_fee
    net_pnl_inr = actual_gross_usd * USD_TO_INR_DELTA - fees - funding
    if exit_result["exit_reason"] == "LIQUIDATION":
        margin_inr = entry_price * quantity / Decimal(leverage) * USD_TO_INR_DELTA
        net_pnl_inr = max(-margin_inr, net_pnl_inr)
    gross_pnl_inr = reference_gross_usd * USD_TO_INR_DELTA
    slippage_inr = gross_pnl_inr - actual_gross_usd * USD_TO_INR_DELTA
    entry_timestamp = pd.Timestamp(candles.iloc[entry.fill_index]["timestamp_utc"])
    exit_timestamp = pd.Timestamp(candles.iloc[exit_result["exit_index"]]["timestamp_utc"])
    return {
        "side": side,
        "lots": lots,
        "leverage": leverage,
        "entry_time_utc": entry_timestamp.isoformat(),
        "exit_time_utc": exit_timestamp.isoformat(),
        "entry_price": str(entry_price),
        "reference_entry_price": str(signal.reference_price),
        "exit_price": str(execution_exit),
        "reference_exit_price": str(reference_exit),
        "exit_reason": exit_result["exit_reason"],
        "gross_pnl_inr": str(gross_pnl_inr),
        "net_pnl_inr": str(net_pnl_inr),
        "fees_gst_inr": str(fees),
        "maker_fee_gst_inr": str(maker_fee),
        "taker_fee_gst_inr": str(taker_fee),
        "funding_inr": str(funding),
        "slippage_inr": str(slippage_inr),
        "entry_maker_lots": entry_maker_lots,
        "entry_taker_lots": entry_taker_lots,
        "exit_maker": exit_is_maker,
        "hold_seconds": held_seconds,
        "hold_bars": exit_result["exit_index"] - entry.fill_index,
        "equity_before_inr": str(equity_before),
    }


def _fee_inr(notional_usd: Decimal, fee_rate: Decimal) -> Decimal:
    _, _, total = calculate_fee_with_gst(
        notional_usd, fee_rate, GST_RATE, fee_includes_gst=FEE_INCLUDES_GST
    )
    return total * USD_TO_INR_DELTA


def _compute_metrics(
    *,
    trades: list[dict[str, Any]],
    equity_curve: list[Decimal],
    starting_equity: Decimal,
    fidelity: str,
    minimum_sample_size: int,
) -> dict[str, Any]:
    pnls = [Decimal(trade["net_pnl_inr"]) for trade in trades]
    gross = [Decimal(trade["gross_pnl_inr"]) for trade in trades]
    ending_equity = equity_curve[-1]
    wins = [pnl for pnl in pnls if pnl > 0]
    losses = [pnl for pnl in pnls if pnl < 0]
    positive_gross = sum((max(Decimal("0"), pnl) for pnl in gross), Decimal("0"))
    total_fees = sum((Decimal(trade["fees_gst_inr"]) for trade in trades), Decimal("0"))
    profit_factor = (
        sum(wins, Decimal("0")) / abs(sum(losses, Decimal("0")))
        if losses
        else (Decimal("0") if not wins else None)
    )
    returns = np.asarray(
        [
            float(Decimal(trade["net_pnl_inr"]) / Decimal(trade["equity_before_inr"]))
            for trade in trades
            if Decimal(trade["equity_before_inr"]) > 0
        ],
        dtype=float,
    )
    sharpe = _ratio(returns, downside_only=False)
    sortino = _ratio(returns, downside_only=True)
    peaks = np.maximum.accumulate(np.asarray([float(value) for value in equity_curve], dtype=float))
    drawdowns = np.divide(
        peaks - np.asarray([float(value) for value in equity_curve], dtype=float),
        peaks,
        out=np.zeros_like(peaks),
        where=peaks > 0,
    )
    max_drawdown_pct = float(drawdowns.max() * 100) if len(drawdowns) else 0.0
    trade_count = len(trades)
    edge = (
        "INSUFFICIENT_SAMPLE"
        if trade_count < minimum_sample_size
        else (
            "REJECTED_FEE_DRAG"
            if total_fees >= positive_gross or not pnls or sum(pnls) <= 0 or not profit_factor or profit_factor <= 1
            else "VIABLE_FOR_MORE_TESTING"
        )
    )
    return {
        "starting_equity_inr": str(starting_equity),
        "ending_equity_inr": str(ending_equity),
        "net_pnl_inr": str(ending_equity - starting_equity),
        "net_pnl_pct": float((ending_equity - starting_equity) / starting_equity * 100),
        "trade_count": trade_count,
        "gross_profit_inr": str(positive_gross),
        "total_fees_gst_inr": str(total_fees),
        "fee_gst_drag_pct_of_gross_profit": (
            float(total_fees / positive_gross * 100) if positive_gross > 0 else None
        ),
        "maker_fee_gst_inr": str(
            sum((Decimal(trade["maker_fee_gst_inr"]) for trade in trades), Decimal("0"))
        ),
        "taker_fee_gst_inr": str(
            sum((Decimal(trade["taker_fee_gst_inr"]) for trade in trades), Decimal("0"))
        ),
        "liquidation_count": sum(trade["exit_reason"] == "LIQUIDATION" for trade in trades),
        "liquidation_frequency_pct": (
            sum(trade["exit_reason"] == "LIQUIDATION" for trade in trades) / trade_count * 100
            if trade_count
            else 0.0
        ),
        "risk_of_ruin_50pct_pct": _bootstrap_risk_of_ruin(pnls, starting_equity),
        "sharpe_ratio_trade_level": sharpe,
        "sortino_ratio_trade_level": sortino,
        "max_drawdown_pct": max_drawdown_pct,
        "profit_factor": float(profit_factor) if profit_factor is not None else None,
        "expectancy_inr": float(sum(pnls, Decimal("0")) / trade_count) if trade_count else 0.0,
        "average_hold_seconds": (
            float(np.mean([trade["hold_seconds"] for trade in trades])) if trades else 0.0
        ),
        "average_hold_bars": (
            float(np.mean([trade["hold_bars"] for trade in trades])) if trades else 0.0
        ),
        "sample_size_warning": trade_count < minimum_sample_size,
        "minimum_sample_size": minimum_sample_size,
        "edge_after_costs": edge,
        "fidelity": fidelity,
    }


def _ratio(returns: np.ndarray, *, downside_only: bool) -> float | None:
    if len(returns) < 2:
        return None
    mean = float(returns.mean())
    denominator = (
        float(np.sqrt(np.mean(np.minimum(returns, 0) ** 2)))
        if downside_only
        else float(returns.std(ddof=1))
    )
    if denominator <= 0:
        return None
    return mean / denominator * float(np.sqrt(len(returns)))


def _bootstrap_risk_of_ruin(pnls: list[Decimal], starting_equity: Decimal) -> float | None:
    if len(pnls) < 20:
        return None
    outcomes = np.asarray([float(value) for value in pnls], dtype=float)
    rng = np.random.default_rng(20261227)
    ruined = 0
    trials = 500
    horizon = 100
    ruin_level = float(starting_equity * Decimal("0.50"))
    for _ in range(trials):
        sample = rng.choice(outcomes, size=horizon, replace=True)
        if float(starting_equity) + float(sample.cumsum().min()) <= ruin_level:
            ruined += 1
    return ruined / trials * 100


def _empty_metrics(starting_equity: Decimal, status: str) -> dict[str, Any]:
    return {
        "starting_equity_inr": str(starting_equity),
        "ending_equity_inr": str(starting_equity),
        "net_pnl_inr": "0",
        "net_pnl_pct": 0.0,
        "trade_count": 0,
        "gross_profit_inr": "0",
        "total_fees_gst_inr": "0",
        "fee_gst_drag_pct_of_gross_profit": None,
        "maker_fee_gst_inr": "0",
        "taker_fee_gst_inr": "0",
        "liquidation_count": 0,
        "liquidation_frequency_pct": 0.0,
        "risk_of_ruin_50pct_pct": None,
        "sharpe_ratio_trade_level": None,
        "sortino_ratio_trade_level": None,
        "max_drawdown_pct": 0.0,
        "profit_factor": None,
        "expectancy_inr": 0.0,
        "average_hold_seconds": 0.0,
        "average_hold_bars": 0.0,
        "sample_size_warning": True,
        "minimum_sample_size": 100,
        "edge_after_costs": "UNSUPPORTED_EXCHANGE_LEVERAGE",
        "status": status,
    }
