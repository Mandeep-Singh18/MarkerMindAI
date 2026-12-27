from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.risk.margin_calculator import (
    CONTRACT_FUNDING_INTERVAL_HOURS,
    ContractSpecDecimal,
    calculate_fee_with_gst,
    estimate_funding_cost_usd,
    estimate_slippage_usd,
)
from app.services.risk_backtest_service import default_fallback_spec


def label_triple_barrier(
    candles: pd.DataFrame,
    features: pd.DataFrame | None = None,
    *,
    symbol: str,
    timeframe: str,
    horizon_bars: int = 24,
    take_profit_atr: float = 2.0,
    stop_loss_atr: float = 1.0,
    side: pd.Series | None = None,
    spec: ContractSpecDecimal | None = None,
    gst_rate: float = 0.18,
    fee_includes_gst: bool = False,
    usd_to_inr: float = 85.0,
    slippage_bps: float = 2.0,
    funding_rate_per_interval: float = 0.00005,
) -> pd.DataFrame:
    """Label causal events from the next bar onward; same-bar stop wins conservatively.

    Labels are from the event's side: +1 take-profit, -1 stop-loss, 0 timeout.
    Event side is supplied or derived from the completed-bar EMA20/EMA50 relationship.
    """
    if horizon_bars < 1 or take_profit_atr <= 0 or stop_loss_atr <= 0:
        raise ValueError("horizon_bars and barrier multiples must be positive.")
    if candles.empty:
        return pd.DataFrame(columns=["label", "barrier_hit", "exit_bar", "label_end_index", "net_r_multiple"])

    required = {"open", "high", "low", "close"}
    if not required.issubset(candles.columns):
        raise ValueError(f"candles must contain {sorted(required)}.")
    if "timestamp_utc" in candles and not pd.to_datetime(candles["timestamp_utc"], utc=True).is_monotonic_increasing:
        raise ValueError("candles must be sorted chronologically.")
    raw = candles.reset_index(drop=True).copy()
    feat = features.reset_index(drop=True) if features is not None else raw
    if len(feat) != len(raw):
        raise ValueError("features and candles must have the same number of rows.")
    if "atr_14" not in feat:
        raise ValueError("features must contain causal atr_14 values.")
    if side is not None and len(side) != len(raw):
        raise ValueError("side must have the same number of rows as candles.")

    contract = spec or default_fallback_spec(symbol)
    interval_hours = CONTRACT_FUNDING_INTERVAL_HOURS.get(symbol.upper(), contract.funding_interval_hours)
    tf_hours = _timeframe_hours(timeframe)
    fee_rate = float(contract.taker_fee_rate)
    gst = float(gst_rate)
    fx = float(usd_to_inr)
    slip = float(slippage_bps)
    funding_rate = float(funding_rate_per_interval)
    output: list[dict[str, Any]] = []

    for i in range(len(raw)):
        base = {
            "label": np.nan,
            "barrier_hit": None,
            "exit_bar": None,
            "label_end_index": None,
            "entry_side": None,
            "entry_price": None,
            "exit_price": None,
            "net_r_multiple": np.nan,
        }
        atr = feat.iloc[i]["atr_14"]
        if i + 1 >= len(raw) or i + horizon_bars >= len(raw) or pd.isna(atr) or float(atr) <= 0:
            output.append(base)
            continue

        if side is not None:
            raw_side = side.iloc[i]
            normalized_side = str(raw_side).upper()
            if normalized_side in ("LONG", "1", "+1", "1.0"):
                direction = 1
            elif normalized_side in ("SHORT", "-1", "-1.0"):
                direction = -1
            else:
                raise ValueError(f"Unsupported event side '{raw_side}'. Use LONG or SHORT.")
        elif {"ema_20", "ema_50"}.issubset(feat.columns):
            e20, e50 = feat.iloc[i][["ema_20", "ema_50"]]
            if pd.isna(e20) or pd.isna(e50) or e20 == e50:
                output.append(base)
                continue
            direction = 1 if e20 > e50 else -1
        else:
            raise ValueError("Provide side or causal ema_20 and ema_50 features.")

        entry = float(raw.iloc[i]["close"])
        risk = float(atr) * stop_loss_atr
        tp = entry + direction * float(atr) * take_profit_atr
        sl = entry - direction * risk
        end = min(i + horizon_bars, len(raw) - 1)
        hit: str = "timeout"
        exit_index = end
        exit_price = float(raw.iloc[end]["close"])

        for j in range(i + 1, end + 1):
            bar = raw.iloc[j]
            high, low = float(bar["high"]), float(bar["low"])
            stop_hit = low <= sl if direction == 1 else high >= sl
            target_hit = high >= tp if direction == 1 else low <= tp
            if stop_hit:
                hit, exit_index = "sl", j
                # If the market gaps through a barrier, use the worse opening fill.
                open_price = float(bar["open"])
                exit_price = min(sl, open_price) if direction == 1 else max(sl, open_price)
                break
            if target_hit:
                hit, exit_index = "tp", j
                open_price = float(bar["open"])
                exit_price = max(tp, open_price) if direction == 1 else min(tp, open_price)
                break

        gross_usd = (exit_price - entry) * direction * float(contract.contract_value)
        entry_notional = entry * float(contract.contract_value)
        exit_notional = exit_price * float(contract.contract_value)
        _, _, entry_fee = calculate_fee_with_gst(
            _decimal(entry_notional), _decimal(fee_rate), _decimal(gst), fee_includes_gst
        )
        _, _, exit_fee = calculate_fee_with_gst(
            _decimal(exit_notional), _decimal(fee_rate), _decimal(gst), fee_includes_gst
        )
        funding_intervals = int((exit_index - i) * tf_hours // interval_hours)
        held_hours = funding_intervals * interval_hours
        funding_usd = estimate_funding_cost_usd(
            notional_usd=_decimal(entry_notional),
            funding_rate_per_interval=_decimal(funding_rate),
            holding_hours=_decimal(held_hours),
            interval_hours=interval_hours,
            side="LONG" if direction == 1 else "SHORT",
        )
        slippage_usd = estimate_slippage_usd(
            _decimal(entry_notional), _decimal(slip)
        )
        net_inr = (
            _decimal(gross_usd) - entry_fee - exit_fee - funding_usd - slippage_usd
        ) * _decimal(fx)
        risk_inr = _decimal(risk * float(contract.contract_value) * fx)
        net_r = float(net_inr / risk_inr) if risk_inr > 0 else float("nan")
        label = 1 if hit == "tp" else (-1 if hit == "sl" else 0)
        output.append(
            {
                **base,
                "label": label,
                "barrier_hit": hit,
                "exit_bar": exit_index,
                "label_end_index": exit_index,
                "entry_side": "LONG" if direction == 1 else "SHORT",
                "entry_price": entry,
                "exit_price": exit_price,
                "net_r_multiple": net_r,
            }
        )

    return pd.DataFrame(output, index=candles.index)


def _timeframe_hours(timeframe: str) -> float:
    units = {"m": 1 / 60, "h": 1, "d": 24}
    try:
        return float(timeframe[:-1]) * units[timeframe[-1].lower()]
    except (KeyError, ValueError, IndexError) as exc:
        raise ValueError(f"Unsupported timeframe: {timeframe}") from exc


def _decimal(value: float):
    from decimal import Decimal

    return Decimal(str(value))
