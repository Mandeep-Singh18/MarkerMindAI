from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.data_quality.validator import validate_candles
from app.schemas.market import Candle, ProductSpec, SyncResult, TickerSnapshot, Timeframe
from app.storage.models import (
    CandleRecord,
    DataQualityLogRecord,
    ProductRecord,
    TickerSnapshotRecord,
)
from app.storage.parquet_store import ParquetStore

logger = logging.getLogger(__name__)


class HistoricalCollector:
    """Orchestrates product discovery, historical candle sync, validation, and storage."""

    def __init__(
        self,
        settings: Settings,
        adapter: DeltaAdapter,
        session_factory: sessionmaker[Session],
        parquet_store: ParquetStore,
    ) -> None:
        self._settings = settings
        self._adapter = adapter
        self._session_factory = session_factory
        self._parquet_store = parquet_store

    async def sync_products(self, symbols: list[str] | None = None) -> list[ProductSpec]:
        target = symbols or self._settings.tracked_symbol_list
        products = await self._adapter.get_products(symbols=target)

        with self._session_factory() as session:
            for spec in products:
                existing = session.scalar(
                    select(ProductRecord).where(
                        ProductRecord.exchange == spec.exchange,
                        ProductRecord.symbol == spec.symbol,
                    )
                )
                if existing is None:
                    session.add(
                        ProductRecord(
                            exchange=spec.exchange,
                            exchange_product_id=spec.exchange_product_id,
                            symbol=spec.symbol,
                            contract_type=spec.contract_type,
                            state=spec.state,
                            description=spec.description,
                            underlying_asset=spec.underlying_asset,
                            quoting_asset=spec.quoting_asset,
                            settling_asset=spec.settling_asset,
                            contract_value=spec.contract_value,
                            tick_size=spec.tick_size,
                            initial_margin_pct=spec.initial_margin_pct,
                            maintenance_margin_pct=spec.maintenance_margin_pct,
                            max_leverage=spec.max_leverage,
                            max_leverage_notional=spec.max_leverage_notional,
                            taker_fee_rate=spec.taker_fee_rate,
                            maker_fee_rate=spec.maker_fee_rate,
                            funding_method=spec.funding_method,
                            position_size_limit=spec.position_size_limit,
                            impact_size=spec.impact_size,
                            raw_metadata=spec.raw_metadata,
                        )
                    )
                else:
                    existing.exchange_product_id = spec.exchange_product_id
                    existing.contract_type = spec.contract_type
                    existing.state = spec.state
                    existing.description = spec.description
                    existing.underlying_asset = spec.underlying_asset
                    existing.quoting_asset = spec.quoting_asset
                    existing.settling_asset = spec.settling_asset
                    existing.contract_value = spec.contract_value
                    existing.tick_size = spec.tick_size
                    existing.initial_margin_pct = spec.initial_margin_pct
                    existing.maintenance_margin_pct = spec.maintenance_margin_pct
                    existing.max_leverage = spec.max_leverage
                    existing.max_leverage_notional = spec.max_leverage_notional
                    existing.taker_fee_rate = spec.taker_fee_rate
                    existing.maker_fee_rate = spec.maker_fee_rate
                    existing.funding_method = spec.funding_method
                    existing.position_size_limit = spec.position_size_limit
                    existing.impact_size = spec.impact_size
                    existing.raw_metadata = spec.raw_metadata
                    existing.updated_at_utc = datetime.now(timezone.utc)
            session.commit()

        logger.info(
            "Synced %d products from %s",
            len(products),
            self._adapter.exchange_name,
            extra={"exchange": self._adapter.exchange_name, "count": len(products)},
        )
        return products

    async def capture_ticker(self, symbol: str) -> TickerSnapshot:
        ticker = await self._adapter.get_ticker(symbol)
        with self._session_factory() as session:
            session.add(
                TickerSnapshotRecord(
                    exchange=ticker.exchange,
                    symbol=ticker.symbol,
                    last_price=ticker.last_price,
                    mark_price=ticker.mark_price,
                    spot_price=ticker.spot_price,
                    best_bid=ticker.best_bid,
                    best_ask=ticker.best_ask,
                    spread=ticker.spread,
                    spread_bps=ticker.spread_bps,
                    volume_24h=ticker.volume_24h,
                    turnover_usd_24h=ticker.turnover_usd_24h,
                    open_interest=ticker.open_interest,
                    open_interest_usd=ticker.open_interest_usd,
                    funding_rate=ticker.funding_rate,
                    basis=ticker.basis,
                    basis_bps=ticker.basis_bps,
                    exchange_timestamp_utc=ticker.exchange_timestamp_utc,
                    ingested_at_utc=ticker.ingested_at_utc,
                    source=ticker.source,
                )
            )
            session.commit()
        return ticker

    def _get_latest_candle_ts(self, exchange: str, symbol: str, timeframe: str) -> datetime | None:
        with self._session_factory() as session:
            stmt = (
                select(CandleRecord.timestamp_utc)
                .where(
                    CandleRecord.exchange == exchange,
                    CandleRecord.symbol == symbol.upper(),
                    CandleRecord.timeframe == timeframe,
                )
                .order_by(CandleRecord.timestamp_utc.desc())
                .limit(1)
            )
            ts = session.scalar(stmt)
            if ts is None:
                return None
            return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)

    async def sync_candles(
        self,
        symbol: str,
        timeframe: str,
        lookback_candles: int = 200,
        incremental: bool = True,
    ) -> SyncResult:
        started_at = datetime.now(timezone.utc)
        tf = Timeframe(timeframe)
        sym = symbol.upper()
        end = started_at

        latest_ts = self._get_latest_candle_ts(self._adapter.exchange_name, sym, tf.value) if incremental else None
        if latest_ts is not None:
            # Overlap by 2 bars so the currently forming candle updates cleanly.
            start = latest_ts - timedelta(seconds=tf.seconds * 2)
        else:
            start = end - timedelta(seconds=tf.seconds * lookback_candles)

        raw_candles, raw_rows = await self._adapter.get_historical_candles_with_raw(
            symbol=sym,
            timeframe=tf.value,
            start=start,
            end=end,
        )

        raw_parquet_path = self._parquet_store.save_raw_candles(
            self._adapter.exchange_name, sym, tf.value, raw_rows
        )
        self._parquet_store.save_raw_json(
            exchange=self._adapter.exchange_name,
            symbol=sym,
            timeframe=tf.value,
            raw_rows=raw_rows,
            source_env=self._settings.delta_environment,
            endpoint="/v2/history/candles",
        )

        valid_candles, report = validate_candles(
            candles=raw_candles,
            exchange=self._adapter.exchange_name,
            symbol=sym,
            timeframe=tf.value,
            now_utc=end,
        )

        inserted, updated = self._upsert_candles(valid_candles)
        processed_parquet_path = self._parquet_store.save_processed_candles(
            self._adapter.exchange_name, sym, tf.value, valid_candles
        )

        with self._session_factory() as session:
            session.add(
                DataQualityLogRecord(
                    exchange=report.exchange,
                    symbol=report.symbol,
                    timeframe=report.timeframe,
                    total_input=report.total_input,
                    valid_count=report.valid_count,
                    rejected_count=report.rejected_count,
                    duplicate_count=report.duplicate_count,
                    missing_candle_count=report.missing_candle_count,
                    is_valid=report.is_valid,
                    is_stale=report.is_stale,
                    staleness_seconds=report.staleness_seconds,
                    errors=report.errors,
                    first_timestamp_utc=report.first_timestamp_utc,
                    last_timestamp_utc=report.last_timestamp_utc,
                    checked_at_utc=report.checked_at_utc,
                )
            )
            session.commit()

        completed_at = datetime.now(timezone.utc)
        logger.info(
            "Synced %s %s: fetched=%d valid=%d inserted=%d updated=%d missing=%d",
            sym,
            tf.value,
            len(raw_candles),
            len(valid_candles),
            inserted,
            updated,
            report.missing_candle_count,
            extra={
                "exchange": self._adapter.exchange_name,
                "symbol": sym,
                "timeframe": tf.value,
                "count": len(valid_candles),
            },
        )
        return SyncResult(
            exchange=self._adapter.exchange_name,
            symbol=sym,
            timeframe=tf.value,
            fetched_count=len(raw_candles),
            inserted_count=inserted,
            updated_count=updated,
            raw_parquet_path=raw_parquet_path,
            processed_parquet_path=processed_parquet_path,
            validation=report,
            started_at_utc=started_at,
            completed_at_utc=completed_at,
        )

    def _upsert_candles(self, candles: list[Candle]) -> tuple[int, int]:
        if not candles:
            return 0, 0

        exchange = candles[0].exchange
        symbol = candles[0].symbol
        timeframe = candles[0].timeframe
        timestamps = [c.timestamp_utc for c in candles]

        inserted = 0
        updated = 0
        with self._session_factory() as session:
            existing_rows = session.scalars(
                select(CandleRecord).where(
                    CandleRecord.exchange == exchange,
                    CandleRecord.symbol == symbol,
                    CandleRecord.timeframe == timeframe,
                    CandleRecord.timestamp_utc.in_(timestamps),
                )
            ).all()
            by_ts = {
                (
                    r.timestamp_utc.replace(tzinfo=timezone.utc)
                    if r.timestamp_utc.tzinfo is None
                    else r.timestamp_utc.astimezone(timezone.utc)
                ): r
                for r in existing_rows
            }

            for c in candles:
                existing = by_ts.get(c.timestamp_utc)
                if existing is None:
                    session.add(
                        CandleRecord(
                            exchange=c.exchange,
                            symbol=c.symbol,
                            timeframe=c.timeframe,
                            timestamp_utc=c.timestamp_utc,
                            open=c.open,
                            high=c.high,
                            low=c.low,
                            close=c.close,
                            volume=c.volume,
                            source=c.source,
                        )
                    )
                    inserted += 1
                else:
                    if (
                        existing.open != c.open
                        or existing.high != c.high
                        or existing.low != c.low
                        or existing.close != c.close
                        or existing.volume != c.volume
                    ):
                        existing.open = c.open
                        existing.high = c.high
                        existing.low = c.low
                        existing.close = c.close
                        existing.volume = c.volume
                        existing.source = c.source
                        existing.ingested_at_utc = datetime.now(timezone.utc)
                        updated += 1
            session.commit()

        return inserted, updated
