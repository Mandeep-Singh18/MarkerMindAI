from __future__ import annotations

import json
import math
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pandas as pd

FillMode = Literal["maker_first", "taker_only", "hybrid"]
TAPE_L2_REPLAY = "TAPE_L2_REPLAY"
LOW_FIDELITY_CANDLE_PROXY = "LOW_FIDELITY_CANDLE_PROXY"


@dataclass(frozen=True)
class ExecutionConfig:
    spread_bps: Decimal = Decimal("2")
    latency_ms: int = 250
    slippage_bps: Decimal = Decimal("2")
    order_expiry_bars: int = 2
    crossing_buffer_bps: Decimal = Decimal("0.1")
    volume_participation_rate: Decimal = Decimal("0.01")
    max_fill_fraction_per_bar: Decimal = Decimal("0.50")

    def __post_init__(self) -> None:
        if self.spread_bps < 0 or self.slippage_bps < 0 or self.crossing_buffer_bps < 0:
            raise ValueError("Spread, slippage, and crossing buffer must be non-negative.")
        if not 100 <= self.latency_ms <= 500:
            raise ValueError("latency_ms must be between 100 and 500.")
        if self.order_expiry_bars < 1:
            raise ValueError("order_expiry_bars must be >= 1.")
        if not 0 < self.volume_participation_rate <= 1:
            raise ValueError("volume_participation_rate must be in (0, 1].")
        if not 0 < self.max_fill_fraction_per_bar <= 1:
            raise ValueError("max_fill_fraction_per_bar must be in (0, 1].")


@dataclass(frozen=True)
class TapeReplay:
    trades: pd.DataFrame
    books: pd.DataFrame
    l2_coverage: float

    @property
    def has_usable_l2(self) -> bool:
        return not self.books.empty and self.l2_coverage >= 0.90

    def feature_frame(self) -> pd.DataFrame | None:
        parts: list[pd.DataFrame] = []
        if not self.trades.empty and "volume_delta" in self.trades:
            trade_features = self.trades.dropna(subset=["volume_delta"]).copy()
            if not trade_features.empty:
                trade_features["timestamp_utc"] = trade_features["timestamp_utc"].dt.floor("min")
                parts.append(
                    trade_features.groupby("timestamp_utc", as_index=False)["volume_delta"].sum()
                )
        if not self.books.empty and "bid_ask_imbalance" in self.books:
            book_features = self.books.copy()
            book_features["timestamp_utc"] = book_features["timestamp_utc"].dt.floor("min")
            parts.append(
                book_features.groupby("timestamp_utc", as_index=False)["bid_ask_imbalance"].mean()
            )
        if not parts:
            return None
        merged = parts[0]
        for part in parts[1:]:
            merged = merged.merge(part, on="timestamp_utc", how="outer", validate="one_to_one")
        return merged.sort_values("timestamp_utc").reset_index(drop=True)


@dataclass(frozen=True)
class SimulatedOrder:
    status: str
    requested_lots: int
    filled_lots: int
    fill_price: Decimal | None
    is_maker: bool | None
    fill_index: int | None
    note: str
    maker_lots: int = 0
    taker_lots: int = 0
    maker_average_price: Decimal | None = None
    taker_average_price: Decimal | None = None


