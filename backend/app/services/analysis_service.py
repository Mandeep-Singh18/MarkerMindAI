from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from app.analysis.features import (
    FUNDING_INTERVAL_HOURS,
    compute_features,
    feature_row_to_dict,
)
from app.analysis.regime import MarketRegime, classify_regime_at_row
from app.core.config import Settings
from app.schemas.market import Timeframe
from app.services.live_monitor import DeltaLiveMonitor


class AnalysisService:
    """Computes strictly causal technical features & deterministic market regimes on Delta India data."""

    def __init__(
        self,
        settings: Settings,
        live_monitor: DeltaLiveMonitor | None = None,
    ) -> None:
        self._settings = settings
        self._live_monitor = live_monitor
        self._processed_dir = settings.parquet_root / "processed" / "delta_india"

    def _load_delta_parquet(self, symbol: str, timeframe: str) -> pd.DataFrame:
        pq: Path = self._processed_dir / symbol.upper() / f"{timeframe}.parquet"
        if not pq.exists():
            return pd.DataFrame()
        df = pd.read_parquet(pq)
        if df.empty:
            return df
        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        return df.sort_values("timestamp_utc").reset_index(drop=True)

    async def _derivatives_context(self, symbol: str) -> dict[str, Any]:
        sym = symbol.upper()
        ctx: dict[str, Any] = {
            "funding_interval_hours": FUNDING_INTERVAL_HOURS.get(sym),
            "mark_index_basis_bps": None,
            "funding_rate_pct_raw": None,
            "funding_rate_8h_fraction": None,
        }
        if self._live_monitor is None:
            return ctx
        snap = await self._live_monitor.get_snapshot()
        st = snap.instruments.get(sym)
        if st is not None:
            ctx["mark_index_basis_bps"] = (
                str(st.mark_index_basis_bps) if st.mark_index_basis_bps is not None else None
            )
            ctx["funding_rate_pct_raw"] = (
                str(st.funding_rate_pct_raw) if st.funding_rate_pct_raw is not None else None
            )
            ctx["funding_rate_8h_fraction"] = (
                str(st.funding_rate_8h_fraction) if st.funding_rate_8h_fraction is not None else None
            )
        return ctx

    def get_features(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 100,
    ) -> dict[str, Any]:
        sym = symbol.upper()
        tf = Timeframe(timeframe)
        raw_df = self._load_delta_parquet(sym, tf.value)
        if raw_df.empty:
            return {
                "exchange": "delta_india",
                "symbol": sym,
                "timeframe": tf.value,
                "bar_count": 0,
                "experimental": tf == Timeframe.M1,
                "rows": [],
                "message": f"No Delta India Parquet data available for {sym} {tf.value}.",
            }

        feat_df = compute_features(raw_df)
        tail = feat_df.tail(limit)
        rows = [feature_row_to_dict(row, sym) for _, row in tail.iterrows()]
        return {
            "exchange": "delta_india",
            "symbol": sym,
            "timeframe": tf.value,
            "bar_count": len(feat_df),
            "returned_count": len(rows),
            "experimental": tf == Timeframe.M1,
            "no_look_ahead_guarantee": True,
            "rows": rows,
        }

    async def get_regime(
        self,
        symbol: str,
        timeframe: str = "1h",
    ) -> dict[str, Any]:
        sym = symbol.upper()
        tf = Timeframe(timeframe)
        now = datetime.now(timezone.utc)
        raw_df = self._load_delta_parquet(sym, tf.value)
        deriv = await self._derivatives_context(sym)

        if raw_df.empty:
            return {
                "exchange": "delta_india",
                "symbol": sym,
                "timeframe": tf.value,
                "bar_count": 0,
                "experimental": tf == Timeframe.M1,
                "regime": MarketRegime.INSUFFICIENT_DATA.value,
                "confidence": 0.0,
                "evidence": [f"No Delta India data found for {sym} {tf.value}."],
                "opposing_evidence": [],
                "ema_alignment": "INSUFFICIENT",
                "latest_features": None,
                "derivatives": deriv,
                "checked_at_utc": now.isoformat(),
            }

        # Use completed bars cleanly; check staleness relative to timeframe * 4
        feat_df = compute_features(raw_df)
        latest_row = feat_df.iloc[-1]
        latest_ts = latest_row["timestamp_utc"].to_pydatetime().astimezone(timezone.utc)
        lag_seconds = max(0.0, (now - latest_ts).total_seconds())
        feed_stale = lag_seconds > (tf.seconds * 4)

        result = classify_regime_at_row(
            latest_row,
            bar_count=len(feat_df),
            feed_stale=feed_stale,
            feed_invalid=False,
        )
        return {
            "exchange": "delta_india",
            "symbol": sym,
            "timeframe": tf.value,
            "bar_count": len(feat_df),
            "experimental": tf == Timeframe.M1,
            "latest_candle_utc": latest_ts.isoformat(),
            "lag_seconds": round(lag_seconds, 2),
            "feed_stale": feed_stale,
            "no_look_ahead_guarantee": True,
            **result,
            "latest_features": feature_row_to_dict(latest_row, sym),
            "derivatives": deriv,
            "checked_at_utc": now.isoformat(),
        }

    async def get_overview(
        self,
        timeframes: list[str] | None = None,
    ) -> dict[str, Any]:
        tfs = timeframes or ["15m", "1h", "4h", "1d"]
        symbols = self._settings.tracked_symbol_list
        overview: dict[str, list[dict[str, Any]]] = {}
        for sym in symbols:
            entries: list[dict[str, Any]] = []
            for tf in tfs:
                entries.append(await self.get_regime(sym, tf))
            overview[sym] = entries

        return {
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "exchange": "delta_india",
            "timeframes": tfs,
            "no_look_ahead_guarantee": True,
            "instruments": overview,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        }
