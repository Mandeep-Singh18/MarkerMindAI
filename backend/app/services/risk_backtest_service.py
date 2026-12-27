from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.backtest.engine import BacktestEngine
from app.core.config import Settings
from app.risk.margin_calculator import CONTRACT_FUNDING_INTERVAL_HOURS, ContractSpecDecimal
from app.risk.risk_gate import PortfolioState, RiskGate, RiskPolicy
from app.storage.models import (
    BacktestRunRecord,
    ProductRecord,
    RiskRejectionJournalRecord,
)
from app.strategies.range_mean_reversion import RangeMeanReversionStrategy
from app.strategies.router import StrategyRouter
from app.strategies.trend_pullback import TrendPullbackStrategy
from app.strategies.volatility_breakout import VolatilityBreakoutStrategy

HTF_MAP: dict[str, str] = {
    "15m": "4h",
    "1h": "4h",
    "4h": "1d",
}

STRATEGY_REGISTRY = {
    "trend_pullback": TrendPullbackStrategy,
    "range_mean_reversion": RangeMeanReversionStrategy,
    "volatility_breakout": VolatilityBreakoutStrategy,
}


def default_fallback_spec(symbol: str) -> ContractSpecDecimal:
    sym = symbol.upper()
    if sym == "XAUTUSD":
        return ContractSpecDecimal(
            symbol="XAUTUSD",
            exchange_product_id=131253,
            contract_value=Decimal("0.001"),
            tick_size=Decimal("0.01"),
            max_leverage=Decimal("100"),
            base_maintenance_margin_pct=Decimal("0.50"),
            max_leverage_notional_usd=Decimal("50000"),
            taker_fee_rate=Decimal("0.0001"),
            maker_fee_rate=Decimal("0.0001"),
            funding_interval_hours=4,
        )
    return ContractSpecDecimal(
        symbol="BTCUSD",
        exchange_product_id=27,
        contract_value=Decimal("0.001"),
        tick_size=Decimal("0.5"),
        max_leverage=Decimal("200"),
        base_maintenance_margin_pct=Decimal("0.25"),
        max_leverage_notional_usd=Decimal("100000"),
        taker_fee_rate=Decimal("0.0005"),
        maker_fee_rate=Decimal("0.0002"),
        funding_interval_hours=8,
    )