def load_recorded_tape(
    tape_dir: Path,
    symbol: str,
    candles: pd.DataFrame,
) -> TapeReplay:
    """Load Phase 3 JSONL trade/depth records without treating trades as L2 quotes."""
    trade_events: list[dict] = []
    book_events: list[dict] = []
    if tape_dir.exists():
        for path in sorted(tape_dir.glob("*.jsonl")):
            with path.open("r", encoding="utf-8") as handle:
                for line_number, line in enumerate(handle, 1):
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"Malformed tape JSON at {path}:{line_number}.") from exc
                    payload = record.get("payload")
                    if not isinstance(payload, dict):
                        continue
                    record_symbol = record.get("symbol") or payload.get("sy") or payload.get("symbol")
                    if str(record_symbol or "").upper() != symbol.upper():
                        continue
                    event_time = record.get("exchange_timestamp_utc") or record.get("received_at_utc")
                    if event_time is None:
                        continue
                    ts = pd.Timestamp(event_time)
                    if ts.tzinfo is None:
                        ts = ts.tz_localize("UTC")
                    else:
                        ts = ts.tz_convert("UTC")
                    channel = str(record.get("channel") or payload.get("type") or "").lower()

                    if channel in {"trades", "all_trades", "trade"}:
                        price = payload.get("p", payload.get("price"))
                        size = payload.get("s", payload.get("size"))
                        signed_size = _signed_trade_size(payload)
                        if price is not None and size is not None:
                            trade_events.append(
                                {
                                    "timestamp_utc": ts,
                                    "price": float(price),
                                    "size": float(size),
                                    "volume_delta": signed_size,
                                }
                            )
                    elif "orderbook" in channel or channel in {"book", "l2"}:
                        book = _parse_book(payload)
                        if book is not None:
                            book_events.append({"timestamp_utc": ts, **book})

    trades = _aggregate_trades(trade_events)
    books = _aggregate_books(book_events)
    if candles.empty or books.empty:
        coverage = 0.0
    else:
        candle_minutes = pd.to_datetime(candles["timestamp_utc"], utc=True).dt.floor("min")
        coverage = float(candle_minutes.isin(books["timestamp_utc"].dt.floor("min")).mean())
    return TapeReplay(trades=trades, books=books, l2_coverage=coverage)


def _signed_trade_size(payload: dict) -> float | None:
    side = payload.get("side") or payload.get("aggressor_side")
    if side is not None:
        normalized = str(side).lower()
        if normalized in {"buy", "bid", "buyer", "long"}:
            return abs(float(payload.get("s", payload.get("size", 0))))
        if normalized in {"sell", "ask", "seller", "short"}:
            return -abs(float(payload.get("s", payload.get("size", 0))))
    buyer_maker = payload.get("buyer_maker", payload.get("is_buyer_maker"))
    if isinstance(buyer_maker, bool):
        size = abs(float(payload.get("s", payload.get("size", 0))))
        return -size if buyer_maker else size
    return None


def _parse_book(payload: dict) -> dict | None:
    bids = payload.get("bids")
    asks = payload.get("asks")
    if isinstance(payload.get("orderbook"), dict):
        bids = bids or payload["orderbook"].get("bids")
        asks = asks or payload["orderbook"].get("asks")
    parsed_bids = _parse_levels(bids)
    parsed_asks = _parse_levels(asks)
    if not parsed_bids or not parsed_asks:
        return None
    bid_volume = sum(size for _, size in parsed_bids[:10])
    ask_volume = sum(size for _, size in parsed_asks[:10])
    total = bid_volume + ask_volume
    if total <= 0:
        return None
    best_bid = max(price for price, _ in parsed_bids)
    best_ask = min(price for price, _ in parsed_asks)
    if best_bid <= 0 or best_ask < best_bid:
        return None
    return {
        "best_bid": best_bid,
        "best_ask": best_ask,
        "bid_size": bid_volume,
        "ask_size": ask_volume,
        "bid_ask_imbalance": (bid_volume - ask_volume) / total,
    }


def _parse_levels(levels: object) -> list[tuple[float, float]]:
    if not isinstance(levels, list):
        return []
    parsed: list[tuple[float, float]] = []
    for level in levels:
        if isinstance(level, (list, tuple)) and len(level) >= 2:
            price, size = level[0], level[1]
        elif isinstance(level, dict):
            price, size = level.get("price"), level.get("size")
        else:
            continue
        try:
            px, qty = float(price), float(size)
        except (TypeError, ValueError):
            continue
        if px > 0 and qty > 0:
            parsed.append((px, qty))
    return parsed


def _aggregate_trades(events: list[dict]) -> pd.DataFrame:
    columns = ["timestamp_utc", "price", "size", "volume_delta"]
    if not events:
        return pd.DataFrame(columns=columns)
    frame = pd.DataFrame(events)
    return frame.sort_values("timestamp_utc").reset_index(drop=True)


def _aggregate_books(events: list[dict]) -> pd.DataFrame:
    if not events:
        return pd.DataFrame(
            columns=["timestamp_utc", "best_bid", "best_ask", "bid_size", "ask_size", "bid_ask_imbalance"]
        )
    return (
        pd.DataFrame(events)
        .sort_values("timestamp_utc")
        .drop_duplicates("timestamp_utc", keep="last")
        .reset_index(drop=True)
    )


