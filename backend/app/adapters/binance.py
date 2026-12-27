from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.adapters.base import ExchangeAdapter
from app.core.config import Settings
from app.schemas.benchmark import CRYPTO_GOLD_USDT_WARNING, BinanceTickerDetail
from app.schemas.market import (
    Candle,
    DataHealthState,
    ExchangeHealth,
    ProductSpec,
    TickerSnapshot,
    Timeframe,
)

logger = logging.getLogger(__name__)

GOLD_SYMBOLS_USDT = {"XAUTUSDT", "PAXGUSDT"}
# Binance USD-M standard funding interval is 8 hours -> 3 intervals/day * 365 = 1095/year
FUNDING_INTERVALS_PER_YEAR = Decimal("1095")
HUNDRED = Decimal("100")
BPS_MULT = Decimal("10000")


class BinanceAPIError(RuntimeError):
    """Raised when Binance USD-M public REST API returns an invalid or failed response."""


def to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value))
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def ms_to_utc(raw_ms: Any) -> datetime:
    """Explicitly convert Binance Unix millisecond timestamp to timezone-aware UTC datetime."""
    if raw_ms is None:
        return datetime.now(timezone.utc)
    ms = int(Decimal(str(raw_ms)))
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _asset_classification(symbol: str) -> tuple[str, str | None]:
    if symbol.upper() in GOLD_SYMBOLS_USDT:
        return "tokenized_crypto_gold_usdt", CRYPTO_GOLD_USDT_WARNING
    return "crypto_perpetual", None