class RiskBacktestService:
    """Orchestrates independent RiskGate evaluations, journal persistence, and backtests."""

    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._processed_dir = settings.parquet_root / "processed" / "delta_india"
        self.policy = RiskPolicy(
            risk_per_trade_pct=Decimal(str(settings.risk_per_trade_pct)),
            max_combined_open_risk_pct=Decimal(str(settings.max_combined_open_risk_pct)),
            max_daily_loss_pct=Decimal(str(settings.max_daily_loss_pct)),
            max_concurrent_positions=settings.max_concurrent_positions,
            max_positions_per_instrument=settings.max_positions_per_instrument,
            max_gross_exposure_multiple=Decimal(str(settings.max_effective_gross_exposure_multiple)),
            consecutive_loss_pause_count=settings.consecutive_loss_pause_count,
            liquidation_safety_buffer_pct=Decimal(str(settings.liquidation_safety_buffer_pct)),
            usd_to_inr=Decimal(str(settings.usd_to_inr_delta)),
            gst_rate=Decimal(str(settings.gst_rate)),
            fee_includes_gst=settings.fee_includes_gst,
            slippage_bps=Decimal(str(settings.default_slippage_bps)),
        )
        self.risk_gate = RiskGate(self.policy)

    def load_contract_spec(self, symbol: str) -> ContractSpecDecimal:
        sym = symbol.upper()
        with self._session_factory() as session:
            rec = session.scalar(
                select(ProductRecord).where(
                    ProductRecord.exchange == "delta_india",
                    ProductRecord.symbol == sym,
                )
            )
        if rec is None:
            return default_fallback_spec(sym)
        return ContractSpecDecimal(
            symbol=rec.symbol,
            exchange_product_id=rec.exchange_product_id,
            contract_value=Decimal(str(rec.contract_value)),
            tick_size=Decimal(str(rec.tick_size)),
            max_leverage=Decimal(str(rec.max_leverage)),
            base_maintenance_margin_pct=Decimal(str(rec.maintenance_margin_pct)),
            max_leverage_notional_usd=(
                Decimal(str(rec.max_leverage_notional))
                if rec.max_leverage_notional is not None
                else None
            ),
            taker_fee_rate=Decimal(str(rec.taker_fee_rate)),
            maker_fee_rate=Decimal(str(rec.maker_fee_rate)),
            funding_interval_hours=CONTRACT_FUNDING_INTERVAL_HOURS.get(sym, 8),
        )

    def evaluate_risk(
        self,
        symbol: str,
        side: str,
        entry_price: Decimal,
        stop_loss: Decimal,
        target_price: Decimal | None = None,
        leverage: int | None = None,
        sizing_mode: str = "risk_sized",
        equity_inr: Decimal | None = None,
        fixed_margin_pct: Decimal = Decimal("5.0"),
        source_context: str = "dry_run",
    ) -> dict[str, Any]:
        spec = self.load_contract_spec(symbol)
        eq = equity_inr if equity_inr is not None else Decimal(str(self._settings.virtual_account_balance_inr))
        lev = leverage if leverage is not None else self._settings.default_paper_leverage
        state = PortfolioState(equity_inr=eq, available_margin_inr=eq)
        decision = self.risk_gate.evaluate(
            spec=spec,
            state=state,
            side=side,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target_price=target_price,
            leverage=lev,
            sizing_mode=sizing_mode,
            fixed_margin_pct=fixed_margin_pct,
        )
        with self._session_factory() as session:
            session.add(
                RiskRejectionJournalRecord(
                    symbol=decision.symbol,
                    side=decision.side,
                    approved=decision.approved,
                    leverage=decision.leverage,
                    sizing_mode=decision.sizing_mode,
                    lots=decision.lots,
                    entry_price=str(decision.entry_price),
                    stop_loss=str(decision.stop_loss),
                    notional_usd=str(decision.notional_usd),
                    notional_inr=str(decision.notional_inr),
                    margin_used_inr=str(decision.margin_used_inr),
                    available_margin_after_inr=str(decision.available_margin_after_inr),
                    stop_loss_distance_pct=str(decision.stop_loss_distance_pct),
                    liquidation_price=str(decision.liquidation_price) if decision.liquidation_price is not None else None,
                    liquidation_distance_pct=(
                        str(decision.liquidation_distance_pct) if decision.liquidation_distance_pct is not None else None
                    ),
                    est_fees_gst_inr=str(decision.est_fees_gst_inr),
                    est_funding_inr=str(decision.est_funding_inr),
                    est_slippage_inr=str(decision.est_slippage_inr),
                    est_risk_loss_inr=str(decision.est_risk_loss_inr),
                    rejection_reasons=decision.rejection_reasons,
                    source_context=source_context,
                    decided_at_utc=decision.decided_at_utc,
                )
            )
            session.commit()

        payload = decision.to_dict()
        payload["paper_trading_only"] = self._settings.paper_trading_only
        payload["real_order_placement_enabled"] = self._settings.real_order_placement_enabled
        payload["max_exchange_leverage"] = str(spec.max_leverage)
        payload["funding_interval_hours"] = spec.funding_interval_hours
        return payload

    def _load_df(self, symbol: str, timeframe: str) -> pd.DataFrame:
        pq: Path = self._processed_dir / symbol.upper() / f"{timeframe}.parquet"
        if not pq.exists():
            return pd.DataFrame()
        df = pd.read_parquet(pq)
        if df.empty:
            return df
        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        return df.sort_values("timestamp_utc").reset_index(drop=True)

    def run_backtest(
        self,
        symbol: str,
        timeframe: str = "1h",
        strategy_id: str = "router",
        leverage: int = 25,
        sizing_mode: str = "risk_sized",
        starting_equity_inr: Decimal | None = None,
        fixed_margin_pct: Decimal = Decimal("5.0"),
        persist: bool = True,
    ) -> dict[str, Any]:
        spec = self.load_contract_spec(symbol)
        eq = (
            starting_equity_inr
            if starting_equity_inr is not None
            else Decimal(str(self._settings.virtual_account_balance_inr))
        )
        df = self._load_df(spec.symbol, timeframe)
        htf_name = HTF_MAP.get(timeframe)
        htf_df = self._load_df(spec.symbol, htf_name) if htf_name else None

        if strategy_id != "router" and strategy_id in STRATEGY_REGISTRY:
            router = StrategyRouter(strategies=[STRATEGY_REGISTRY[strategy_id]()])
        else:
            router = StrategyRouter()

        engine = BacktestEngine(policy=self.policy, router=router)
        result = engine.run(
            spec=spec,
            df=df,
            timeframe=timeframe,
            leverage=leverage,
            starting_equity_inr=eq,
            sizing_mode=sizing_mode,
            fixed_margin_pct=fixed_margin_pct,
            htf_df=htf_df,
            htf_name=htf_name,
        )
        result["strategy_id"] = strategy_id
        result["paper_trading_only"] = self._settings.paper_trading_only
        result["real_order_placement_enabled"] = self._settings.real_order_placement_enabled

        if persist:
            m = result["metrics"]
            with self._session_factory() as session:
                session.add(
                    BacktestRunRecord(
                        record_type="historical_backtest",
                        symbol=spec.symbol,
                        timeframe=timeframe,
                        strategy_id=strategy_id,
                        leverage=leverage,
                        sizing_mode=sizing_mode,
                        supported_leverage=result["supported_leverage"],
                        starting_equity_inr=m["starting_equity_inr"],
                        ending_equity_inr=m["ending_equity_inr"],
                        net_pnl_inr=m["net_pnl_inr"],
                        net_pnl_pct=m["net_pnl_pct"],
                        trades_count=m["trades_count"],
                        rejections_count=result["rejections_count"],
                        liquidations_count=m["liquidations_count"],
                        max_drawdown_pct=m["max_drawdown_pct"],
                        win_rate_pct=m["win_rate_pct"],
                        profit_factor=m.get("profit_factor"),
                        sharpe_ratio=m.get("sharpe_ratio"),
                        metrics_json={
                            **m,
                            "status": result["status"],
                            "rejection_breakdown": result.get("rejection_breakdown", {}),
                        },
                    )
                )
                session.commit()
        return result

    def list_backtest_runs(self, limit: int = 50) -> dict[str, Any]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(BacktestRunRecord)
                .order_by(BacktestRunRecord.created_at_utc.desc())
                .limit(limit)
            ).all()
        items = [
            {
                "id": r.id,
                "record_type": r.record_type,
                "symbol": r.symbol,
                "timeframe": r.timeframe,
                "strategy_id": r.strategy_id,
                "leverage": r.leverage,
                "sizing_mode": r.sizing_mode,
                "supported_leverage": r.supported_leverage,
                "starting_equity_inr": r.starting_equity_inr,
                "ending_equity_inr": r.ending_equity_inr,
                "net_pnl_inr": r.net_pnl_inr,
                "net_pnl_pct": r.net_pnl_pct,
                "trades_count": r.trades_count,
                "rejections_count": r.rejections_count,
                "liquidations_count": r.liquidations_count,
                "max_drawdown_pct": r.max_drawdown_pct,
                "win_rate_pct": r.win_rate_pct,
                "profit_factor": r.profit_factor,
                "sharpe_ratio": r.sharpe_ratio,
                "metrics": r.metrics_json or {},
                "created_at_utc": r.created_at_utc.isoformat(),
            }
            for r in rows
        ]
        return {"count": len(items), "runs": items}

    def list_risk_rejections(self, limit: int = 50) -> dict[str, Any]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(RiskRejectionJournalRecord)
                .order_by(RiskRejectionJournalRecord.decided_at_utc.desc())
                .limit(limit)
            ).all()
        items = [
            {
                "id": r.id,
                "symbol": r.symbol,
                "side": r.side,
                "approved": r.approved,
                "leverage": r.leverage,
                "sizing_mode": r.sizing_mode,
                "lots": r.lots,
                "entry_price": r.entry_price,
                "stop_loss": r.stop_loss,
                "notional_usd": r.notional_usd,
                "notional_inr": r.notional_inr,
                "margin_used_inr": r.margin_used_inr,
                "available_margin_after_inr": r.available_margin_after_inr,
                "stop_loss_distance_pct": r.stop_loss_distance_pct,
                "liquidation_price": r.liquidation_price,
                "liquidation_distance_pct": r.liquidation_distance_pct,
                "est_fees_gst_inr": r.est_fees_gst_inr,
                "est_funding_inr": r.est_funding_inr,
                "est_slippage_inr": r.est_slippage_inr,
                "est_risk_loss_inr": r.est_risk_loss_inr,
                "rejection_reasons": r.rejection_reasons or [],
                "source_context": r.source_context,
                "decided_at_utc": r.decided_at_utc.isoformat(),
            }
            for r in rows
        ]
        return {"count": len(items), "records": items}