def simulate_entry(
    *,
    candles: pd.DataFrame,
    signal_index: int,
    side: str,
    reference_price: Decimal,
    requested_lots: int,
    fill_mode: FillMode,
    config: ExecutionConfig,
    tape: TapeReplay | None = None,
) -> SimulatedOrder:
    if requested_lots < 1:
        raise ValueError("requested_lots must be >= 1.")
    if side.upper() not in {"LONG", "SHORT"}:
        raise ValueError("side must be LONG or SHORT.")
    if fill_mode not in {"maker_first", "taker_only", "hybrid"}:
        raise ValueError(f"Unsupported fill mode '{fill_mode}'.")
    if signal_index < 0 or signal_index >= len(candles):
        raise IndexError("signal_index is outside the candle frame.")

    entry_start = signal_index + 1
    last_index = min(len(candles) - 1, signal_index + config.order_expiry_bars)
    if entry_start > last_index:
        return _unfilled(requested_lots, "EXPIRED", "No subsequent candle is available.")

    if tape is not None and tape.has_usable_l2:
        tape_result = _simulate_l2_entry(
            candles=candles,
            signal_index=signal_index,
            side=side.upper(),
            reference_price=reference_price,
            requested_lots=requested_lots,
            fill_mode=fill_mode,
            config=config,
            tape=tape,
        )
        if tape_result is not None:
            return tape_result

    if fill_mode == "taker_only":
        return _candle_taker_fill(
            candles, entry_start, side.upper(), requested_lots, config
        )

    limit_price = _maker_limit(reference_price, side.upper(), config.spread_bps)
    remaining = requested_lots
    filled = 0
    weighted_price = Decimal("0")
    maker_lots = 0
    maker_weighted_price = Decimal("0")
    taker_lots = 0
    taker_weighted_price = Decimal("0")
    first_fill_index: int | None = None
    last_maker_index = last_index if fill_mode == "maker_first" else max(entry_start, last_index - 1)

    for idx in range(entry_start, last_maker_index + 1):
        bar = candles.iloc[idx]
        if not _candle_traded_through(bar, side.upper(), limit_price, config.crossing_buffer_bps):
            continue
        capacity = _candle_fill_capacity(
            float(bar["volume"]), remaining, config
        )
        if capacity <= 0:
            continue
        filled += capacity
        maker_lots += capacity
        remaining -= capacity
        weighted_price += limit_price * capacity
        maker_weighted_price += limit_price * capacity
        first_fill_index = idx if first_fill_index is None else first_fill_index
        if remaining == 0:
            break

    if fill_mode == "hybrid" and remaining > 0:
        fallback_index = max(entry_start, last_index)
        fallback = _candle_taker_fill(
            candles, fallback_index, side.upper(), remaining, config
        )
        if fallback.filled_lots:
            filled += fallback.filled_lots
            weighted_price += (fallback.fill_price or Decimal("0")) * fallback.filled_lots
            taker_lots += fallback.filled_lots
            taker_weighted_price += (fallback.fill_price or Decimal("0")) * fallback.filled_lots
            remaining -= fallback.filled_lots
            first_fill_index = fallback.fill_index if first_fill_index is None else first_fill_index
            if remaining == 0:
                avg = weighted_price / Decimal(filled)
                return SimulatedOrder(
                    status="FILLED",
                    requested_lots=requested_lots,
                    filled_lots=filled,
                    fill_price=avg,
                    is_maker=None if maker_lots and taker_lots else False,
                    fill_index=first_fill_index,
                    note="Maker-first with taker fallback at order expiry.",
                    maker_lots=maker_lots,
                    taker_lots=taker_lots,
                    maker_average_price=maker_weighted_price / maker_lots if maker_lots else None,
                    taker_average_price=taker_weighted_price / taker_lots if taker_lots else None,
                )

    if filled:
        avg = weighted_price / Decimal(filled)
        status = "FILLED" if remaining == 0 else "PARTIALLY_FILLED"
        return SimulatedOrder(
            status=status,
            requested_lots=requested_lots,
            filled_lots=filled,
            fill_price=avg,
            is_maker=not bool(taker_lots),
            fill_index=first_fill_index,
            note=f"Passive limit / fallback fill; filled {filled}/{requested_lots}.",
            maker_lots=maker_lots,
            taker_lots=taker_lots,
            maker_average_price=maker_weighted_price / maker_lots if maker_lots else None,
            taker_average_price=taker_weighted_price / taker_lots if taker_lots else None,
        )
    return _unfilled(requested_lots, "EXPIRED", "Limit was not traded through before expiry.")


