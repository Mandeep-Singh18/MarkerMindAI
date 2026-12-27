from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class Timeframe(str, Enum):
    M1 = "1m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"

    @property
    def seconds(self) -> int:
        return {
            Timeframe.M1: 60,
            Timeframe.M15: 900,
            Timeframe.H1: 3600,
            Timeframe.H4: 14400,
            Timeframe.D1: 86400,
        }[self]


class DataHealthState(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    STALE = "stale"
    UNAVAILABLE = "unavailable"


class ProductSpec(BaseModel):
    """Normalized perpetual futures contract specification."""

    exchange: str
    exchange_product_id: int
    symbol: str
    contract_type: str
    state: str
    description: str | None = None
    underlying_asset: str | None = None
    quoting_asset: str | None = None
    settling_asset: str | None = None
    contract_value: float = Field(gt=0)
    tick_size: float = Field(gt=0)
    initial_margin_pct: float = Field(gt=0)
    maintenance_margin_pct: float = Field(gt=0)
    max_leverage: float = Field(gt=0)
    max_leverage_notional: float | None = None
    taker_fee_rate: float = Field(ge=0)
    maker_fee_rate: float = Field(ge=0)
    funding_method: str | None = None
    position_size_limit: float | None = None
    impact_size: float | None = None
    raw_metadata: dict[str, Any] = Field(default_factory=dict)
    fetched_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("fetched_at_utc", mode="after")
    @classmethod
    def ensure_utc(cls, v: datetime) -> datetime:
        return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)

    def supported_leverage_scenarios(self, scenarios: list[int]) -> list[int]:
        """Return only the leverage levels allowed by this contract."""
        return [lev for lev in scenarios if lev <= self.max_leverage]


class TickerSnapshot(BaseModel):
    """Normalized real-time ticker snapshot preserving exchange provenance."""

    exchange: str
    symbol: str
    instrument_id: int | None = None
    last_price: float | None = None
    mark_price: float | None = None
    spot_price: float | None = None
    index_price: float | None = None
    best_bid: float | None = None
    best_ask: float | None = None
    bid_size: float | None = None
    ask_size: float | None = None
    spread: float | None = None
    spread_bps: float | None = None
    open_24h: float | None = None
    high_24h: float | None = None
    low_24h: float | None = None
    volume_24h: float | None = None
    turnover_usd_24h: float | None = None
    open_interest: float | None = None
    open_interest_usd: float | None = None
    funding_rate: float | None = None
    basis: float | None = None
    basis_bps: float | None = None
    exchange_timestamp_utc: datetime
    ingested_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source: str = "rest_ticker"


class Candle(BaseModel):
    """Normalized OHLCV candle in strict UTC."""

    exchange: str
    symbol: str
    timeframe: str
    timestamp_utc: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    source: str = "rest_history_candles"

    @field_validator("timestamp_utc", mode="after")
    @classmethod
    def ensure_utc(cls, v: datetime) -> datetime:
        return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


class CandleValidationReport(BaseModel):
    """Outcome of data-quality validation for a batch of candles."""

    exchange: str
    symbol: str
    timeframe: str
    total_input: int
    valid_count: int
    rejected_count: int
    duplicate_count: int
    missing_candle_count: int
    missing_timestamps_sample: list[datetime] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    first_timestamp_utc: datetime | None = None
    last_timestamp_utc: datetime | None = None
    is_valid: bool
    is_stale: bool = False
    staleness_seconds: float | None = None
    checked_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SyncResult(BaseModel):
    """Result returned by a historical candle sync run."""

    exchange: str
    symbol: str
    timeframe: str
    fetched_count: int
    inserted_count: int
    updated_count: int
    raw_parquet_path: str | None = None
    processed_parquet_path: str | None = None
    validation: CandleValidationReport
    started_at_utc: datetime
    completed_at_utc: datetime
    error: str | None = None


class ExchangeHealth(BaseModel):
    """Health check summary for an exchange adapter."""

    exchange: str
    environment: str
    status: DataHealthState
    base_url: str
    latency_ms: float | None = None
    checked_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    message: str | None = None
