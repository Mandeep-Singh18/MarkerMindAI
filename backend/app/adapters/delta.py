from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from app.adapters.base import ExchangeAdapter
from app.core.config import Settings
from app.schemas.market import (
    Candle,
    DataHealthState,
    ExchangeHealth,
    ProductSpec,
    TickerSnapshot,
    Timeframe,
)

logger = logging.getLogger(__name__)


class DeltaAPIError(RuntimeError):
    """Raised when Delta Exchange India API returns an invalid or failed response."""


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_exchange_timestamp(raw_ts: Any) -> datetime:
    """Delta ticker timestamps are Unix microseconds; candle times are Unix seconds."""
    if raw_ts is None:
        return datetime.now(timezone.utc)
    ts = float(raw_ts)
    if ts > 1e14:  # microseconds
        ts /= 1_000_000.0
    elif ts > 1e11:  # milliseconds
        ts /= 1_000.0
    return datetime.fromtimestamp(ts, tz=timezone.utc)


class DeltaAdapter(ExchangeAdapter):
    """Independent market-data adapter for Delta Exchange India (public REST API).

    Verified endpoints (live_public):
      - GET /v2/products?contract_types=perpetual_futures
      - GET /v2/tickers/{symbol}
      - GET /v2/history/candles?symbol=...&resolution=...&start=...&end=...
    Real order placement is intentionally NOT implemented in this adapter.
    """

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._base_url = settings.delta_rest_url
        self._environment = settings.delta_environment
        self._timeout = settings.delta_http_timeout_seconds
        self._min_interval = 1.0 / max(settings.delta_rate_limit_rps, 0.5)
        self._max_candles = settings.delta_max_candles_per_request
        self._last_request_at = 0.0
        self._rate_lock = asyncio.Lock()
        self._external_client = client
        self._client: httpx.AsyncClient | None = client

    @property
    def exchange_name(self) -> str:
        return "delta_india"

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
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        retries: int = 3,
    ) -> dict[str, Any]:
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
                response = await client.request(method, path, params=params)
                latency_ms = round((time.monotonic() - t0) * 1000, 2)

                if response.status_code == 429:
                    wait_s = min(2.0 * attempt, 8.0)
                    logger.warning(
                        "Delta API rate limit hit; backing off",
                        extra={
                            "exchange": self.exchange_name,
                            "endpoint": path,
                            "status_code": 429,
                            "latency_ms": latency_ms,
                        },
                    )
                    await asyncio.sleep(wait_s)
                    continue

                response.raise_for_status()
                payload = response.json()

                if not isinstance(payload, dict) or not payload.get("success", True):
                    raise DeltaAPIError(f"Delta API returned unsuccessful payload for {path}: {payload}")

                logger.debug(
                    "Delta API request succeeded",
                    extra={
                        "exchange": self.exchange_name,
                        "endpoint": path,
                        "status_code": response.status_code,
                        "latency_ms": latency_ms,
                    },
                )
                return payload
            except (httpx.HTTPError, ValueError, DeltaAPIError) as exc:
                last_error = exc
                if attempt < retries:
                    await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                else:
                    break

        raise DeltaAPIError(f"Delta API request failed for {path} after {retries} attempts: {last_error}")

    async def get_products(
        self,
        symbols: list[str] | None = None,
        contract_type: str = "perpetual_futures",
    ) -> list[ProductSpec]:
        params = {"contract_types": contract_type} if contract_type else None
        payload = await self._request("GET", "/v2/products", params=params)
        raw_items = payload.get("result") or []

        wanted = {s.upper() for s in symbols} if symbols else None
        products: list[ProductSpec] = []

        for item in raw_items:
            sym = str(item.get("symbol", "")).upper()
            if wanted is not None and sym not in wanted:
                continue
            spec = self._parse_product(item)
            if spec is not None:
                products.append(spec)

        return products

    def _parse_product(self, item: dict[str, Any]) -> ProductSpec | None:
        product_id = item.get("id")
        symbol = item.get("symbol")
        contract_value = _to_float(item.get("contract_value"))
        tick_size = _to_float(item.get("tick_size"))
        initial_margin = _to_float(item.get("initial_margin"))
        maintenance_margin = _to_float(item.get("maintenance_margin"))

        if (
            product_id is None
            or not symbol
            or not contract_value
            or not tick_size
            or not initial_margin
            or maintenance_margin is None
        ):
            logger.warning("Skipping incomplete Delta product payload: %s", symbol)
            return None

        default_leverage = _to_float(item.get("default_leverage"))
        max_leverage = (
            default_leverage
            if default_leverage and default_leverage > 0
            else round(100.0 / initial_margin, 4)
        )

        underlying = item.get("underlying_asset") or {}
        quoting = item.get("quoting_asset") or {}
        settling = item.get("settling_asset") or {}

        return ProductSpec(
            exchange=self.exchange_name,
            exchange_product_id=int(product_id),
            symbol=str(symbol).upper(),
            contract_type=str(item.get("contract_type", "")),
            state=str(item.get("state", "unknown")),
            description=item.get("description"),
            underlying_asset=underlying.get("symbol") if isinstance(underlying, dict) else None,
            quoting_asset=quoting.get("symbol") if isinstance(quoting, dict) else None,
            settling_asset=settling.get("symbol") if isinstance(settling, dict) else None,
            contract_value=contract_value,
            tick_size=tick_size,
            initial_margin_pct=initial_margin,
            maintenance_margin_pct=maintenance_margin,
            max_leverage=max_leverage,
            max_leverage_notional=_to_float(item.get("max_leverage_notional")),
            taker_fee_rate=_to_float(item.get("taker_commission_rate")) or 0.0,
            maker_fee_rate=_to_float(item.get("maker_commission_rate")) or 0.0,
            funding_method=item.get("funding_method"),
            position_size_limit=_to_float(item.get("position_size_limit")),
            impact_size=_to_float(item.get("impact_size")),
            raw_metadata={
                "default_leverage": item.get("default_leverage"),
                "environment": self._environment,
                "base_url": self._base_url,
            },
        )

    async def get_ticker(self, symbol: str) -> TickerSnapshot:
        sym = symbol.upper()
        payload = await self._request("GET", f"/v2/tickers/{sym}")
        data = payload.get("result")
        if not isinstance(data, dict) or not data.get("symbol"):
            raise DeltaAPIError(f"Invalid ticker payload for {sym}: {payload}")

        quotes = data.get("quotes") or {}
        best_bid = _to_float(quotes.get("best_bid"))
        best_ask = _to_float(quotes.get("best_ask"))
        mark_price = _to_float(data.get("mark_price"))
        spot_price = _to_float(data.get("spot_price"))

        spread = None
        spread_bps = None
        if best_bid is not None and best_ask is not None and best_ask >= best_bid:
            spread = round(best_ask - best_bid, 8)
            mid = (best_ask + best_bid) / 2.0
            if mid > 0:
                spread_bps = round((spread / mid) * 10_000, 4)

        basis = None
        basis_bps = None
        if mark_price is not None and spot_price is not None and spot_price > 0:
            basis = round(mark_price - spot_price, 8)
            basis_bps = round((basis / spot_price) * 10_000, 4)

        return TickerSnapshot(
            exchange=self.exchange_name,
            symbol=str(data["symbol"]).upper(),
            instrument_id=int(data["product_id"]) if data.get("product_id") is not None else None,
            last_price=_to_float(data.get("close")),
            mark_price=mark_price,
            spot_price=spot_price,
            index_price=spot_price,
            best_bid=best_bid,
            best_ask=best_ask,
            bid_size=_to_float(quotes.get("bid_size")),
            ask_size=_to_float(quotes.get("ask_size")),
            spread=spread,
            spread_bps=spread_bps,
            open_24h=_to_float(data.get("open")),
            high_24h=_to_float(data.get("high")),
            low_24h=_to_float(data.get("low")),
            volume_24h=_to_float(data.get("volume")),
            turnover_usd_24h=_to_float(data.get("turnover_usd")),
            open_interest=_to_float(data.get("oi")),
            open_interest_usd=_to_float(data.get("oi_value_usd")),
            funding_rate=_to_float(data.get("funding_rate")),
            basis=basis,
            basis_bps=basis_bps,
            exchange_timestamp_utc=_parse_exchange_timestamp(data.get("timestamp")),
            source="delta_rest_ticker",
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
        """Paginate Delta /v2/history/candles and return (normalized_candles, raw_rows)."""
        sym = symbol.upper()
        tf = Timeframe(timeframe)
        start_utc = start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start.astimezone(timezone.utc)
        end_utc = end.replace(tzinfo=timezone.utc) if end.tzinfo is None else end.astimezone(timezone.utc)

        start_s = int(start_utc.timestamp())
        end_s = int(end_utc.timestamp())
        if end_s <= start_s:
            return [], []

        window_seconds = tf.seconds * max(self._max_candles - 10, 100)
        cursor = start_s
        raw_rows: list[dict[str, Any]] = []
        candles: list[Candle] = []

        while cursor < end_s:
            chunk_end = min(cursor + window_seconds, end_s)
            params = {
                "symbol": sym,
                "resolution": tf.value,
                "start": cursor,
                "end": chunk_end,
            }
            payload = await self._request("GET", "/v2/history/candles", params=params)
            batch = payload.get("result") or []

            for row in batch:
                if not isinstance(row, dict) or "time" not in row:
                    continue
                raw_rows.append(row)
                o = _to_float(row.get("open"))
                h = _to_float(row.get("high"))
                lo = _to_float(row.get("low"))
                c = _to_float(row.get("close"))
                v = _to_float(row.get("volume"))
                if None in (o, h, lo, c, v):
                    continue
                candles.append(
                    Candle(
                        exchange=self.exchange_name,
                        symbol=sym,
                        timeframe=tf.value,
                        timestamp_utc=_parse_exchange_timestamp(row["time"]),
                        open=o,  # type: ignore[arg-type]
                        high=h,  # type: ignore[arg-type]
                        low=lo,  # type: ignore[arg-type]
                        close=c,  # type: ignore[arg-type]
                        volume=v,  # type: ignore[arg-type]
                        source="delta_rest_history_candles",
                    )
                )

            # Overlap chunk boundary by 0s (reuse chunk_end) so mid-bar boundaries never skip a candle.
            # Validator deduplicates any overlapping bar timestamp cleanly.
            if chunk_end >= end_s:
                break
            cursor = chunk_end

        # Delta returns newest first; sort ascending by UTC timestamp.
        candles.sort(key=lambda item: item.timestamp_utc)
        return candles, raw_rows

    async def get_open_interest(self, symbol: str) -> float | None:
        ticker = await self.get_ticker(symbol)
        return ticker.open_interest

    async def get_mark_price(self, symbol: str) -> float | None:
        ticker = await self.get_ticker(symbol)
        return ticker.mark_price

    async def health_check(self) -> ExchangeHealth:
        t0 = time.monotonic()
        try:
            await self._request("GET", "/v2/products", params={"contract_types": "perpetual_futures"}, retries=1)
            latency_ms = round((time.monotonic() - t0) * 1000, 2)
            return ExchangeHealth(
                exchange=self.exchange_name,
                environment=self._environment,
                status=DataHealthState.HEALTHY,
                base_url=self._base_url,
                latency_ms=latency_ms,
                message="Delta Exchange India public REST API reachable.",
            )
        except Exception as exc:
            latency_ms = round((time.monotonic() - t0) * 1000, 2)
            return ExchangeHealth(
                exchange=self.exchange_name,
                environment=self._environment,
                status=DataHealthState.UNAVAILABLE,
                base_url=self._base_url,
                latency_ms=latency_ms,
                message=str(exc),
            )