def _simulate_l2_entry(
    *,
    candles: pd.DataFrame,
    signal_index: int,
    side: str,
    reference_price: Decimal,
    requested_lots: int,
    fill_mode: FillMode,
    config: ExecutionConfig,
    tape: TapeReplay,
) -> SimulatedOrder | None:
    signal_close = pd.Timestamp(candles.iloc[signal_index]["timestamp_utc"]) + pd.Timedelta(minutes=1)
    eligible_at = signal_close + pd.Timedelta(milliseconds=config.latency_ms)
    expiry_at = signal_close + pd.Timedelta(minutes=config.order_expiry_bars)
    books = tape.books[
        (tape.books["timestamp_utc"] >= eligible_at)
        & (tape.books["timestamp_utc"] <= expiry_at)
    ]
    if books.empty:
        return _unfilled(requested_lots, "EXPIRED", "No L2 quote arrived after configured latency.")

    limit_price = _maker_limit(reference_price, side, config.spread_bps)
    remaining = requested_lots
    filled = 0
    weighted_price = Decimal("0")
    maker_lots = 0
    maker_weighted_price = Decimal("0")
    taker_lots = 0
    taker_weighted_price = Decimal("0")
    first_fill_index: int | None = None
    if fill_mode == "taker_only":
        for _, quote in books.iterrows():
            quote_index = _candle_index_for_time(candles, quote["timestamp_utc"])
            if quote_index is None:
                continue
            price, depth = _l2_taker_price(quote, side, config)
            capacity = min(remaining, max(0, math.floor(depth)))
            if capacity:
                filled += capacity
                remaining -= capacity
                weighted_price += price * capacity
                taker_lots += capacity
                taker_weighted_price += price * capacity
                first_fill_index = quote_index if first_fill_index is None else first_fill_index
            break

    maker_trades = tape.trades[
        (tape.trades["timestamp_utc"] >= eligible_at)
        & (tape.trades["timestamp_utc"] <= expiry_at)
    ]
    fallback_at = expiry_at - pd.Timedelta(minutes=1)
    if fill_mode == "hybrid":
        maker_trades = maker_trades[maker_trades["timestamp_utc"] < fallback_at]
    for _, trade in maker_trades.iterrows():
        if pd.isna(trade.get("volume_delta")):
            continue
        buffer = float(config.crossing_buffer_bps) / 10_000
        crossed = (
            float(trade["price"]) < float(limit_price) * (1 - buffer)
            and float(trade["volume_delta"]) < 0
            if side == "LONG"
            else float(trade["price"]) > float(limit_price) * (1 + buffer)
            and float(trade["volume_delta"]) > 0
        )
        if crossed:
            capacity = min(
                remaining,
                max(0, math.floor(float(trade["size"]) * float(config.volume_participation_rate))),
            )
            if capacity:
                filled += capacity
                maker_lots += capacity
                remaining -= capacity
                weighted_price += limit_price * capacity
                maker_weighted_price += limit_price * capacity
                event_index = _candle_index_for_time(candles, trade["timestamp_utc"])
                first_fill_index = event_index if first_fill_index is None else first_fill_index
        if remaining == 0:
            break

    if fill_mode == "hybrid" and remaining > 0:
        fallback_quotes = books[books["timestamp_utc"] >= fallback_at]
        for _, quote in fallback_quotes.iterrows():
            quote_index = _candle_index_for_time(candles, quote["timestamp_utc"])
            if quote_index is None:
                continue
            price, depth = _l2_taker_price(quote, side, config)
            capacity = min(remaining, max(0, math.floor(depth)))
            if capacity:
                filled += capacity
                remaining -= capacity
                weighted_price += price * capacity
                taker_lots += capacity
                taker_weighted_price += price * capacity
                first_fill_index = quote_index if first_fill_index is None else first_fill_index
                break
    if filled == 0:
        return _unfilled(requested_lots, "EXPIRED", "L2 quotes did not cross the passive limit.")
    avg = weighted_price / Decimal(filled)
    return SimulatedOrder(
        status="FILLED" if remaining == 0 else "PARTIALLY_FILLED",
        requested_lots=requested_lots,
        filled_lots=filled,
        fill_price=avg,
        is_maker=None if maker_lots and taker_lots else bool(maker_lots),
        fill_index=first_fill_index,
        note="L2 quote replay with latency and displayed top-of-book depth.",
        maker_lots=maker_lots,
        taker_lots=taker_lots,
        maker_average_price=maker_weighted_price / maker_lots if maker_lots else None,
        taker_average_price=taker_weighted_price / taker_lots if taker_lots else None,
    )


