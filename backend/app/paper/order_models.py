from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    LIQUIDATED = "LIQUIDATED"


class PositionStatus(str, Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class EngineState(str, Enum):
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"


@dataclass(frozen=True)
class FillResult:
    status: OrderStatus
    lots_filled: int
    fill_price: Decimal | None
    fee_gst_usd: Decimal
    fee_gst_inr: Decimal
    slippage_usd: Decimal
    slippage_inr: Decimal
    is_maker: bool
    note: str
