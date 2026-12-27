from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.risk.margin_calculator import (
    ContractSpecDecimal,
    HUNDRED,
    ZERO,
    compute_lots_for_fixed_margin,
    compute_lots_for_risk_budget,
    compute_margin_and_costs,
    q_dec,
)

SUPPORTED_LEVERAGE_SCENARIOS: tuple[int, ...] = (25, 50, 75, 100, 125, 150, 175, 200)


@dataclass
class PortfolioState:
    equity_inr: Decimal
    available_margin_inr: Decimal
    daily_realized_pnl_inr: Decimal = ZERO
    open_risk_inr: Decimal = ZERO
    open_positions_by_symbol: dict[str, int] = field(default_factory=dict)
    consecutive_losses: int = 0
    gross_exposure_inr: Decimal = ZERO


@dataclass(frozen=True)
class RiskPolicy:
    risk_per_trade_pct: Decimal = Decimal("0.25")
    max_combined_open_risk_pct: Decimal = Decimal("0.50")
    max_daily_loss_pct: Decimal = Decimal("1.00")
    max_concurrent_positions: int = 2
    max_positions_per_instrument: int = 1
    max_gross_exposure_multiple: Decimal = Decimal("1.0")
    consecutive_loss_pause_count: int = 3
    min_reward_risk_ratio: Decimal = Decimal("1.5")
    liquidation_safety_buffer_pct: Decimal = Decimal("0.10")
    usd_to_inr: Decimal = Decimal("85")
    gst_rate: Decimal = Decimal("0.18")
    fee_includes_gst: bool = False
    slippage_bps: Decimal = Decimal("2")


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    symbol: str
    side: str
    leverage: int
    sizing_mode: str
    lots: int
    entry_price: Decimal
    stop_loss: Decimal
    notional_usd: Decimal
    notional_inr: Decimal
    margin_used_inr: Decimal
    available_margin_after_inr: Decimal
    stop_loss_distance_pct: Decimal
    liquidation_price: Decimal | None
    liquidation_distance_pct: Decimal | None
    est_fees_gst_inr: Decimal
    est_funding_inr: Decimal
    est_slippage_inr: Decimal
    est_risk_loss_inr: Decimal
    rejection_reasons: list[str]
    decided_at_utc: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "symbol": self.symbol,
            "side": self.side,
            "leverage": self.leverage,
            "sizing_mode": self.sizing_mode,
            "lots": self.lots,
            "entry_price": str(self.entry_price),
            "stop_loss": str(self.stop_loss),
            "notional_usd": str(self.notional_usd),
            "notional_inr": str(self.notional_inr),
            "margin_used_inr": str(self.margin_used_inr),
            "available_margin_after_inr": str(self.available_margin_after_inr),
            "stop_loss_distance_pct": str(self.stop_loss_distance_pct),
            "liquidation_price": str(self.liquidation_price) if self.liquidation_price is not None else None,
            "liquidation_distance_pct": (
                str(self.liquidation_distance_pct) if self.liquidation_distance_pct is not None else None
            ),
            "est_fees_gst_inr": str(self.est_fees_gst_inr),
            "est_funding_inr": str(self.est_funding_inr),
            "est_slippage_inr": str(self.est_slippage_inr),
            "est_risk_loss_inr": str(self.est_risk_loss_inr),
            "rejection_reasons": self.rejection_reasons,
            "decided_at_utc": self.decided_at_utc.isoformat(),
        }


