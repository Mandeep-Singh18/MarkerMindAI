from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.paper.order_models import FillResult, OrderStatus, OrderType
from app.risk.margin_calculator import (
    BPS_DIV,
    ContractSpecDecimal,
    ONE,
    ZERO,
    calculate_fee_with_gst,
    q_dec,
)


def simulate_fill(
    spec: ContractSpecDecimal,
    order_type: OrderType,
    side: str,
    lots_remaining: int,
    limit_price: Decimal | None,
    best_bid: Decimal,
    best_ask: Decimal,
    fx_usd_to_inr: Decimal = Decimal("85"),
    gst_rate: Decimal = Decimal("0.18"),
    fee_includes_gst: bool = False,
    slippage_bps: Decimal = Decimal("2"),
    crossing_buffer_bps: Decimal = Decimal("1"),
    available_depth_lots: int | None = None,
    expires_at_utc: datetime | None = None,
    now_utc: datetime | None = None,
) -> FillResult:
    """Realistic paper fill simulator.

    - MARKET orders fill at best_ask (LONG) / best_bid (SHORT) plus slippage, paying taker fee + 18% GST.
    - LIMIT orders DO NOT fill merely because last price touched the limit price.
      They require the opposite quote to *cross* past the limit price by at least
      `crossing_buffer_bps` (conservative queue clearance), and support partial fills
      when `available_depth_lots < lots_remaining`.
    """
    side_u = side.upper()
    if expires_at_utc is not None and now_utc is not None and now_utc >= expires_at_utc:
        return FillResult(
            status=OrderStatus.EXPIRED,
            lots_filled=0,
            fill_price=None,
            fee_gst_usd=ZERO,
            fee_gst_inr=ZERO,
            slippage_usd=ZERO,
            slippage_inr=ZERO,
            is_maker=True,
            note="Order expired before fill conditions were met.",
        )

    if lots_remaining <= 0 or best_bid <= ZERO or best_ask <= ZERO:
        return FillResult(
            status=OrderStatus.CANCELLED,
            lots_filled=0,
            fill_price=None,
            fee_gst_usd=ZERO,
            fee_gst_inr=ZERO,
            slippage_usd=ZERO,
            slippage_inr=ZERO,
            is_maker=False,
            note="Invalid lots or bid/ask quotes.",
        )

    if order_type == OrderType.MARKET:
        slip_mult = slippage_bps / BPS_DIV
        if side_u == "LONG":
            raw_ref = best_ask
            fill_px = q_dec(best_ask * (ONE + slip_mult), "0.0001")
            slip_usd = q_dec((fill_px - raw_ref) * spec.contract_value * Decimal(str(lots_remaining)), "0.000001")
        else:
            raw_ref = best_bid
            fill_px = q_dec(best_bid * (ONE - slip_mult), "0.0001")
            slip_usd = q_dec((raw_ref - fill_px) * spec.contract_value * Decimal(str(lots_remaining)), "0.000001")

        filled_lots = (
            min(lots_remaining, available_depth_lots)
            if available_depth_lots is not None and available_depth_lots > 0
            else lots_remaining
        )
        notional_usd = fill_px * spec.contract_value * Decimal(str(filled_lots))
        _, _, fee_usd = calculate_fee_with_gst(notional_usd, spec.taker_fee_rate, gst_rate, fee_includes_gst)
        status = OrderStatus.FILLED if filled_lots == lots_remaining else OrderStatus.PARTIALLY_FILLED
        return FillResult(
            status=status,
            lots_filled=filled_lots,
            fill_price=fill_px,
            fee_gst_usd=fee_usd,
            fee_gst_inr=q_dec(fee_usd * fx_usd_to_inr, "0.01"),
            slippage_usd=max(ZERO, slip_usd),
            slippage_inr=q_dec(max(ZERO, slip_usd) * fx_usd_to_inr, "0.01"),
            is_maker=False,
            note=f"Market fill at {fill_px} (taker + {gst_rate * 100:.0f}% GST).",
        )

    # LIMIT order: require explicit quote crossing past limit price by buffer
    if limit_price is None or limit_price <= ZERO:
        return FillResult(
            status=OrderStatus.CANCELLED,
            lots_filled=0,
            fill_price=None,
            fee_gst_usd=ZERO,
            fee_gst_inr=ZERO,
            slippage_usd=ZERO,
            slippage_inr=ZERO,
            is_maker=True,
            note="LIMIT order missing valid limit_price.",
        )

    cross_mult = crossing_buffer_bps / BPS_DIV
    if side_u == "LONG":
        crossed = best_ask <= limit_price * (ONE - cross_mult)
    else:
        crossed = best_bid >= limit_price * (ONE + cross_mult)

    if not crossed:
        return FillResult(
            status=OrderStatus.PENDING,
            lots_filled=0,
            fill_price=None,
            fee_gst_usd=ZERO,
            fee_gst_inr=ZERO,
            slippage_usd=ZERO,
            slippage_inr=ZERO,
            is_maker=True,
            note="Limit price not crossed by sufficient buffer; remaining PENDING (no mere-touch fill).",
        )

    filled_lots = (
        min(lots_remaining, available_depth_lots)
        if available_depth_lots is not None and available_depth_lots > 0
        else lots_remaining
    )
    notional_usd = limit_price * spec.contract_value * Decimal(str(filled_lots))
    _, _, fee_usd = calculate_fee_with_gst(notional_usd, spec.maker_fee_rate, gst_rate, fee_includes_gst)
    status = OrderStatus.FILLED if filled_lots == lots_remaining else OrderStatus.PARTIALLY_FILLED
    return FillResult(
        status=status,
        lots_filled=filled_lots,
        fill_price=q_dec(limit_price, "0.0001"),
        fee_gst_usd=fee_usd,
        fee_gst_inr=q_dec(fee_usd * fx_usd_to_inr, "0.01"),
        slippage_usd=ZERO,
        slippage_inr=ZERO,
        is_maker=True,
        note=f"Limit crossed and filled ({filled_lots}/{lots_remaining} lots, maker + {gst_rate * 100:.0f}% GST).",
    )
