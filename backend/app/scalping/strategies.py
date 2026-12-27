from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pandas as pd

from app.risk.margin_calculator import calculate_fee_with_gst
from app.risk.margin_calculator import ContractSpecDecimal


FEE_TO_TARGET_MAX_FRACTION = Decimal("0.35")
STRATEGY_VERSIONS = {
    "scalp_momentum_burst": "0.1.0",
    "scalp_micro_reversion": "0.1.0",
}


@dataclass(frozen=True)
class ScalpSignal:
    strategy_id: str
    side: str
    reference_price: Decimal
    stop_loss: Decimal
    take_profit: Decimal
    expected_target_move: Decimal
    fee_gate_cost: Decimal


def fee_to_target_gate(
    *,
    price: Decimal,
    expected_target_move: Decimal,
    spec: ContractSpecDecimal,
    spread_bps: Decimal = Decimal("2"),
    slippage_bps: Decimal = Decimal("2"),
    gst_rate: Decimal = Decimal("0.18"),
) -> tuple[bool, Decimal]:
    """Conservatively compare taker round-trip fee+GST and spread/slippage to target."""
    if price <= 0 or expected_target_move <= 0:
        return False, Decimal("0")
    unit_notional = price * spec.contract_value
    _, _, entry_fee = calculate_fee_with_gst(
        unit_notional, spec.taker_fee_rate, gst_rate, fee_includes_gst=False
    )
    _, _, exit_fee = calculate_fee_with_gst(
        unit_notional, spec.taker_fee_rate, gst_rate, fee_includes_gst=False
    )
    spread_cost = unit_notional * spread_bps / Decimal("10000")
    slippage_cost = unit_notional * slippage_bps * Decimal("2") / Decimal("10000")
    total_cost = entry_fee + exit_fee + spread_cost + slippage_cost
    target_value = expected_target_move * spec.contract_value
    return total_cost < FEE_TO_TARGET_MAX_FRACTION * target_value, total_cost


def generate_signal(
    strategy_id: str,
    features: pd.DataFrame,
    index: int,
    spec: ContractSpecDecimal,
    *,
    spread_bps: Decimal = Decimal("2"),
    slippage_bps: Decimal = Decimal("2"),
) -> ScalpSignal | None:
    if strategy_id not in STRATEGY_VERSIONS:
        raise ValueError(f"Unknown experimental scalping strategy '{strategy_id}'.")
    if index < 0 or index >= len(features):
        raise IndexError("Feature index is outside the available frame.")

    row = features.iloc[index]
    required = ("micro_atr", "ema_fast", "ema_slow", "spread_to_atr", "atr_pct")
    if any(pd.isna(row[column]) for column in required):
        return None

    close = Decimal(str(row["close"]))
    atr = Decimal(str(row["micro_atr"]))
    if close <= 0 or atr <= 0:
        return None

    side: str | None = None
    if strategy_id == "scalp_momentum_burst":
        if any(pd.isna(row[column]) for column in ("rvol_spike", "prior_high_10", "prior_low_10")):
            return None
        if float(row["spread_to_atr"]) > 0.20 or float(row["rvol_spike"]) < 1.5:
            return None
        if (
            float(row["ema_fast"]) > float(row["ema_slow"])
            and float(row["close"]) > float(row["prior_high_10"])
            and float(row["close"]) > float(row["open"])
        ):
            side = "LONG"
        elif (
            float(row["ema_fast"]) < float(row["ema_slow"])
            and float(row["close"]) < float(row["prior_low_10"])
            and float(row["close"]) < float(row["open"])
        ):
            side = "SHORT"
    else:
        if float(row["atr_pct"]) > 0.002 or float(row["spread_to_atr"]) > 0.20:
            return None
        lower_wick = float(row["lower_wick"])
        upper_wick = float(row["upper_wick"])
        body = max(float(row["body"]), float(row["close"]) * 0.00001)
        if (
            float(row["close"]) < float(row["ema_fast"]) - 1.25 * float(row["micro_atr"])
            and float(row["close"]) > float(row["open"])
            and lower_wick >= 1.5 * body
        ):
            side = "LONG"
        elif (
            float(row["close"]) > float(row["ema_fast"]) + 1.25 * float(row["micro_atr"])
            and float(row["close"]) < float(row["open"])
            and upper_wick >= 1.5 * body
        ):
            side = "SHORT"

    if side is None:
        return None

    target_move = atr * Decimal("1.5")
    allowed, cost = fee_to_target_gate(
        price=close,
        expected_target_move=target_move,
        spec=spec,
        spread_bps=spread_bps,
        slippage_bps=slippage_bps,
    )
    if not allowed:
        return None
    stop = close - atr if side == "LONG" else close + atr
    target = close + target_move if side == "LONG" else close - target_move
    return ScalpSignal(
        strategy_id=strategy_id,
        side=side,
        reference_price=close,
        stop_loss=stop,
        take_profit=target,
        expected_target_move=target_move,
        fee_gate_cost=cost,
    )