def _candle_taker_fill(
    candles: pd.DataFrame,
    index: int,
    side: str,
    lots: int,
    config: ExecutionConfig,
) -> SimulatedOrder:
    if index >= len(candles):
        return _unfilled(lots, "EXPIRED", "No candle available after latency penalty.")
    bar = candles.iloc[index]
    capacity = _candle_fill_capacity(float(bar["volume"]), lots, config)
    if capacity <= 0:
        return _unfilled(lots, "EXPIRED", "Insufficient proxy volume at next-bar execution.")
    mid = Decimal(str(bar["open"]))
    half_spread = config.spread_bps / Decimal("20000")
    slip = config.slippage_bps / Decimal("10000")
    multiplier = Decimal("1") + half_spread + slip if side == "LONG" else Decimal("1") - half_spread - slip
    px = mid * multiplier
    return SimulatedOrder(
        status="FILLED" if capacity == lots else "PARTIALLY_FILLED",
        requested_lots=lots,
        filled_lots=capacity,
        fill_price=px,
        is_maker=False,
        fill_index=index,
        note="Taker fill at next-bar open with spread and slippage penalty.",
        taker_lots=capacity,
        taker_average_price=px,
    )


def _candle_fill_capacity(volume: float, remaining: int, config: ExecutionConfig) -> int:
    if not math.isfinite(volume) or volume <= 0:
        return 0
    volume_capacity = math.floor(volume * float(config.volume_participation_rate))
    order_capacity = max(1, math.ceil(remaining * float(config.max_fill_fraction_per_bar)))
    return min(remaining, volume_capacity, order_capacity)


def _maker_limit(reference: Decimal, side: str, spread_bps: Decimal) -> Decimal:
    half_spread = spread_bps / Decimal("20000")
    return reference * (Decimal("1") - half_spread if side == "LONG" else Decimal("1") + half_spread)


def _candle_traded_through(bar: pd.Series, side: str, limit: Decimal, buffer_bps: Decimal) -> bool:
    threshold = buffer_bps / Decimal("10000")
    if side == "LONG":
        return Decimal(str(bar["low"])) < limit * (Decimal("1") - threshold)
    return Decimal(str(bar["high"])) > limit * (Decimal("1") + threshold)


def _l2_taker_price(quote: pd.Series, side: str, config: ExecutionConfig) -> tuple[Decimal, float]:
    reference = Decimal(str(quote["best_ask"] if side == "LONG" else quote["best_bid"]))
    slip = config.slippage_bps / Decimal("10000")
    multiplier = Decimal("1") + slip if side == "LONG" else Decimal("1") - slip
    depth = float(quote["ask_size"] if side == "LONG" else quote["bid_size"])
    return reference * multiplier, depth


def _candle_index_for_time(candles: pd.DataFrame, ts: pd.Timestamp) -> int | None:
    starts = pd.to_datetime(candles["timestamp_utc"], utc=True)
    eligible = starts[starts <= ts]
    return int(eligible.index[-1]) if not eligible.empty else None


def _unfilled(lots: int, status: str, note: str) -> SimulatedOrder:
    return SimulatedOrder(
        status=status,
        requested_lots=lots,
        filled_lots=0,
        fill_price=None,
        is_maker=None,
        fill_index=None,
        note=note,
    )
