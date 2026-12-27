from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.binance import BinanceAdapter, BinanceAPIError, to_decimal
from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.data_quality.validator import validate_candles
from app.schemas.benchmark import (
    CRYPTO_GOLD_USDT_WARNING,
    PairBenchmarkSnapshot,
    SpreadSeriesPoint,
    SpreadSeriesResponse,
)
from app.schemas.market import Candle, DataHealthState, Timeframe
from app.storage.models import CandleRecord

logger = logging.getLogger(__name__)

BPS_MULT = Decimal("10000")
HUNDRED = Decimal("100")
FUNDING_INTERVALS_PER_YEAR = Decimal("1095")  # 8h interval -> 3/day * 365
ZERO = Decimal("0")

GOLD_NOTE = (
    "Binance XAUTUSDT and PAXGUSDT are tokenized crypto gold quoted in USDT — NOT "
    "conventional spot XAU/USD. Spread/basis reflects exchange liquidity plus USDT/USD "
    "basis and does NOT remove stablecoin depeg risk."
)

BTC_NOTE = (
    "Delta BTCUSD (quoted/settled in USD) vs Binance BTCUSDT (quoted/settled in USDT). "
    "Basis reflects exchange liquidity, funding divergence, and USDT/USD premium/discount."
)


def _q(val: Decimal | None, places: str = "0.0001") -> Decimal | None:
    if val is None:
        return None
    return val.quantize(Decimal(places), rounding=ROUND_HALF_UP)


