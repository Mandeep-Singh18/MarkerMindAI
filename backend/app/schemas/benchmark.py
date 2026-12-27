from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

CRYPTO_GOLD_USDT_WARNING = "CRYPTO_GOLD_USDT_BASIS_NOT_SPOT_XAU"


class BinanceTickerDetail(BaseModel):
    """Decimal-precision snapshot for a Binance USD-M perpetual contract."""

    exchange: str = "binance_usdm"
    instrument_id: str  # e.g., binance_usdm:BTCUSDT
    symbol: str
    quote_asset: str = "USDT"
    asset_classification: str = "crypto_perpetual"  # or tokenized_crypto_gold_usdt
    warning_tag: str | None = None
    last_price: Decimal | None = None
    mark_price: Decimal | None = None
    index_price: Decimal | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    bid_qty: Decimal | None = None
    ask_qty: Decimal | None = None
    spread: Decimal | None = None
    spread_bps: Decimal | None = None
    funding_rate_8h: Decimal | None = None
    funding_rate_annualized_pct: Decimal | None = None
    next_funding_time_utc: datetime | None = None
    open_interest: Decimal | None = None
    open_interest_notional_usdt: Decimal | None = None
    exchange_timestamp_utc: datetime
    ingested_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source: str = "binance_fapi_public_rest"


class PairBenchmarkSnapshot(BaseModel):
    """Cross-exchange comparison between a Delta India perpetual and a Binance USD-M perpetual.

    All price, spread, basis, and funding comparisons use Python Decimal for exactness.
    OHLCV series are NEVER merged across exchanges.
    """

    pair_group: str  # "BTC" or "GOLD"
    primary_instrument_id: str  # e.g., delta_india:BTCUSD
    secondary_instrument_id: str  # e.g., binance_usdm:BTCUSDT
    available: bool = True
    unavailable_reason: str | None = None
    asset_classification: str
    warning_tags: list[str] = Field(default_factory=list)
    note: str | None = None

    # Prices (Decimal serialized as string for exact JSON representation)
    delta_mark_price: Decimal | None = None
    delta_last_price: Decimal | None = None
    delta_best_bid: Decimal | None = None
    delta_best_ask: Decimal | None = None
    delta_spread_bps: Decimal | None = None

    binance_mark_price: Decimal | None = None
    binance_index_price: Decimal | None = None
    binance_best_bid: Decimal | None = None
    binance_best_ask: Decimal | None = None
    binance_spread_bps: Decimal | None = None

    # Basis: Delta - Binance (USD vs USDT for BTC/XAUT/PAXG)
    price_diff_usd_vs_usdt: Decimal | None = None
    basis_pct: Decimal | None = None
    basis_bps: Decimal | None = None

    # Funding comparison (normalized to 8h equivalent and annualized %)
    delta_funding_rate_8h: Decimal | None = None
    delta_funding_annualized_pct: Decimal | None = None
    binance_funding_rate_8h: Decimal | None = None
    binance_funding_annualized_pct: Decimal | None = None
    funding_diff_8h: Decimal | None = None
    funding_diff_annualized_pct: Decimal | None = None

    # Open interest comparison
    delta_open_interest: Decimal | None = None
    binance_open_interest: Decimal | None = None
    open_interest_ratio_delta_to_binance: Decimal | None = None

    # Candle close correlation over strictly overlapping UTC timestamps (separate series)
    overlapping_candle_count: int = 0
    close_price_correlation: float | None = None
    correlation_timeframe: str | None = None

    # Timestamp skew & staleness diagnostics
    delta_timestamp_utc: datetime | None = None
    binance_timestamp_utc: datetime | None = None
    timestamp_skew_seconds: Decimal | None = None
    skew_exceeds_threshold: bool = False
    delta_stale: bool = False
    binance_stale: bool = False
    flags: list[str] = Field(default_factory=list)


class SpreadSeriesPoint(BaseModel):
    timestamp_utc: datetime
    delta_close: Decimal
    binance_close: Decimal
    diff: Decimal
    basis_bps: Decimal
    basis_pct: Decimal


class SpreadSeriesResponse(BaseModel):
    pair: str
    timeframe: str
    primary_instrument_id: str
    secondary_instrument_id: str
    warning_tags: list[str] = Field(default_factory=list)
    note: str | None = None
    overlap_count: int
    correlation: float | None = None
    points: list[SpreadSeriesPoint]
    metadata: dict[str, Any] = Field(default_factory=dict)
