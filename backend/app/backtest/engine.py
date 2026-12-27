from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import pandas as pd

from app.analysis.features import compute_features
from app.analysis.regime import classify_regime_at_row
from app.backtest.metrics import compute_backtest_metrics
from app.risk.margin_calculator import (
    ContractSpecDecimal,
    ZERO,
    calculate_fee_with_gst,
    compute_margin_and_costs,
    estimate_funding_cost_usd,
    q_dec,
)
from app.risk.risk_gate import PortfolioState, RiskGate, RiskPolicy
from app.schemas.market import Timeframe
from app.strategies.base import SignalAction, Strategy, StrategyContext
from app.strategies.router import StrategyRouter


@dataclass
class OpenPosition:
    symbol: str
    side: str
    lots: int
    quantity_asset: Decimal
    entry_price: Decimal
    stop_loss: Decimal
    target_price: Decimal
    liquidation_price: Decimal
    margin_used_inr: Decimal
    entry_fee_gst_inr: Decimal
    entry_slippage_inr: Decimal
    est_risk_loss_inr: Decimal
    entry_bar_index: int
    entry_time_utc: datetime
    funding_paid_inr: Decimal = ZERO
    last_funding_hour_mark: int = 0


def check_intrabar_exit(
    pos: OpenPosition,
    bar_high: Decimal,
    bar_low: Decimal,
) -> tuple[str | None, Decimal | None]:
    """Conservative intrabar OHLC exit ordering:
    1. Liquidation FIRST (worst-case wick: low for LONG, high for SHORT)
    2. Stop-loss SECOND
    3. Take-profit THIRD
    """
    if pos.side == "LONG":
        if bar_low <= pos.liquidation_price:
            return "LIQUIDATION", pos.liquidation_price
        if bar_low <= pos.stop_loss:
            return "STOP_LOSS", pos.stop_loss
        if bar_high >= pos.target_price:
            return "TAKE_PROFIT", pos.target_price
    else:
        if bar_high >= pos.liquidation_price:
            return "LIQUIDATION", pos.liquidation_price
        if bar_high >= pos.stop_loss:
            return "STOP_LOSS", pos.stop_loss
        if bar_low <= pos.target_price:
            return "TAKE_PROFIT", pos.target_price
    return None, None


