from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class LiveStatus(str, Enum):
    LIVE = "LIVE"
    STALE = "STALE"
    DISCONNECTED = "DISCONNECTED"


class LiveInstrumentState(BaseModel):
    """Real-time normalized market state for a single Delta India perpetual contract.

    All numeric price/spread/basis/funding values use Python Decimal for exactness.
    Every snapshot explicitly reports freshness (`age_seconds`, `status`) and `source`.
    """

    exchange: str = "delta_india"
    instrument_id: str  # e.g., delta_india:BTCUSD
    symbol: str
    product_id: int | None = None
    last_price: Decimal | None = None
    mark_price: Decimal | None = None
    index_price: Decimal | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    spread: Decimal | None = None
    spread_bps: Decimal | None = None
    mark_index_basis: Decimal | None = None
    mark_index_basis_bps: Decimal | None = None
    funding_rate_pct_raw: Decimal | None = None  # Delta native % unit (e.g. 0.005 = 0.005%)
    funding_rate_8h_fraction: Decimal | None = None  # Normalized decimal fraction (e.g. 0.00005)
    open_interest: Decimal | None = None
    last_trade_size: Decimal | None = None
    last_trade_side: str | None = None
    candle_1m_open: Decimal | None = None
    candle_1m_high: Decimal | None = None
    candle_1m_low: Decimal | None = None
    candle_1m_close: Decimal | None = None
    candle_1m_volume: Decimal | None = None
    candle_1m_timestamp_utc: datetime | None = None
    last_update_utc: datetime | None = None
    last_ws_update_utc: datetime | None = None
    last_rest_update_utc: datetime | None = None
    age_seconds: float | None = None
    source: str = "rest_fallback"  # "ws" or "rest_fallback"
    status: LiveStatus = LiveStatus.DISCONNECTED
    sequence_id: int | None = None
    ws_messages_count: int = 0


class LiveWSHealth(BaseModel):
    ws_url: str
    connected: bool = False
    started_at_utc: datetime | None = None
    uptime_seconds: float = 0.0
    reconnect_count: int = 0
    messages_total: int = 0
    messages_per_second: float = 0.0
    last_message_utc: datetime | None = None
    last_error: str | None = None
    accepted_channels: list[str] = Field(default_factory=list)
    rejected_channels: list[dict[str, Any]] = Field(default_factory=list)
    rest_fallback_active: bool = True
    rest_poll_interval_seconds: float = 3.0


class LiveSnapshotResponse(BaseModel):
    paper_trading_only: bool = True
    real_order_placement_enabled: bool = False
    exchange: str = "delta_india"
    status: LiveStatus
    generated_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    ws_health: LiveWSHealth
    instruments: dict[str, LiveInstrumentState]
