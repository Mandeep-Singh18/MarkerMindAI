from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.schemas.market import (
    Candle,
    DataHealthState,
    ProductSpec,
    TickerSnapshot,
)
from app.storage.models import (
    CandleRecord,
    DataQualityLogRecord,
    ProductRecord,
    TickerSnapshotRecord,
)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


class MarketService:
    """Read/query service combining stored market data and live exchange health checks."""

    def __init__(
        self,
        settings: Settings,
        adapter: DeltaAdapter,
        session_factory: sessionmaker[Session],
    ) -> None:
        self._settings = settings
        self._adapter = adapter
        self._session_factory = session_factory

    def list_products(self) -> list[dict[str, Any]]:
        scenarios = self._settings.leverage_scenario_list
        with self._session_factory() as session:
            rows = session.scalars(
                select(ProductRecord).order_by(ProductRecord.symbol.asc())
            ).all()
            results: list[dict[str, Any]] = []
            for r in rows:
                spec = ProductSpec(
                    exchange=r.exchange,
                    exchange_product_id=r.exchange_product_id,
                    symbol=r.symbol,
                    contract_type=r.contract_type,
                    state=r.state,
                    description=r.description,
                    underlying_asset=r.underlying_asset,
                    quoting_asset=r.quoting_asset,
                    settling_asset=r.settling_asset,
                    contract_value=r.contract_value,
                    tick_size=r.tick_size,
                    initial_margin_pct=r.initial_margin_pct,
                    maintenance_margin_pct=r.maintenance_margin_pct,
                    max_leverage=r.max_leverage,
                    max_leverage_notional=r.max_leverage_notional,
                    taker_fee_rate=r.taker_fee_rate,
                    maker_fee_rate=r.maker_fee_rate,
                    funding_method=r.funding_method,
                    position_size_limit=r.position_size_limit,
                    impact_size=r.impact_size,
                    raw_metadata=r.raw_metadata or {},
                    fetched_at_utc=_as_utc(r.updated_at_utc) or datetime.now(timezone.utc),
                )
                item = spec.model_dump(mode="json")
                item["supported_leverage_scenarios"] = spec.supported_leverage_scenarios(scenarios)
                item["default_paper_leverage"] = self._settings.default_paper_leverage
                results.append(item)
            return results

    def get_candles(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 200,
    ) -> list[Candle]:
        sym = symbol.upper()
        with self._session_factory() as session:
            rows = session.scalars(
                select(CandleRecord)
                .where(
                    CandleRecord.symbol == sym,
                    CandleRecord.timeframe == timeframe,
                )
                .order_by(CandleRecord.timestamp_utc.desc())
                .limit(limit)
            ).all()
        rows = list(reversed(rows))
        return [
            Candle(
                exchange=r.exchange,
                symbol=r.symbol,
                timeframe=r.timeframe,
                timestamp_utc=_as_utc(r.timestamp_utc) or datetime.now(timezone.utc),
                open=r.open,
                high=r.high,
                low=r.low,
                close=r.close,
                volume=r.volume,
                source=r.source,
            )
            for r in rows
        ]

    def get_latest_ticker_from_db(self, symbol: str) -> TickerSnapshot | None:
        sym = symbol.upper()
        with self._session_factory() as session:
            r = session.scalar(
                select(TickerSnapshotRecord)
                .where(TickerSnapshotRecord.symbol == sym)
                .order_by(TickerSnapshotRecord.exchange_timestamp_utc.desc())
                .limit(1)
            )
            if r is None:
                return None
            return TickerSnapshot(
                exchange=r.exchange,
                symbol=r.symbol,
                last_price=r.last_price,
                mark_price=r.mark_price,
                spot_price=r.spot_price,
                index_price=r.spot_price,
                best_bid=r.best_bid,
                best_ask=r.best_ask,
                spread=r.spread,
                spread_bps=r.spread_bps,
                volume_24h=r.volume_24h,
                turnover_usd_24h=r.turnover_usd_24h,
                open_interest=r.open_interest,
                open_interest_usd=r.open_interest_usd,
                funding_rate=r.funding_rate,
                basis=r.basis,
                basis_bps=r.basis_bps,
                exchange_timestamp_utc=_as_utc(r.exchange_timestamp_utc) or datetime.now(timezone.utc),
                ingested_at_utc=_as_utc(r.ingested_at_utc) or datetime.now(timezone.utc),
                source=r.source,
            )

    async def get_data_health(self) -> dict[str, Any]:
        exchange_health = await self._adapter.health_check()
        now = datetime.now(timezone.utc)
        datasets: list[dict[str, Any]] = []

        with self._session_factory() as session:
            grouped = session.execute(
                select(
                    CandleRecord.exchange,
                    CandleRecord.symbol,
                    CandleRecord.timeframe,
                    func.count(CandleRecord.id).label("candle_count"),
                    func.min(CandleRecord.timestamp_utc).label("first_ts"),
                    func.max(CandleRecord.timestamp_utc).label("last_ts"),
                )
                .group_by(CandleRecord.exchange, CandleRecord.symbol, CandleRecord.timeframe)
                .order_by(CandleRecord.symbol.asc(), CandleRecord.timeframe.asc())
            ).all()

            for row in grouped:
                last_ts = _as_utc(row.last_ts)
                staleness = round(max(0.0, (now - last_ts).total_seconds()), 2) if last_ts else None
                dq = session.scalar(
                    select(DataQualityLogRecord)
                    .where(
                        DataQualityLogRecord.exchange == row.exchange,
                        DataQualityLogRecord.symbol == row.symbol,
                        DataQualityLogRecord.timeframe == row.timeframe,
                    )
                    .order_by(DataQualityLogRecord.checked_at_utc.desc())
                    .limit(1)
                )
                datasets.append(
                    {
                        "exchange": row.exchange,
                        "symbol": row.symbol,
                        "timeframe": row.timeframe,
                        "candle_count": row.candle_count,
                        "first_timestamp_utc": _as_utc(row.first_ts).isoformat() if row.first_ts else None,
                        "last_timestamp_utc": last_ts.isoformat() if last_ts else None,
                        "staleness_seconds": staleness,
                        "last_validation_valid": dq.is_valid if dq else None,
                        "last_validation_missing": dq.missing_candle_count if dq else None,
                        "last_validation_rejected": dq.rejected_count if dq else None,
                        "last_validation_duplicates": dq.duplicate_count if dq else None,
                    }
                )

            product_count = session.scalar(select(func.count(ProductRecord.id))) or 0

        overall = exchange_health.status
        if overall == DataHealthState.HEALTHY and not datasets:
            overall = DataHealthState.DEGRADED

        return {
            "status": overall.value,
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "exchange": exchange_health.model_dump(mode="json"),
            "products_cached": product_count,
            "tracked_symbols": self._settings.tracked_symbol_list,
            "supported_timeframes": self._settings.supported_timeframe_list,
            "active_timeframes": self._settings.active_timeframe_list,
            "datasets": datasets,
            "checked_at_utc": now.isoformat(),
        }