class BinanceAdapter(ExchangeAdapter):
    """Public read-only market-data adapter for Binance USD-M Futures (https://fapi.binance.com).

    Non-negotiable constraints:
    - Public market data & benchmarking ONLY (no API keys, no orders, no execution).
    - Separate exchange identity: 'binance_usdm'.
    - Gold contracts (XAUTUSDT, PAXGUSDT) are explicitly tagged as tokenized crypto gold
      quoted in USDT, NOT conventional spot XAU/USD.
    """

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._base_url = settings.binance_usdm_rest_url.rstrip("/")
        self._timeout = settings.binance_http_timeout_seconds
        self._min_interval = 1.0 / max(settings.binance_rate_limit_rps, 0.5)
        self._max_klines = settings.binance_max_klines_per_request
        self._last_request_at = 0.0
        self._rate_lock = asyncio.Lock()
        self._external_client = client
        self._client: httpx.AsyncClient | None = client
        self._symbol_availability_cache: dict[str, bool] = {}

    @property
    def exchange_name(self) -> str:
        return "binance_usdm"

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                headers={
                    "Accept": "application/json",
                    "User-Agent": f"MarketMindAI/{self._settings.app_version}",
                },
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._external_client is None:
            await self._client.aclose()
            self._client = None

    async def _request(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        retries: int = 3,
    ) -> Any:
        client = self._get_client()
        last_error: Exception | None = None

        for attempt in range(1, retries + 1):
            async with self._rate_lock:
                elapsed = time.monotonic() - self._last_request_at
                if elapsed < self._min_interval:
                    await asyncio.sleep(self._min_interval - elapsed)
                self._last_request_at = time.monotonic()

            t0 = time.monotonic()
            try:
                response = await client.get(path, params=params)
                latency_ms = round((time.monotonic() - t0) * 1000, 2)

                if response.status_code in (418, 429):
                    wait_s = min(2.0 * attempt, 8.0)
                    logger.warning(
                        "Binance rate limit hit; backing off",
                        extra={
                            "exchange": self.exchange_name,
                            "endpoint": path,
                            "status_code": response.status_code,
                            "latency_ms": latency_ms,
                        },
                    )
                    await asyncio.sleep(wait_s)
                    continue

                response.raise_for_status()
                return response.json()
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt < retries:
                    await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                else:
                    break

        raise BinanceAPIError(
            f"Binance public REST request failed for {path} after {retries} attempts: {last_error}"
        )

    async def discover_symbols(
        self, requested: list[str] | None = None
    ) -> tuple[list[ProductSpec], list[str]]:
        """Discover listed perpetual contracts and return (listed_specs, unavailable_symbols)."""
        targets = [s.upper() for s in (requested or self._settings.binance_tracked_symbol_list)]
        payload = await self._request("/fapi/v1/exchangeInfo")
        raw_symbols = payload.get("symbols") or []
        by_symbol = {str(s.get("symbol", "")).upper(): s for s in raw_symbols}

        specs: list[ProductSpec] = []
        unavailable: list[str] = []

        for sym in targets:
            info = by_symbol.get(sym)
            if not info or info.get("status") != "TRADING" or info.get("contractType") != "PERPETUAL":
                self._symbol_availability_cache[sym] = False
                unavailable.append(sym)
                continue

            self._symbol_availability_cache[sym] = True
            filters = {f.get("filterType"): f for f in (info.get("filters") or [])}
            price_filter = filters.get("PRICE_FILTER") or {}
            tick_size = float(price_filter.get("tickSize") or 0.01)
            maint_margin_pct = float(info.get("maintMarginPercent") or 0.5)
            init_margin_pct = float(info.get("requiredMarginPercent") or 1.0)
            max_lev = round(100.0 / init_margin_pct, 2) if init_margin_pct > 0 else 1.0
            asset_class, warn_tag = _asset_classification(sym)

            specs.append(
                ProductSpec(
                    exchange=self.exchange_name,
                    exchange_product_id=0,  # Binance uses string symbol IDs
                    symbol=sym,
                    contract_type="perpetual_futures",
                    state="live",
                    description=(
                        f"Binance USD-M {sym} perpetual ({asset_class})"
                        + (f" [{warn_tag}]" if warn_tag else "")
                    ),
                    underlying_asset=info.get("baseAsset"),
                    quoting_asset=info.get("quoteAsset"),
                    settling_asset=info.get("marginAsset"),
                    contract_value=1.0,
                    tick_size=tick_size if tick_size > 0 else 0.01,
                    initial_margin_pct=init_margin_pct if init_margin_pct > 0 else 1.0,
                    maintenance_margin_pct=maint_margin_pct if maint_margin_pct >= 0 else 0.5,
                    max_leverage=max_lev,
                    taker_fee_rate=0.0005,
                    maker_fee_rate=0.0002,
                    funding_method="mark_price",
                    raw_metadata={
                        "instrument_id": f"{self.exchange_name}:{sym}",
                        "asset_classification": asset_class,
                        "warning_tag": warn_tag,
                        "pricePrecision": info.get("pricePrecision"),
                        "quantityPrecision": info.get("quantityPrecision"),
                        "onboardDate_ms": info.get("onboardDate"),
                        "base_url": self._base_url,
                    },
                )
            )

        return specs, unavailable

    async def get_products(
        self, symbols: list[str] | None = None, contract_type: str = "perpetual_futures"
    ) -> list[ProductSpec]:
        specs, _unavailable = await self.discover_symbols(symbols)
        return specs

    async def get_ticker_detail(self, symbol: str) -> BinanceTickerDetail:
        """Fetch Decimal-precision premiumIndex, bookTicker, and openInterest concurrently."""
        sym = symbol.upper()
        prem_task = self._request("/fapi/v1/premiumIndex", params={"symbol": sym})
        book_task = self._request("/fapi/v1/ticker/bookTicker", params={"symbol": sym})
        oi_task = self._request("/fapi/v1/openInterest", params={"symbol": sym})
        prem, book, oi = await asyncio.gather(prem_task, book_task, oi_task)

        mark_price = to_decimal(prem.get("markPrice"))
        index_price = to_decimal(prem.get("indexPrice"))
        funding_8h = to_decimal(prem.get("lastFundingRate"))
        funding_ann_pct = (
            (funding_8h * FUNDING_INTERVALS_PER_YEAR * HUNDRED)
            if funding_8h is not None
            else None
        )
        next_funding_utc = ms_to_utc(prem.get("nextFundingTime")) if prem.get("nextFundingTime") else None

        best_bid = to_decimal(book.get("bidPrice"))
        best_ask = to_decimal(book.get("askPrice"))
        bid_qty = to_decimal(book.get("bidQty"))
        ask_qty = to_decimal(book.get("askQty"))

        spread: Decimal | None = None
        spread_bps: Decimal | None = None
        last_mid: Decimal | None = None
        if best_bid is not None and best_ask is not None and best_ask >= best_bid:
            spread = best_ask - best_bid
            last_mid = (best_ask + best_bid) / Decimal("2")
            if last_mid > 0:
                spread_bps = (spread / last_mid) * BPS_MULT

        open_interest = to_decimal(oi.get("openInterest"))
        oi_notional = (
            (open_interest * mark_price)
            if open_interest is not None and mark_price is not None
            else None
        )

        # Use freshest exchange timestamp (bookTicker time preferred, fallback premiumIndex)
        ts_raw = book.get("time") or prem.get("time") or oi.get("time")
        asset_class, warn_tag = _asset_classification(sym)

        return BinanceTickerDetail(
            exchange=self.exchange_name,
            instrument_id=f"{self.exchange_name}:{sym}",
            symbol=sym,
            quote_asset="USDT",
            asset_classification=asset_class,
            warning_tag=warn_tag,
            last_price=last_mid if last_mid is not None else mark_price,
            mark_price=mark_price,
            index_price=index_price,
            best_bid=best_bid,
            best_ask=best_ask,
            bid_qty=bid_qty,
            ask_qty=ask_qty,
            spread=spread,
            spread_bps=spread_bps,
            funding_rate_8h=funding_8h,
            funding_rate_annualized_pct=funding_ann_pct,
            next_funding_time_utc=next_funding_utc,
            open_interest=open_interest,
            open_interest_notional_usdt=oi_notional,
            exchange_timestamp_utc=ms_to_utc(ts_raw),
        )

    async def get_ticker(self, symbol: str) -> TickerSnapshot:
        detail = await self.get_ticker_detail(symbol)
        basis = (
            (detail.mark_price - detail.index_price)
            if detail.mark_price is not None and detail.index_price is not None
            else None
        )
        basis_bps = (
            (basis / detail.index_price) * BPS_MULT
            if basis is not None and detail.index_price is not None and detail.index_price > 0
            else None
        )
        return TickerSnapshot(
            exchange=self.exchange_name,
            symbol=detail.symbol,
            last_price=float(detail.last_price) if detail.last_price is not None else None,
            mark_price=float(detail.mark_price) if detail.mark_price is not None else None,
            spot_price=float(detail.index_price) if detail.index_price is not None else None,
            index_price=float(detail.index_price) if detail.index_price is not None else None,
            best_bid=float(detail.best_bid) if detail.best_bid is not None else None,
            best_ask=float(detail.best_ask) if detail.best_ask is not None else None,
            bid_size=float(detail.bid_qty) if detail.bid_qty is not None else None,
            ask_size=float(detail.ask_qty) if detail.ask_qty is not None else None,
            spread=float(detail.spread) if detail.spread is not None else None,
            spread_bps=float(detail.spread_bps) if detail.spread_bps is not None else None,
            open_interest=float(detail.open_interest) if detail.open_interest is not None else None,
            open_interest_usd=(
                float(detail.open_interest_notional_usdt)
                if detail.open_interest_notional_usdt is not None
                else None
            ),
            funding_rate=float(detail.funding_rate_8h) if detail.funding_rate_8h is not None else None,
            basis=float(basis) if basis is not None else None,
            basis_bps=float(basis_bps) if basis_bps is not None else None,
            exchange_timestamp_utc=detail.exchange_timestamp_utc,
            source="binance_fapi_public_rest",
        )

    async def get_historical_candles(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
    ) -> list[Candle]:
        candles, _raw = await self.get_historical_candles_with_raw(symbol, timeframe, start, end)
        return candles

    async def get_historical_candles_with_raw(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
    ) -> tuple[list[Candle], list[dict[str, Any]]]:
        """Paginate Binance /fapi/v1/klines and explicitly convert Unix ms -> UTC."""
        sym = symbol.upper()
        tf = Timeframe(timeframe)
        start_utc = start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start.astimezone(timezone.utc)
        end_utc = end.replace(tzinfo=timezone.utc) if end.tzinfo is None else end.astimezone(timezone.utc)

        start_ms = int(start_utc.timestamp() * 1000)
        end_ms = int(end_utc.timestamp() * 1000)
        if end_ms <= start_ms:
            return [], []

        cursor_ms = start_ms
        step_ms = tf.seconds * 1000
        raw_rows: list[dict[str, Any]] = []
        candles: list[Candle] = []

        while cursor_ms < end_ms:
            params = {
                "symbol": sym,
                "interval": tf.value,
                "startTime": cursor_ms,
                "endTime": end_ms,
                "limit": self._max_klines,
            }
            batch = await self._request("/fapi/v1/klines", params=params)
            if not isinstance(batch, list) or not batch:
                break

            for row in batch:
                if not isinstance(row, list) or len(row) < 7:
                    continue
                open_time_ms = int(row[0])
                raw_rows.append(
                    {
                        "open_time_ms": open_time_ms,
                        "open": str(row[1]),
                        "high": str(row[2]),
                        "low": str(row[3]),
                        "close": str(row[4]),
                        "volume": str(row[5]),
                        "close_time_ms": int(row[6]),
                        "quote_volume": str(row[7]) if len(row) > 7 else None,
                        "trades": int(row[8]) if len(row) > 8 else None,
                    }
                )
                candles.append(
                    Candle(
                        exchange=self.exchange_name,
                        symbol=sym,
                        timeframe=tf.value,
                        timestamp_utc=ms_to_utc(open_time_ms),
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                        source="binance_fapi_klines",
                    )
                )

            last_open_ms = int(batch[-1][0])
            if len(batch) < self._max_klines or last_open_ms >= end_ms:
                break
            cursor_ms = last_open_ms + step_ms

        candles.sort(key=lambda c: c.timestamp_utc)
        return candles, raw_rows

    async def get_open_interest(self, symbol: str) -> float | None:
        detail = await self.get_ticker_detail(symbol)
        return float(detail.open_interest) if detail.open_interest is not None else None

    async def get_mark_price(self, symbol: str) -> float | None:
        detail = await self.get_ticker_detail(symbol)
        return float(detail.mark_price) if detail.mark_price is not None else None

    async def health_check(self) -> ExchangeHealth:
        t0 = time.monotonic()
        try:
            await self._request("/fapi/v1/time", retries=1)
            latency_ms = round((time.monotonic() - t0) * 1000, 2)
            return ExchangeHealth(
                exchange=self.exchange_name,
                environment="public_usdm",
                status=DataHealthState.HEALTHY,
                base_url=self._base_url,
                latency_ms=latency_ms,
                message="Binance USD-M public REST API reachable (read-only).",
            )
        except Exception as exc:
            latency_ms = round((time.monotonic() - t0) * 1000, 2)
            return ExchangeHealth(
                exchange=self.exchange_name,
                environment="public_usdm",
                status=DataHealthState.UNAVAILABLE,
                base_url=self._base_url,
                latency_ms=latency_ms,
                message=str(exc),
            )