class RiskGate:
    """Independent Risk Management Gate.

    Strictly separate from strategies/ML. Defaults to REJECT on any error,
    stale feed, unsupported leverage, or rule breach.
    """

    def __init__(self, policy: RiskPolicy | None = None) -> None:
        self.policy = policy or RiskPolicy()

    def evaluate(
        self,
        spec: ContractSpecDecimal,
        state: PortfolioState,
        side: str,
        entry_price: Decimal,
        stop_loss: Decimal,
        target_price: Decimal | None,
        leverage: int,
        sizing_mode: str = "risk_sized",
        fixed_margin_pct: Decimal = Decimal("5.0"),
        funding_rate_per_interval: Decimal = Decimal("0.00005"),
        expected_holding_hours: Decimal = Decimal("8"),
        feed_stale: bool = False,
        enforce_gross_exposure_cap: bool = True,
    ) -> RiskDecision:
        now = datetime.now(timezone.utc)
        reasons: list[str] = []
        p = self.policy

        side_u = side.upper()
        if side_u not in ("LONG", "SHORT"):
            reasons.append(f"INVALID_SIDE: '{side}'")
        if entry_price <= ZERO or stop_loss <= ZERO:
            reasons.append("INVALID_PRICE: entry and stop_loss must be positive.")
        if side_u == "LONG" and stop_loss >= entry_price:
            reasons.append("INVALID_STOP: LONG stop_loss must be below entry.")
        if side_u == "SHORT" and stop_loss <= entry_price:
            reasons.append("INVALID_STOP: SHORT stop_loss must be above entry.")
        if feed_stale:
            reasons.append("STALE_FEED: Trading halted because market data is stale.")
        if state.equity_inr <= ZERO:
            reasons.append("ZERO_EQUITY: Account equity is non-positive.")

        # Leverage scenario validation (NEVER silently clamp!)
        if Decimal(str(leverage)) > spec.max_leverage:
            reasons.append(
                f"UNSUPPORTED_EXCHANGE_LEVERAGE: {spec.symbol} allows max {spec.max_leverage}x, requested {leverage}x."
            )

        # Portfolio-level limits
        if state.consecutive_losses >= p.consecutive_loss_pause_count:
            reasons.append(
                f"CONSECUTIVE_LOSS_PAUSE: {state.consecutive_losses} consecutive losses "
                f"(>= {p.consecutive_loss_pause_count})."
            )

        max_daily_loss_inr = state.equity_inr * (p.max_daily_loss_pct / HUNDRED)
        if state.daily_realized_pnl_inr <= -max_daily_loss_inr:
            reasons.append(
                f"DAILY_LOSS_LIMIT: realized P&L {q_dec(state.daily_realized_pnl_inr, '0.01')} INR "
                f"breached -{q_dec(max_daily_loss_inr, '0.01')} INR ({p.max_daily_loss_pct}%)."
            )

        total_open_pos = sum(state.open_positions_by_symbol.values())
        if total_open_pos >= p.max_concurrent_positions:
            reasons.append(
                f"MAX_CONCURRENT_POSITIONS: {total_open_pos} open (>= {p.max_concurrent_positions})."
            )
        sym_open = state.open_positions_by_symbol.get(spec.symbol.upper(), 0)
        if sym_open >= p.max_positions_per_instrument:
            reasons.append(
                f"MAX_POSITIONS_PER_INSTRUMENT: {sym_open} already open on {spec.symbol}."
            )

        stop_dist_pct = (
            q_dec((abs(entry_price - stop_loss) / entry_price) * HUNDRED, "0.0001")
            if entry_price > ZERO
            else ZERO
        )

        # Reward/risk ratio check when target provided
        if target_price is not None and entry_price > ZERO and abs(entry_price - stop_loss) > ZERO:
            rr = abs(target_price - entry_price) / abs(entry_price - stop_loss)
            if rr < p.min_reward_risk_ratio:
                reasons.append(
                    f"MIN_RR_NOT_MET: R:R {q_dec(rr, '0.01')} < {p.min_reward_risk_ratio}."
                )

        # Short-circuit if basic/exchange checks already failed
        if reasons:
            return RiskDecision(
                approved=False,
                symbol=spec.symbol,
                side=side_u,
                leverage=leverage,
                sizing_mode=sizing_mode,
                lots=0,
                entry_price=q_dec(entry_price, "0.0001"),
                stop_loss=q_dec(stop_loss, "0.0001"),
                notional_usd=ZERO,
                notional_inr=ZERO,
                margin_used_inr=ZERO,
                available_margin_after_inr=q_dec(state.available_margin_inr, "0.01"),
                stop_loss_distance_pct=stop_dist_pct,
                liquidation_price=None,
                liquidation_distance_pct=None,
                est_fees_gst_inr=ZERO,
                est_funding_inr=ZERO,
                est_slippage_inr=ZERO,
                est_risk_loss_inr=ZERO,
                rejection_reasons=reasons,
                decided_at_utc=now,
            )

        # Position sizing
        risk_budget_inr = state.equity_inr * (p.risk_per_trade_pct / HUNDRED)
        max_open_risk_inr = state.equity_inr * (p.max_combined_open_risk_pct / HUNDRED)

        if sizing_mode == "risk_sized":
            lots = compute_lots_for_risk_budget(
                spec=spec,
                entry_price=entry_price,
                stop_loss=stop_loss,
                risk_budget_inr=risk_budget_inr,
                fx_usd_to_inr=p.usd_to_inr,
            )
            if lots < spec.min_lots:
                min_loss_inr = abs(entry_price - stop_loss) * spec.contract_value * p.usd_to_inr
                reasons.append(
                    f"MIN_LOT_EXCEEDS_RISK_BUDGET: 1 lot ({spec.contract_value}) stop loss "
                    f"costs ₹{q_dec(min_loss_inr, '0.01')} > budget ₹{q_dec(risk_budget_inr, '0.01')} "
                    f"({p.risk_per_trade_pct}% of ₹{q_dec(state.equity_inr, '0.01')})."
                )
        elif sizing_mode == "fixed_margin_test":
            margin_alloc_inr = state.equity_inr * (fixed_margin_pct / HUNDRED)
            lots = compute_lots_for_fixed_margin(
                spec=spec,
                entry_price=entry_price,
                margin_budget_inr=margin_alloc_inr,
                leverage=leverage,
                fx_usd_to_inr=p.usd_to_inr,
            )
            if lots < spec.min_lots:
                reasons.append(
                    f"INSUFFICIENT_MARGIN_FOR_MIN_LOT: margin ₹{q_dec(margin_alloc_inr, '0.01')} at {leverage}x "
                    f"cannot open 1 lot of {spec.symbol}."
                )
        else:
            lots = 0
            reasons.append(f"INVALID_SIZING_MODE: '{sizing_mode}'")

        if lots < spec.min_lots or reasons:
            return RiskDecision(
                approved=False,
                symbol=spec.symbol,
                side=side_u,
                leverage=leverage,
                sizing_mode=sizing_mode,
                lots=0,
                entry_price=q_dec(entry_price, "0.0001"),
                stop_loss=q_dec(stop_loss, "0.0001"),
                notional_usd=ZERO,
                notional_inr=ZERO,
                margin_used_inr=ZERO,
                available_margin_after_inr=q_dec(state.available_margin_inr, "0.01"),
                stop_loss_distance_pct=stop_dist_pct,
                liquidation_price=None,
                liquidation_distance_pct=None,
                est_fees_gst_inr=ZERO,
                est_funding_inr=ZERO,
                est_slippage_inr=ZERO,
                est_risk_loss_inr=ZERO,
                rejection_reasons=reasons,
                decided_at_utc=now,
            )

        # Compute full margin, liquidation, fees+GST, funding, slippage
        breakdown = compute_margin_and_costs(
            spec=spec,
            side=side_u,
            entry_price=entry_price,
            lots=lots,
            leverage=leverage,
            fx_usd_to_inr=p.usd_to_inr,
            gst_rate=p.gst_rate,
            fee_includes_gst=p.fee_includes_gst,
            slippage_bps=p.slippage_bps,
            funding_rate_per_interval=funding_rate_per_interval,
            expected_holding_hours=expected_holding_hours,
        )

        # Pre-Liquidation Stop Gate
        if stop_dist_pct + p.liquidation_safety_buffer_pct >= breakdown.liquidation_distance_pct:
            reasons.append(
                f"PRE_LIQUIDATION_STOP_GATE: stop_dist ({stop_dist_pct}%) + buffer "
                f"({p.liquidation_safety_buffer_pct}%) >= liquidation_dist ({breakdown.liquidation_distance_pct}%) "
                f"at {leverage}x isolated."
            )

        # Margin availability
        required_cash = breakdown.initial_margin_inr + breakdown.total_fees_gst_inr
        avail_after = state.available_margin_inr - required_cash
        if avail_after < ZERO:
            reasons.append(
                f"INSUFFICIENT_MARGIN: required ₹{q_dec(required_cash, '0.01')} > "
                f"available ₹{q_dec(state.available_margin_inr, '0.01')}."
            )

        # Estimated trade risk (stop loss + estimated costs)
        est_sl_loss_inr = q_dec(
            abs(entry_price - stop_loss) * breakdown.quantity_asset * p.usd_to_inr, "0.01"
        )
        est_total_risk_inr = est_sl_loss_inr + breakdown.total_est_cost_inr

        if sizing_mode == "risk_sized":
            if state.open_risk_inr + est_sl_loss_inr > max_open_risk_inr:
                reasons.append(
                    f"COMBINED_OPEN_RISK_LIMIT: open ₹{q_dec(state.open_risk_inr, '0.01')} + "
                    f"new ₹{est_sl_loss_inr} > max ₹{q_dec(max_open_risk_inr, '0.01')} "
                    f"({p.max_combined_open_risk_pct}%)."
                )
            if enforce_gross_exposure_cap:
                max_gross = state.equity_inr * p.max_gross_exposure_multiple
                if state.gross_exposure_inr + breakdown.notional_inr > max_gross:
                    reasons.append(
                        f"GROSS_EXPOSURE_LIMIT: projected ₹{q_dec(state.gross_exposure_inr + breakdown.notional_inr, '0.01')} "
                        f"> max ₹{q_dec(max_gross, '0.01')} ({p.max_gross_exposure_multiple}x equity)."
                    )

        return RiskDecision(
            approved=len(reasons) == 0,
            symbol=spec.symbol,
            side=side_u,
            leverage=leverage,
            sizing_mode=sizing_mode,
            lots=lots if len(reasons) == 0 else lots,
            entry_price=q_dec(entry_price, "0.0001"),
            stop_loss=q_dec(stop_loss, "0.0001"),
            notional_usd=breakdown.notional_usd,
            notional_inr=breakdown.notional_inr,
            margin_used_inr=breakdown.initial_margin_inr,
            available_margin_after_inr=q_dec(avail_after, "0.01"),
            stop_loss_distance_pct=stop_dist_pct,
            liquidation_price=breakdown.liquidation_price,
            liquidation_distance_pct=breakdown.liquidation_distance_pct,
            est_fees_gst_inr=breakdown.total_fees_gst_inr,
            est_funding_inr=breakdown.est_funding_inr,
            est_slippage_inr=breakdown.est_slippage_inr,
            est_risk_loss_inr=q_dec(est_total_risk_inr, "0.01"),
            rejection_reasons=reasons,
            decided_at_utc=now,
        )