def compute_basis_decimal(
    delta_price: Decimal | None,
    binance_price: Decimal | None,
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """Compute (diff, basis_pct, basis_bps) using exact Decimal arithmetic.

    diff = delta_price - binance_price
    basis_pct = (diff / binance_price) * 100
    basis_bps = (diff / binance_price) * 10000
    """
    if delta_price is None or binance_price is None or binance_price <= ZERO:
        return None, None, None
    diff = delta_price - binance_price
    ratio = diff / binance_price
    return _q(diff, "0.000001"), _q(ratio * HUNDRED, "0.0001"), _q(ratio * BPS_MULT, "0.01")


def compute_funding_comparison_decimal(
    delta_funding_pct_units: Decimal | None,
    binance_funding_8h: Decimal | None,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
    """Return (delta_8h_fraction, delta_ann_pct, diff_8h_fraction, diff_ann_pct).

    CRITICAL UNIT NORMALIZATION (verified live against Delta & Binance APIs):
    - Delta Exchange India /v2/tickers/{symbol} returns `funding_rate` in PERCENT units
      (e.g. "0.005" means 0.005% per 8h == 0.00005000 decimal fraction).
    - Binance USD-M /fapi/v1/premiumIndex returns `lastFundingRate` as a DECIMAL fraction
      (e.g. "0.00005000" means 0.005% per 8h).
    """
    delta_8h_frac = (
        (delta_funding_pct_units / HUNDRED)
        if delta_funding_pct_units is not None
        else None
    )
    delta_ann = (
        _q(delta_8h_frac * FUNDING_INTERVALS_PER_YEAR * HUNDRED, "0.0001")
        if delta_8h_frac is not None
        else None
    )
    binance_ann = (
        _q(binance_funding_8h * FUNDING_INTERVALS_PER_YEAR * HUNDRED, "0.0001")
        if binance_funding_8h is not None
        else None
    )
    diff_8h = (
        _q(delta_8h_frac - binance_funding_8h, "0.00000001")
        if delta_8h_frac is not None and binance_funding_8h is not None
        else None
    )
    diff_ann = (
        _q(delta_ann - binance_ann, "0.0001")
        if delta_ann is not None and binance_ann is not None
        else None
    )
    return _q(delta_8h_frac, "0.00000001"), delta_ann, diff_8h, diff_ann


def _pearson_corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(ys) < 2 or len(xs) != len(ys):
        return None
    x_arr = np.asarray(xs, dtype=float)
    y_arr = np.asarray(ys, dtype=float)
    if np.std(x_arr) == 0 or np.std(y_arr) == 0:
        return None
    corr = float(np.corrcoef(x_arr, y_arr)[0, 1])
    return round(corr, 6) if np.isfinite(corr) else None


class BinanceParquetStore:
    """Strictly isolated Parquet storage under data/raw/binance/ and data/processed/binance/."""

    def __init__(self, root_dir: Path) -> None:
        self.raw_dir = root_dir / "raw" / "binance"
        self.processed_dir = root_dir / "processed" / "binance"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.processed_dir.mkdir(parents=True, exist_ok=True)

    def save_raw_klines(
        self, symbol: str, timeframe: str, raw_rows: list[dict[str, Any]]
    ) -> str | None:
        if not raw_rows:
            return None
        target_dir = self.raw_dir / symbol.upper() / timeframe
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_path = target_dir / f"klines_raw_{stamp}.parquet"
        df = pd.DataFrame(raw_rows)
        df["exchange"] = "binance_usdm"
        df["symbol"] = symbol.upper()
        df["timeframe"] = timeframe
        df["ingested_at_utc"] = datetime.now(timezone.utc).isoformat()
        df.to_parquet(out_path, index=False)
        return str(out_path)

    def save_processed_candles(
        self, symbol: str, timeframe: str, candles: list[Candle]
    ) -> str | None:
        if not candles:
            return None
        target_dir = self.processed_dir / symbol.upper()
        target_dir.mkdir(parents=True, exist_ok=True)
        out_path = target_dir / f"{timeframe}.parquet"

        new_df = pd.DataFrame(
            [
                {
                    "exchange": "binance_usdm",
                    "instrument_id": f"binance_usdm:{c.symbol}",
                    "symbol": c.symbol,
                    "timeframe": c.timeframe,
                    "timestamp_utc": pd.Timestamp(c.timestamp_utc).tz_convert("UTC"),
                    "open": c.open,
                    "high": c.high,
                    "low": c.low,
                    "close": c.close,
                    "volume": c.volume,
                    "source": c.source,
                }
                for c in candles
            ]
        )

        if out_path.exists():
            existing_df = pd.read_parquet(out_path)
            existing_df["timestamp_utc"] = pd.to_datetime(existing_df["timestamp_utc"], utc=True)
            combined = pd.concat([existing_df, new_df], ignore_index=True)
            combined = (
                combined.sort_values("timestamp_utc")
                .drop_duplicates(subset=["symbol", "timeframe", "timestamp_utc"], keep="last")
                .reset_index(drop=True)
            )
        else:
            combined = (
                new_df.sort_values("timestamp_utc")
                .drop_duplicates(subset=["symbol", "timeframe", "timestamp_utc"], keep="last")
                .reset_index(drop=True)
            )

        combined.to_parquet(out_path, index=False)
        return str(out_path)

    def load_processed_candles(
        self, symbol: str, timeframe: str, limit: int = 200
    ) -> dict[datetime, Decimal]:
        path = self.processed_dir / symbol.upper() / f"{timeframe}.parquet"
        if not path.exists():
            return {}
        df = pd.read_parquet(path)
        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        df = df.sort_values("timestamp_utc").tail(limit)
        result: dict[datetime, Decimal] = {}
        for row in df.itertuples(index=False):
            ts = row.timestamp_utc.to_pydatetime().astimezone(timezone.utc)
            val = to_decimal(row.close)
            if val is not None:
                result[ts] = val
        return result


class FeedBenchmarkService:
    """Benchmarks Delta India perpetuals against Binance USD-M public market data.

    Never mixes or merges OHLCV tables across exchanges.
    """

    def __init__(
        self,
        settings: Settings,
        delta_adapter: DeltaAdapter,
        binance_adapter: BinanceAdapter,
        session_factory: sessionmaker[Session],
    ) -> None:
        self._settings = settings
        self._delta = delta_adapter
        self._binance = binance_adapter
        self._session_factory = session_factory
        self._binance_store = BinanceParquetStore(settings.parquet_root)

    async def sync_binance_history(
        self,
        timeframes: list[str] | None = None,
        lookback_candles: int = 200,
    ) -> dict[str, Any]:
        """Download and validate Binance klines into isolated Binance Parquet storage."""
        tfs = timeframes or self._settings.active_timeframe_list
        specs, unavailable = await self._binance.discover_symbols(
            self._settings.binance_tracked_symbol_list
        )
        now = datetime.now(timezone.utc)
        results: list[dict[str, Any]] = []

        for spec in specs:
            for tf_str in tfs:
                tf = Timeframe(tf_str)
                start = now - timedelta(seconds=tf.seconds * lookback_candles)
                candles, raw_rows = await self._binance.get_historical_candles_with_raw(
                    symbol=spec.symbol,
                    timeframe=tf.value,
                    start=start,
                    end=now,
                )
                raw_path = self._binance_store.save_raw_klines(spec.symbol, tf.value, raw_rows)
                valid_candles, report = validate_candles(
                    candles=candles,
                    exchange=self._binance.exchange_name,
                    symbol=spec.symbol,
                    timeframe=tf.value,
                    now_utc=now,
                )
                proc_path = self._binance_store.save_processed_candles(
                    spec.symbol, tf.value, valid_candles
                )
                results.append(
                    {
                        "instrument_id": f"binance_usdm:{spec.symbol}",
                        "timeframe": tf.value,
                        "fetched": len(candles),
                        "valid": report.valid_count,
                        "rejected": report.rejected_count,
                        "duplicates": report.duplicate_count,
                        "missing": report.missing_candle_count,
                        "is_valid": report.is_valid,
                        "is_stale": report.is_stale,
                        "raw_parquet": raw_path,
                        "processed_parquet": proc_path,
                    }
                )

        return {
            "exchange": self._binance.exchange_name,
            "listed_symbols": [s.symbol for s in specs],
            "unavailable_symbols": unavailable,
            "results": results,
            "synced_at_utc": now.isoformat(),
        }

    def _load_delta_closes(
        self, symbol: str, timeframe: str, limit: int = 200
    ) -> dict[datetime, Decimal]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(CandleRecord)
                .where(
                    CandleRecord.exchange == "delta_india",
                    CandleRecord.symbol == symbol.upper(),
                    CandleRecord.timeframe == timeframe,
                )
                .order_by(CandleRecord.timestamp_utc.desc())
                .limit(limit)
            ).all()
        result: dict[datetime, Decimal] = {}
        for r in rows:
            ts = r.timestamp_utc
            ts = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
            val = to_decimal(r.close)
            if val is not None:
                result[ts] = val
        return result

    def _compute_overlap(
        self, delta_symbol: str, binance_symbol: str, timeframe: str, limit: int = 200
    ) -> tuple[list[SpreadSeriesPoint], float | None]:
        delta_map = self._load_delta_closes(delta_symbol, timeframe, limit)
        binance_map = self._binance_store.load_processed_candles(binance_symbol, timeframe, limit)
        common_ts = sorted(set(delta_map.keys()) & set(binance_map.keys()))

        points: list[SpreadSeriesPoint] = []
        xs: list[float] = []
        ys: list[float] = []
        for ts in common_ts[-limit:]:
            dc = delta_map[ts]
            bc = binance_map[ts]
            diff, pct, bps = compute_basis_decimal(dc, bc)
            if diff is None or pct is None or bps is None:
                continue
            points.append(
                SpreadSeriesPoint(
                    timestamp_utc=ts,
                    delta_close=dc,
                    binance_close=bc,
                    diff=diff,
                    basis_pct=pct,
                    basis_bps=bps,
                )
            )
            xs.append(float(dc))
            ys.append(float(bc))

        return points, _pearson_corr(xs, ys)

    async def _benchmark_pair(
        self,
        pair_group: str,
        delta_symbol: str,
        binance_symbol: str,
        is_gold: bool,
        listed_symbols: set[str],
        correlation_timeframe: str = "1h",
    ) -> PairBenchmarkSnapshot:
        primary_id = f"delta_india:{delta_symbol}"
        secondary_id = f"binance_usdm:{binance_symbol}"
        warnings = [CRYPTO_GOLD_USDT_WARNING] if is_gold else []
        note = GOLD_NOTE if is_gold else BTC_NOTE
        asset_class = "tokenized_crypto_gold_usdt" if is_gold else "crypto_perpetual"

        if binance_symbol not in listed_symbols:
            return PairBenchmarkSnapshot(
                pair_group=pair_group,
                primary_instrument_id=primary_id,
                secondary_instrument_id=secondary_id,
                available=False,
                unavailable_reason=f"{secondary_id} is not listed or not TRADING on Binance USD-M.",
                asset_classification=asset_class,
                warning_tags=warnings,
                note=note,
                flags=["SECONDARY_SYMBOL_UNAVAILABLE"],
            )

        now = datetime.now(timezone.utc)
        delta_ticker = await self._delta.get_ticker(delta_symbol)
        binance_ticker = await self._binance.get_ticker_detail(binance_symbol)

        delta_mark = to_decimal(delta_ticker.mark_price)
        delta_last = to_decimal(delta_ticker.last_price)
        delta_bid = to_decimal(delta_ticker.best_bid)
        delta_ask = to_decimal(delta_ticker.best_ask)
        delta_spread_bps = to_decimal(delta_ticker.spread_bps)
        delta_funding = to_decimal(delta_ticker.funding_rate)
        delta_oi = to_decimal(delta_ticker.open_interest)

        diff, basis_pct, basis_bps = compute_basis_decimal(delta_mark, binance_ticker.mark_price)
        d_f8, d_fann, f_diff_8h, f_diff_ann = compute_funding_comparison_decimal(
            delta_funding, binance_ticker.funding_rate_8h
        )

        oi_ratio = (
            _q(delta_oi / binance_ticker.open_interest, "0.000001")
            if delta_oi is not None
            and binance_ticker.open_interest is not None
            and binance_ticker.open_interest > ZERO
            else None
        )

        skew_s = Decimal(
            str(abs((delta_ticker.exchange_timestamp_utc - binance_ticker.exchange_timestamp_utc).total_seconds()))
        )
        skew_s = _q(skew_s, "0.001")
        skew_exceeds = skew_s is not None and skew_s > Decimal(str(self._settings.benchmark_max_skew_seconds))

        stale_limit = self._settings.benchmark_stale_seconds
        delta_stale = (now - delta_ticker.exchange_timestamp_utc).total_seconds() > stale_limit
        binance_stale = (now - binance_ticker.exchange_timestamp_utc).total_seconds() > stale_limit

        flags: list[str] = []
        if skew_exceeds:
            flags.append("TIMESTAMP_SKEW_GT_5S")
        if delta_stale:
            flags.append("DELTA_FEED_STALE")
        if binance_stale:
            flags.append("BINANCE_FEED_STALE")
        if is_gold:
            flags.append(CRYPTO_GOLD_USDT_WARNING)

        points, corr = self._compute_overlap(
            delta_symbol, binance_symbol, correlation_timeframe, limit=200
        )

        return PairBenchmarkSnapshot(
            pair_group=pair_group,
            primary_instrument_id=primary_id,
            secondary_instrument_id=secondary_id,
            available=True,
            asset_classification=asset_class,
            warning_tags=warnings,
            note=note,
            delta_mark_price=delta_mark,
            delta_last_price=delta_last,
            delta_best_bid=delta_bid,
            delta_best_ask=delta_ask,
            delta_spread_bps=_q(delta_spread_bps, "0.01"),
            binance_mark_price=binance_ticker.mark_price,
            binance_index_price=binance_ticker.index_price,
            binance_best_bid=binance_ticker.best_bid,
            binance_best_ask=binance_ticker.best_ask,
            binance_spread_bps=_q(binance_ticker.spread_bps, "0.01"),
            price_diff_usd_vs_usdt=diff,
            basis_pct=basis_pct,
            basis_bps=basis_bps,
            delta_funding_rate_8h=d_f8,
            delta_funding_annualized_pct=d_fann,
            binance_funding_rate_8h=_q(binance_ticker.funding_rate_8h, "0.00000001"),
            binance_funding_annualized_pct=_q(binance_ticker.funding_rate_annualized_pct, "0.0001"),
            funding_diff_8h=f_diff_8h,
            funding_diff_annualized_pct=f_diff_ann,
            delta_open_interest=delta_oi,
            binance_open_interest=binance_ticker.open_interest,
            open_interest_ratio_delta_to_binance=oi_ratio,
            overlapping_candle_count=len(points),
            close_price_correlation=corr,
            correlation_timeframe=correlation_timeframe,
            delta_timestamp_utc=delta_ticker.exchange_timestamp_utc,
            binance_timestamp_utc=binance_ticker.exchange_timestamp_utc,
            timestamp_skew_seconds=skew_s,
            skew_exceeds_threshold=skew_exceeds,
            delta_stale=delta_stale,
            binance_stale=binance_stale,
            flags=flags,
        )

    async def get_overview(self, correlation_timeframe: str = "1h") -> dict[str, Any]:
        specs, unavailable = await self._binance.discover_symbols(
            self._settings.binance_tracked_symbol_list
        )
        listed_set = {s.symbol for s in specs}

        pairs_config = [
            ("BTC", "BTCUSD", "BTCUSDT", False),
            ("GOLD", "XAUTUSD", "XAUTUSDT", True),
            ("GOLD", "XAUTUSD", "PAXGUSDT", True),
        ]

        comparisons: list[dict[str, Any]] = []
        for group, d_sym, b_sym, is_gold in pairs_config:
            snap = await self._benchmark_pair(
                pair_group=group,
                delta_symbol=d_sym,
                binance_symbol=b_sym,
                is_gold=is_gold,
                listed_symbols=listed_set,
                correlation_timeframe=correlation_timeframe,
            )
            comparisons.append(snap.model_dump(mode="json"))

        return {
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "data_separation_policy": "NEVER_MERGE_OHLCV_ACROSS_EXCHANGES",
            "gold_basis_warning": CRYPTO_GOLD_USDT_WARNING,
            "gold_basis_explanation": GOLD_NOTE,
            "binance_listed_symbols": sorted(listed_set),
            "binance_unavailable_symbols": unavailable,
            "comparisons": comparisons,
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    async def get_spread_series(
        self, pair: str = "BTC", timeframe: str = "1h", limit: int = 100
    ) -> SpreadSeriesResponse:
        tf = Timeframe(timeframe)
        pair_key = pair.upper()
        if pair_key in ("BTC", "BTCUSD", "BTCUSDT"):
            d_sym, b_sym, is_gold = "BTCUSD", "BTCUSDT", False
        elif pair_key in ("GOLD", "XAUT", "XAUTUSD", "XAUTUSDT"):
            d_sym, b_sym, is_gold = "XAUTUSD", "XAUTUSDT", True
        elif pair_key in ("PAXG", "PAXGUSDT"):
            d_sym, b_sym, is_gold = "XAUTUSD", "PAXGUSDT", True
        else:
            raise ValueError(f"Unsupported benchmark pair '{pair}'. Use BTC, XAUT, or PAXG.")

        points, corr = self._compute_overlap(d_sym, b_sym, tf.value, limit=limit)
        return SpreadSeriesResponse(
            pair=pair_key,
            timeframe=tf.value,
            primary_instrument_id=f"delta_india:{d_sym}",
            secondary_instrument_id=f"binance_usdm:{b_sym}",
            warning_tags=[CRYPTO_GOLD_USDT_WARNING] if is_gold else [],
            note=GOLD_NOTE if is_gold else BTC_NOTE,
            overlap_count=len(points),
            correlation=corr,
            points=points,
            metadata={
                "storage_delta": "sqlite:ohlcv_candles (delta_india only)",
                "storage_binance": f"parquet:data/processed/binance/{b_sym}/{tf.value}.parquet",
            },
        )

    async def get_health(self) -> dict[str, Any]:
        delta_h = await self._delta.health_check()
        binance_h = await self._binance.health_check()
        unavailable: list[str] = []
        listed: list[str] = []
        try:
            specs, unavailable = await self._binance.discover_symbols(
                self._settings.binance_tracked_symbol_list
            )
            listed = [s.symbol for s in specs]
        except BinanceAPIError as exc:
            logger.warning("Binance symbol discovery failed in health check: %s", exc)

        overall = DataHealthState.HEALTHY
        if delta_h.status != DataHealthState.HEALTHY or binance_h.status != DataHealthState.HEALTHY:
            overall = DataHealthState.DEGRADED
        if delta_h.status == DataHealthState.UNAVAILABLE and binance_h.status == DataHealthState.UNAVAILABLE:
            overall = DataHealthState.UNAVAILABLE

        return {
            "status": overall.value,
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "data_separation_policy": "NEVER_MERGE_OHLCV_ACROSS_EXCHANGES",
            "exchanges": {
                "delta_india": delta_h.model_dump(mode="json"),
                "binance_usdm": binance_h.model_dump(mode="json"),
            },
            "binance_listed_symbols": listed,
            "binance_unavailable_symbols": unavailable,
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        }