class BacktestEngine:
    """Event-driven causal historical backtester reusing Phase 5/6/7 modules."""

    def __init__(
        self,
        policy: RiskPolicy | None = None,
        router: StrategyRouter | None = None,
        strategies: list[Strategy] | None = None,
    ) -> None:
        self.policy = policy or RiskPolicy()
        self.risk_gate = RiskGate(self.policy)
        self.router = router or StrategyRouter(strategies=strategies)

    def run(
        self,
        spec: ContractSpecDecimal,
        df: pd.DataFrame,
        timeframe: str,
        leverage: int,
        starting_equity_inr: Decimal = Decimal("9000"),
        sizing_mode: str = "risk_sized",
        fixed_margin_pct: Decimal = Decimal("5.0"),
        funding_rate_per_interval: Decimal = Decimal("0.00005"),
        warmup_bars: int = 60,
        htf_df: pd.DataFrame | None = None,
        htf_name: str | None = None,
        include_trades: bool = False,
        max_holding_bars: int | None = None,
        features_df: pd.DataFrame | None = None,
    ) -> dict[str, Any]:
        tf = Timeframe(timeframe)
        if max_holding_bars is not None and max_holding_bars < 1:
            raise ValueError("max_holding_bars must be positive when provided.")
        bar_hours = Decimal(str(tf.seconds)) / Decimal("3600")
        p = self.policy

        # Never silently clamp unsupported exchange leverage
        if Decimal(str(leverage)) > spec.max_leverage:
            return {
                "record_type": "historical_backtest",
                "symbol": spec.symbol,
                "timeframe": tf.value,
                "leverage": leverage,
                "sizing_mode": sizing_mode,
                "supported_leverage": False,
                "status": "UNSUPPORTED_EXCHANGE_LEVERAGE",
                "message": (
                    f"UNSUPPORTED_EXCHANGE_LEVERAGE: {spec.symbol} max leverage is "
                    f"{spec.max_leverage}x; requested {leverage}x."
                ),
                "rejections_count": 0,
                "rejection_breakdown": {"UNSUPPORTED_EXCHANGE_LEVERAGE": 1},
                "metrics": compute_backtest_metrics(
                    starting_equity_inr, starting_equity_inr, [float(starting_equity_inr)], [], tf.value
                ),
                "trades_sample": [],
            }

        if df.empty or len(df) <= warmup_bars:
            return {
                "record_type": "historical_backtest",
                "symbol": spec.symbol,
                "timeframe": tf.value,
                "leverage": leverage,
                "sizing_mode": sizing_mode,
                "supported_leverage": True,
                "status": "INSUFFICIENT_DATA",
                "message": f"Need > {warmup_bars} bars; got {len(df)}.",
                "rejections_count": 0,
                "rejection_breakdown": {},
                "metrics": compute_backtest_metrics(
                    starting_equity_inr, starting_equity_inr, [float(starting_equity_inr)], [], tf.value
                ),
                "trades_sample": [],
            }

        if features_df is not None and len(features_df) != len(df):
            raise ValueError("features_df must have the same number of rows as df.")
        feat_df = features_df.copy() if features_df is not None else compute_features(df)
        htf_feat_df = compute_features(htf_df) if htf_df is not None and not htf_df.empty else None

        equity = starting_equity_inr
        daily_pnl = ZERO
        current_day = None
        consecutive_losses = 0
        open_pos: OpenPosition | None = None
        equity_curve: list[float] = [float(equity)]
        trades: list[dict[str, Any]] = []
        rejection_counts: dict[str, int] = {}
        total_rejections = 0

        for idx in range(warmup_bars, len(feat_df)):
            row = feat_df.iloc[idx]
            ts_utc = row["timestamp_utc"].to_pydatetime().astimezone(timezone.utc)
            bar_day = ts_utc.date()
            if current_day != bar_day:
                current_day = bar_day
                daily_pnl = ZERO

            bar_high = Decimal(str(row["high"]))
            bar_low = Decimal(str(row["low"]))
            bar_close = Decimal(str(row["close"]))

            # 1. Manage open position (funding + conservative intrabar exit)
            if open_pos is not None:
                held_hours = Decimal(str(idx - open_pos.entry_bar_index)) * bar_hours
                interval_count = int(held_hours // Decimal(str(spec.funding_interval_hours)))
                if interval_count > open_pos.last_funding_hour_mark:
                    new_intervals = interval_count - open_pos.last_funding_hour_mark
                    notional_usd = open_pos.quantity_asset * bar_close
                    f_usd = estimate_funding_cost_usd(
                        notional_usd=notional_usd,
                        funding_rate_per_interval=funding_rate_per_interval,
                        holding_hours=Decimal(str(new_intervals * spec.funding_interval_hours)),
                        interval_hours=spec.funding_interval_hours,
                        side=open_pos.side,
                    )
                    open_pos.funding_paid_inr += f_usd * p.usd_to_inr
                    open_pos.last_funding_hour_mark = interval_count

                exit_reason, exit_px = check_intrabar_exit(open_pos, bar_high, bar_low)
                if (
                    exit_reason is None
                    and max_holding_bars is not None
                    and idx - open_pos.entry_bar_index >= max_holding_bars
                ):
                    exit_reason, exit_px = "TIMEOUT", bar_close
                if exit_reason is not None and exit_px is not None:
                    eq_before = equity
                    if open_pos.side == "LONG":
                        gross_pnl_usd = (exit_px - open_pos.entry_price) * open_pos.quantity_asset
                    else:
                        gross_pnl_usd = (open_pos.entry_price - exit_px) * open_pos.quantity_asset
                    gross_pnl_inr = gross_pnl_usd * p.usd_to_inr

                    exit_notional_usd = exit_px * open_pos.quantity_asset
                    fee_rate = spec.taker_fee_rate
                    _, _, exit_fee_usd = calculate_fee_with_gst(
                        exit_notional_usd, fee_rate, p.gst_rate, p.fee_includes_gst
                    )
                    exit_fee_inr = exit_fee_usd * p.usd_to_inr
                    # Forced liquidation penalty: extra taker+GST penalty, loss capped at isolated margin
                    total_fees_inr = open_pos.entry_fee_gst_inr + exit_fee_inr
                    exit_slip_inr = open_pos.entry_slippage_inr  # symmetric conservative round-trip
                    net_pnl_inr = gross_pnl_inr - total_fees_inr - open_pos.funding_paid_inr - exit_slip_inr
                    if exit_reason == "LIQUIDATION":
                        liq_penalty = exit_fee_inr
                        net_pnl_inr = max(-open_pos.margin_used_inr, net_pnl_inr - liq_penalty)

                    equity = max(ZERO, equity + net_pnl_inr)
                    daily_pnl += net_pnl_inr
                    if net_pnl_inr < ZERO:
                        consecutive_losses += 1
                    else:
                        consecutive_losses = 0

                    r_mult = (
                        float(net_pnl_inr / open_pos.est_risk_loss_inr)
                        if open_pos.est_risk_loss_inr > ZERO
                        else 0.0
                    )
                    trades.append(
                        {
                            "symbol": open_pos.symbol,
                            "side": open_pos.side,
                            "lots": open_pos.lots,
                            "leverage": leverage,
                            "entry_time_utc": open_pos.entry_time_utc.isoformat(),
                            "exit_time_utc": ts_utc.isoformat(),
                            "entry_price": str(q_dec(open_pos.entry_price, "0.0001")),
                            "exit_price": str(q_dec(exit_px, "0.0001")),
                            "exit_reason": exit_reason,
                            "gross_pnl_inr": str(q_dec(gross_pnl_inr, "0.01")),
                            "fees_gst_inr": str(q_dec(total_fees_inr, "0.01")),
                            "funding_inr": str(q_dec(open_pos.funding_paid_inr, "0.01")),
                            "slippage_inr": str(q_dec(exit_slip_inr, "0.01")),
                            "net_pnl_inr": str(q_dec(net_pnl_inr, "0.01")),
                            "r_multiple": round(r_mult, 3),
                            "return_on_equity": float(net_pnl_inr / eq_before) if eq_before > ZERO else 0.0,
                        }
                    )
                    open_pos = None

            # 2. If flat and equity > 0, evaluate causal slice <= idx
            if open_pos is None and equity > ZERO:
                sub_df = feat_df.iloc[: idx + 1]
                reg = classify_regime_at_row(sub_df.iloc[-1], bar_count=len(sub_df))

                htf_regime = None
                htf_ema = None
                if htf_feat_df is not None:
                    # Strictly causal HTF alignment: only HTF bars <= current ts_utc
                    htf_sub = htf_feat_df[htf_feat_df["timestamp_utc"] <= ts_utc]
                    if not htf_sub.empty:
                        hr = classify_regime_at_row(htf_sub.iloc[-1], bar_count=len(htf_sub))
                        htf_regime = hr["regime"]
                        htf_ema = hr["ema_alignment"]

                ctx = StrategyContext(
                    symbol=spec.symbol,
                    timeframe=tf.value,
                    higher_timeframe=htf_name,
                    features_df=sub_df,
                    regime=reg["regime"],
                    regime_confidence=reg["confidence"],
                    htf_regime=htf_regime,
                    htf_ema_alignment=htf_ema,
                )
                sig = self.router.route(ctx)
                if sig.action in (SignalAction.LONG, SignalAction.SHORT) and sig.entry_price and sig.stop_loss:
                    state = PortfolioState(
                        equity_inr=equity,
                        available_margin_inr=equity,
                        daily_realized_pnl_inr=daily_pnl,
                        open_risk_inr=ZERO,
                        open_positions_by_symbol={},
                        consecutive_losses=consecutive_losses,
                        gross_exposure_inr=ZERO,
                    )
                    decision = self.risk_gate.evaluate(
                        spec=spec,
                        state=state,
                        side=sig.action.value,
                        entry_price=sig.entry_price,
                        stop_loss=sig.stop_loss,
                        target_price=sig.targets[0] if sig.targets else None,
                        leverage=leverage,
                        sizing_mode=sizing_mode,
                        fixed_margin_pct=fixed_margin_pct,
                        funding_rate_per_interval=funding_rate_per_interval,
                    )
                    if decision.approved and decision.lots >= spec.min_lots and decision.liquidation_price is not None:
                        bd = compute_margin_and_costs(
                            spec=spec,
                            side=sig.action.value,
                            entry_price=sig.entry_price,
                            lots=decision.lots,
                            leverage=leverage,
                            fx_usd_to_inr=p.usd_to_inr,
                            gst_rate=p.gst_rate,
                            fee_includes_gst=p.fee_includes_gst,
                            slippage_bps=p.slippage_bps,
                            funding_rate_per_interval=funding_rate_per_interval,
                        )
                        target_px = sig.targets[0] if sig.targets else (
                            sig.entry_price + abs(sig.entry_price - sig.stop_loss) * Decimal("2")
                            if sig.action == SignalAction.LONG
                            else sig.entry_price - abs(sig.entry_price - sig.stop_loss) * Decimal("2")
                        )
                        open_pos = OpenPosition(
                            symbol=spec.symbol,
                            side=sig.action.value,
                            lots=decision.lots,
                            quantity_asset=bd.quantity_asset,
                            entry_price=sig.entry_price,
                            stop_loss=sig.stop_loss,
                            target_price=target_px,
                            liquidation_price=bd.liquidation_price,
                            margin_used_inr=bd.initial_margin_inr,
                            entry_fee_gst_inr=bd.entry_fee_gst_usd * p.usd_to_inr,
                            entry_slippage_inr=bd.est_slippage_inr,
                            est_risk_loss_inr=decision.est_risk_loss_inr,
                            entry_bar_index=idx,
                            entry_time_utc=ts_utc,
                        )
                    else:
                        total_rejections += 1
                        for r in decision.rejection_reasons:
                            code = r.split(":", 1)[0]
                            rejection_counts[code] = rejection_counts.get(code, 0) + 1

            equity_curve.append(float(equity))

        metrics = compute_backtest_metrics(
            starting_equity_inr=starting_equity_inr,
            ending_equity_inr=equity,
            equity_curve=equity_curve,
            trades=trades,
            timeframe=tf.value,
        )
        result = {
            "record_type": "historical_backtest",
            "symbol": spec.symbol,
            "timeframe": tf.value,
            "leverage": leverage,
            "sizing_mode": sizing_mode,
            "supported_leverage": True,
            "status": "COMPLETED",
            "bars_evaluated": len(feat_df) - warmup_bars,
            "rejections_count": total_rejections,
            "rejection_breakdown": rejection_counts,
            "metrics": metrics,
            "trades_sample": trades[-10:],
        }
        if include_trades:
            result["trades"] = trades
        return result
