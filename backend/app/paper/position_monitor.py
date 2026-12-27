from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.risk.margin_calculator import (
    ContractSpecDecimal,
    HUNDRED,
    ZERO,
    calculate_fee_with_gst,
    estimate_funding_cost_usd,
    maintenance_margin_rate_for_notional,
    q_dec,
)


@dataclass(frozen=True)
class PositionCheckResult:
    unrealized_pnl_inr: Decimal
    stop_loss_distance_pct: Decimal
    liquidation_distance_pct: Decimal
    should_close: bool
    exit_reason: str | None
    exit_price: Decimal | None
    liquidation_penalty_inr: Decimal
    exit_fee_gst_inr: Decimal


def compute_funding_delta_inr(
    spec: ContractSpecDecimal,
    side: str,
    quantity_asset: Decimal,
    mark_price: Decimal,
    funding_rate_per_interval: Decimal,
    last_funding_at_utc: datetime,
    now_utc: datetime,
    fx_usd_to_inr: Decimal = Decimal("85"),
) -> tuple[Decimal, int]:
    """Return (funding_inr_accrued, intervals_settled) strictly on contract schedule (8h/4h)."""
    elapsed_hours = max(0.0, (now_utc - last_funding_at_utc).total_seconds() / 3600.0)
    intervals = int(elapsed_hours // spec.funding_interval_hours)
    if intervals <= 0:
        return ZERO, 0
    notional_usd = quantity_asset * mark_price
    f_usd = estimate_funding_cost_usd(
        notional_usd=notional_usd,
        funding_rate_per_interval=funding_rate_per_interval,
        holding_hours=Decimal(str(intervals * spec.funding_interval_hours)),
        interval_hours=spec.funding_interval_hours,
        side=side,
    )
    return q_dec(f_usd * fx_usd_to_inr, "0.01"), intervals


def evaluate_open_position_on_mark(
    spec: ContractSpecDecimal,
    side: str,
    quantity_asset: Decimal,
    entry_price: Decimal,
    stop_loss: Decimal,
    take_profit: Decimal,
    liquidation_price: Decimal,
    mark_price: Decimal,
    fx_usd_to_inr: Decimal = Decimal("85"),
    gst_rate: Decimal = Decimal("0.18"),
    fee_includes_gst: bool = False,
    liquidation_penalty_factor: Decimal = Decimal("0.50"),
) -> PositionCheckResult:
    """Monitor open position strictly against MARK price (never last price)."""
    side_u = side.upper()
    if side_u == "LONG":
        upnl_usd = (mark_price - entry_price) * quantity_asset
        sl_dist = ((mark_price - stop_loss) / mark_price) * HUNDRED if mark_price > ZERO else ZERO
        liq_dist = ((mark_price - liquidation_price) / mark_price) * HUNDRED if mark_price > ZERO else ZERO
        hit_liq = mark_price <= liquidation_price
        hit_sl = mark_price <= stop_loss
        hit_tp = mark_price >= take_profit
    else:
        upnl_usd = (entry_price - mark_price) * quantity_asset
        sl_dist = ((stop_loss - mark_price) / mark_price) * HUNDRED if mark_price > ZERO else ZERO
        liq_dist = ((liquidation_price - mark_price) / mark_price) * HUNDRED if mark_price > ZERO else ZERO
        hit_liq = mark_price >= liquidation_price
        hit_sl = mark_price >= stop_loss
        hit_tp = mark_price <= take_profit

    upnl_inr = q_dec(upnl_usd * fx_usd_to_inr, "0.01")
    notional_usd = mark_price * quantity_asset
    _, _, exit_fee_usd = calculate_fee_with_gst(notional_usd, spec.taker_fee_rate, gst_rate, fee_includes_gst)
    exit_fee_inr = q_dec(exit_fee_usd * fx_usd_to_inr, "0.01")

    if hit_liq:
        mm_rate = maintenance_margin_rate_for_notional(spec, notional_usd)
        mm_usd = notional_usd * mm_rate
        penalty_base = mm_usd * liquidation_penalty_factor
        penalty_total_usd = penalty_base if fee_includes_gst else penalty_base * (Decimal("1") + gst_rate)
        return PositionCheckResult(
            unrealized_pnl_inr=upnl_inr,
            stop_loss_distance_pct=q_dec(sl_dist, "0.01"),
            liquidation_distance_pct=q_dec(liq_dist, "0.01"),
            should_close=True,
            exit_reason="LIQUIDATION",
            exit_price=q_dec(mark_price, "0.0001"),
            liquidation_penalty_inr=q_dec(penalty_total_usd * fx_usd_to_inr, "0.01"),
            exit_fee_gst_inr=exit_fee_inr,
        )
    if hit_sl:
        return PositionCheckResult(
            unrealized_pnl_inr=upnl_inr,
            stop_loss_distance_pct=q_dec(sl_dist, "0.01"),
            liquidation_distance_pct=q_dec(liq_dist, "0.01"),
            should_close=True,
            exit_reason="STOP_LOSS",
            exit_price=q_dec(mark_price, "0.0001"),
            liquidation_penalty_inr=ZERO,
            exit_fee_gst_inr=exit_fee_inr,
        )
    if hit_tp:
        return PositionCheckResult(
            unrealized_pnl_inr=upnl_inr,
            stop_loss_distance_pct=q_dec(sl_dist, "0.01"),
            liquidation_distance_pct=q_dec(liq_dist, "0.01"),
            should_close=True,
            exit_reason="TAKE_PROFIT",
            exit_price=q_dec(mark_price, "0.0001"),
            liquidation_penalty_inr=ZERO,
            exit_fee_gst_inr=exit_fee_inr,
        )

    return PositionCheckResult(
        unrealized_pnl_inr=upnl_inr,
        stop_loss_distance_pct=q_dec(sl_dist, "0.01"),
        liquidation_distance_pct=q_dec(liq_dist, "0.01"),
        should_close=False,
        exit_reason=None,
        exit_price=None,
        liquidation_penalty_inr=ZERO,
        exit_fee_gst_inr=ZERO,
    )
