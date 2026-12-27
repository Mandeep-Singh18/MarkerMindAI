from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
BPS_DIV = Decimal("10000")

# Verified per-contract funding intervals on Delta Exchange India
CONTRACT_FUNDING_INTERVAL_HOURS: dict[str, int] = {
    "BTCUSD": 8,
    "XAUTUSD": 4,
}


def q_dec(val: Decimal, places: str = "0.0001") -> Decimal:
    return val.quantize(Decimal(places), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ContractSpecDecimal:
    """Exact Decimal contract specification loaded dynamically from DB/API."""

    symbol: str
    exchange_product_id: int
    contract_value: Decimal  # e.g., 0.001 BTC or 0.001 XAUT per lot
    tick_size: Decimal
    max_leverage: Decimal
    base_maintenance_margin_pct: Decimal  # e.g., 0.25 for BTCUSD, 0.50 for XAUTUSD
    max_leverage_notional_usd: Decimal | None  # e.g., 100000 for BTCUSD
    taker_fee_rate: Decimal  # e.g., 0.0005
    maker_fee_rate: Decimal  # e.g., 0.0002
    funding_interval_hours: int
    min_lots: int = 1


def maintenance_margin_rate_for_notional(
    spec: ContractSpecDecimal,
    notional_usd: Decimal,
) -> Decimal:
    """Return maintenance margin fraction (e.g., 0.0025 for 0.25%).

    Scales linearly above `max_leverage_notional_usd` to reflect Delta's tiered MM.
    """
    base_rate = spec.base_maintenance_margin_pct / HUNDRED
    if spec.max_leverage_notional_usd is None or spec.max_leverage_notional_usd <= ZERO:
        return base_rate
    if notional_usd <= spec.max_leverage_notional_usd:
        return base_rate
    excess_ratio = (notional_usd - spec.max_leverage_notional_usd) / spec.max_leverage_notional_usd
    scaled = base_rate * (ONE + excess_ratio)
    return min(scaled, Decimal("0.50"))


def calculate_fee_with_gst(
    notional_usd: Decimal,
    fee_rate: Decimal,
    gst_rate: Decimal = Decimal("0.18"),
    fee_includes_gst: bool = False,
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (base_fee_usd, gst_usd, total_fee_usd) using exact Decimal math."""
    raw_fee = notional_usd * fee_rate
    if fee_includes_gst:
        base_fee = raw_fee / (ONE + gst_rate)
        gst = raw_fee - base_fee
        return q_dec(base_fee, "0.000001"), q_dec(gst, "0.000001"), q_dec(raw_fee, "0.000001")
    gst = raw_fee * gst_rate
    return q_dec(raw_fee, "0.000001"), q_dec(gst, "0.000001"), q_dec(raw_fee + gst, "0.000001")


def calculate_liquidation_prices(
    side: str,
    entry_price: Decimal,
    leverage: Decimal,
    mm_rate: Decimal,
    exit_fee_rate: Decimal,
    gst_rate: Decimal = Decimal("0.18"),
    fee_includes_gst: bool = False,
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (bankruptcy_price, liquidation_price, liquidation_distance_pct) for isolated margin.

    LONG:
      bankruptcy = entry * (1 - 1/L)
      liq        = entry * (1 - 1/L + mm_rate) / (1 - eff_exit_fee)
    SHORT:
      bankruptcy = entry * (1 + 1/L)
      liq        = entry * (1 + 1/L - mm_rate) / (1 + eff_exit_fee)
    """
    if entry_price <= ZERO or leverage <= ZERO:
        raise ValueError("entry_price and leverage must be positive.")

    inv_lev = ONE / leverage
    eff_exit_fee = exit_fee_rate if fee_includes_gst else exit_fee_rate * (ONE + gst_rate)

    side_u = side.upper()
    if side_u == "LONG":
        bankruptcy = entry_price * (ONE - inv_lev)
        denom = ONE - eff_exit_fee
        if denom <= ZERO:
            denom = Decimal("0.0001")
        liq = (entry_price * (ONE - inv_lev + mm_rate)) / denom
        liq = max(ZERO, liq)
        dist_pct = ((entry_price - liq) / entry_price) * HUNDRED
    elif side_u == "SHORT":
        bankruptcy = entry_price * (ONE + inv_lev)
        liq = (entry_price * (ONE + inv_lev - mm_rate)) / (ONE + eff_exit_fee)
        dist_pct = ((liq - entry_price) / entry_price) * HUNDRED
    else:
        raise ValueError(f"Unsupported side '{side}'. Use LONG or SHORT.")

    return q_dec(bankruptcy, "0.0001"), q_dec(liq, "0.0001"), q_dec(dist_pct, "0.0001")


def estimate_funding_cost_usd(
    notional_usd: Decimal,
    funding_rate_per_interval: Decimal,
    holding_hours: Decimal,
    interval_hours: int,
    side: str,
) -> Decimal:
    """Estimate funding cost in USD (positive = cost paid, negative = credit received).

    LONG pays positive funding; SHORT pays negative funding.
    Uses actual per-contract interval (8h BTCUSD, 4h XAUTUSD).
    """
    if interval_hours <= 0 or holding_hours <= ZERO or notional_usd <= ZERO:
        return ZERO
    intervals = holding_hours / Decimal(str(interval_hours))
    raw = notional_usd * funding_rate_per_interval * intervals
    cost = raw if side.upper() == "LONG" else -raw
    return q_dec(cost, "0.000001")


def estimate_slippage_usd(notional_usd: Decimal, slippage_bps: Decimal) -> Decimal:
    if notional_usd <= ZERO or slippage_bps <= ZERO:
        return ZERO
    # Round-trip (entry + exit) conservative slippage estimate
    return q_dec(notional_usd * (slippage_bps / BPS_DIV) * Decimal("2"), "0.000001")


@dataclass(frozen=True)
class MarginCostBreakdown:
    lots: int
    quantity_asset: Decimal
    notional_usd: Decimal
    notional_inr: Decimal
    initial_margin_usd: Decimal
    initial_margin_inr: Decimal
    maintenance_margin_usd: Decimal
    maintenance_margin_inr: Decimal
    mm_rate: Decimal
    bankruptcy_price: Decimal
    liquidation_price: Decimal
    liquidation_distance_pct: Decimal
    entry_fee_gst_usd: Decimal
    exit_fee_gst_usd: Decimal
    total_fees_gst_inr: Decimal
    est_funding_inr: Decimal
    est_slippage_inr: Decimal
    total_est_cost_inr: Decimal


def compute_margin_and_costs(
    spec: ContractSpecDecimal,
    side: str,
    entry_price: Decimal,
    lots: int,
    leverage: int,
    fx_usd_to_inr: Decimal = Decimal("85"),
    gst_rate: Decimal = Decimal("0.18"),
    fee_includes_gst: bool = False,
    slippage_bps: Decimal = Decimal("2"),
    funding_rate_per_interval: Decimal = Decimal("0.00005"),
    expected_holding_hours: Decimal = Decimal("8"),
    use_taker: bool = True,
) -> MarginCostBreakdown:
    """Compute complete Decimal margin, liquidation, fees+GST, funding, and slippage breakdown."""
    if lots <= 0:
        raise ValueError("lots must be >= 1")
    lev_dec = Decimal(str(leverage))
    qty = spec.contract_value * Decimal(str(lots))
    notional_usd = qty * entry_price
    notional_inr = notional_usd * fx_usd_to_inr

    im_usd = notional_usd / lev_dec
    im_inr = im_usd * fx_usd_to_inr

    mm_rate = maintenance_margin_rate_for_notional(spec, notional_usd)
    mm_usd = notional_usd * mm_rate
    mm_inr = mm_usd * fx_usd_to_inr

    fee_rate = spec.taker_fee_rate if use_taker else spec.maker_fee_rate
    _, _, entry_total_usd = calculate_fee_with_gst(notional_usd, fee_rate, gst_rate, fee_includes_gst)
    _, _, exit_total_usd = calculate_fee_with_gst(notional_usd, fee_rate, gst_rate, fee_includes_gst)
    total_fees_gst_inr = (entry_total_usd + exit_total_usd) * fx_usd_to_inr

    bankruptcy, liq, liq_dist_pct = calculate_liquidation_prices(
        side=side,
        entry_price=entry_price,
        leverage=lev_dec,
        mm_rate=mm_rate,
        exit_fee_rate=fee_rate,
        gst_rate=gst_rate,
        fee_includes_gst=fee_includes_gst,
    )

    funding_usd = estimate_funding_cost_usd(
        notional_usd=notional_usd,
        funding_rate_per_interval=funding_rate_per_interval,
        holding_hours=expected_holding_hours,
        interval_hours=spec.funding_interval_hours,
        side=side,
    )
    funding_inr = max(ZERO, funding_usd * fx_usd_to_inr)
    slippage_usd = estimate_slippage_usd(notional_usd, slippage_bps)
    slippage_inr = slippage_usd * fx_usd_to_inr

    total_cost_inr = total_fees_gst_inr + funding_inr + slippage_inr

    return MarginCostBreakdown(
        lots=lots,
        quantity_asset=q_dec(qty, "0.000001"),
        notional_usd=q_dec(notional_usd, "0.0001"),
        notional_inr=q_dec(notional_inr, "0.01"),
        initial_margin_usd=q_dec(im_usd, "0.0001"),
        initial_margin_inr=q_dec(im_inr, "0.01"),
        maintenance_margin_usd=q_dec(mm_usd, "0.0001"),
        maintenance_margin_inr=q_dec(mm_inr, "0.01"),
        mm_rate=q_dec(mm_rate, "0.000001"),
        bankruptcy_price=bankruptcy,
        liquidation_price=liq,
        liquidation_distance_pct=liq_dist_pct,
        entry_fee_gst_usd=entry_total_usd,
        exit_fee_gst_usd=exit_total_usd,
        total_fees_gst_inr=q_dec(total_fees_gst_inr, "0.01"),
        est_funding_inr=q_dec(funding_inr, "0.01"),
        est_slippage_inr=q_dec(slippage_inr, "0.01"),
        total_est_cost_inr=q_dec(total_cost_inr, "0.01"),
    )


def compute_lots_for_risk_budget(
    spec: ContractSpecDecimal,
    entry_price: Decimal,
    stop_loss: Decimal,
    risk_budget_inr: Decimal,
    fx_usd_to_inr: Decimal = Decimal("85"),
) -> int:
    """Return floor integer lots so stop-loss loss fits inside risk_budget_inr."""
    stop_dist_usd = abs(entry_price - stop_loss)
    if stop_dist_usd <= ZERO or risk_budget_inr <= ZERO:
        return 0
    loss_per_lot_inr = stop_dist_usd * spec.contract_value * fx_usd_to_inr
    if loss_per_lot_inr <= ZERO:
        return 0
    raw_lots = (risk_budget_inr / loss_per_lot_inr).to_integral_value(rounding=ROUND_DOWN)
    return max(0, int(raw_lots))


def compute_lots_for_fixed_margin(
    spec: ContractSpecDecimal,
    entry_price: Decimal,
    margin_budget_inr: Decimal,
    leverage: int,
    fx_usd_to_inr: Decimal = Decimal("85"),
) -> int:
    """Research-only stress-test sizing: floor lots using fixed margin allocation * leverage."""
    if entry_price <= ZERO or margin_budget_inr <= ZERO or leverage <= 0:
        return 0
    notional_budget_usd = (margin_budget_inr / fx_usd_to_inr) * Decimal(str(leverage))
    notional_per_lot_usd = entry_price * spec.contract_value
    if notional_per_lot_usd <= ZERO:
        return 0
    raw_lots = (notional_budget_usd / notional_per_lot_usd).to_integral_value(rounding=ROUND_DOWN)
    return max(0, int(raw_lots))
