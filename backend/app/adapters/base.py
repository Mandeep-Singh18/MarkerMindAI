from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from app.schemas.market import Candle, ExchangeHealth, ProductSpec, TickerSnapshot


class ExchangeAdapter(ABC):
    """Abstract base interface for independent exchange market-data adapters.

    Implementations must normalize incoming payloads into internal schemas
    while preserving original exchange, instrument identity, UTC timestamp,
    and data source provenance.
    """

    @property
    @abstractmethod
    def exchange_name(self) -> str: ...

    @abstractmethod
    async def get_products(
        self, symbols: list[str] | None = None, contract_type: str = "perpetual_futures"
    ) -> list[ProductSpec]: ...

    @abstractmethod
    async def get_ticker(self, symbol: str) -> TickerSnapshot: ...

    @abstractmethod
    async def get_historical_candles(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
    ) -> list[Candle]: ...

    @abstractmethod
    async def get_open_interest(self, symbol: str) -> float | None: ...

    @abstractmethod
    async def get_mark_price(self, symbol: str) -> float | None: ...

    @abstractmethod
    async def health_check(self) -> ExchangeHealth: ...

    # WebSocket subscription interface (implemented progressively in Phase 4)
    async def subscribe_trades(self, symbols: list[str]) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError(f"{self.exchange_name} trade stream is scheduled for Phase 4.")
        yield {}  # pragma: no cover

    async def subscribe_orderbook(self, symbols: list[str]) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError(f"{self.exchange_name} orderbook stream is scheduled for Phase 4.")
        yield {}  # pragma: no cover

    async def subscribe_ticker(self, symbols: list[str]) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError(f"{self.exchange_name} ticker stream is scheduled for Phase 4.")
        yield {}  # pragma: no cover

    async def subscribe_funding(self, symbols: list[str]) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError(f"{self.exchange_name} funding stream is scheduled for Phase 4.")
        yield {}  # pragma: no cover
