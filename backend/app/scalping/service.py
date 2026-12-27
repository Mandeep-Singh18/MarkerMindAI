from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.risk.margin_calculator import ContractSpecDecimal
from app.scalping.execution_model import ExecutionConfig, load_recorded_tape
from app.scalping.runner import LEVERAGE_SCENARIOS, run_experiment
from app.services.risk_backtest_service import default_fallback_spec
from app.storage.models import (
    ScalpEvaluationRecord,
    ScalpOrderRecord,
    ScalpRunRecord,
    ScalpTradeRecord,
)

ALLOWED_SYMBOLS = frozenset({"BTCUSD", "XAUTUSD"})


class ScalpingService:
    """Runs research-only simulations and persists only to the scalp_* tables."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        data_root: Path,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._data_root = data_root

    def run(
        self,
        *,
        symbol: str,
        starting_equity_inr: Decimal = Decimal("9000"),
        execution_config: ExecutionConfig | None = None,
    ) -> dict[str, Any]:
        if not self._settings.paper_trading_only or self._settings.real_order_placement_enabled:
            raise RuntimeError("Scalping research requires PAPER_TRADING_ONLY=true and REAL_ORDER_PLACEMENT_ENABLED=false.")
        normalized_symbol = symbol.upper()
        if normalized_symbol not in ALLOWED_SYMBOLS:
            raise ValueError(f"Unsupported sandbox symbol '{normalized_symbol}'.")

        candles = self._load_candles(normalized_symbol)
        spec = self._load_spec(normalized_symbol)
        tape = load_recorded_tape(
            self._data_root / "raw" / "delta_tape",
            normalized_symbol,
            candles,
        )
        started = datetime.now(timezone.utc)
        result = run_experiment(
            candles,
            spec,
            starting_equity_inr=starting_equity_inr,
            execution_config=execution_config,
            tape=tape,
        )
        completed = datetime.now(timezone.utc)
        run_id = str(uuid4())
        result.update(
            {
                "run_id": run_id,
                "evaluation_count": len(result["evaluations"]),
                "started_at_utc": started.isoformat(),
                "completed_at_utc": completed.isoformat(),
                "paper_trading_only": True,
                "real_order_placement_enabled": False,
            }
        )
        self._persist(result, started, completed)
        return result

    def list_runs(self, limit: int = 50) -> dict[str, Any]:
        with self._session_factory() as session:
            runs = session.scalars(
                select(ScalpRunRecord)
                .order_by(ScalpRunRecord.started_at_utc.desc())
                .limit(limit)
            ).all()
            items = []
            for run in runs:
                trade_count = len(
                    session.scalars(
                        select(ScalpTradeRecord.id).where(ScalpTradeRecord.run_id == run.run_id)
                    ).all()
                )
                items.append(
                    {
                        "run_id": run.run_id,
                        "symbol": run.symbol,
                        "timeframe": run.timeframe,
                        "fidelity": run.fidelity,
                        "small_sample_warning": run.small_sample_warning,
                        "evaluation_count": run.evaluation_count,
                        "trade_count": trade_count,
                        "started_at_utc": _utc(run.started_at_utc).isoformat(),
                        "completed_at_utc": _utc(run.completed_at_utc).isoformat(),
                    }
                )
        return {
            "namespace": "scalping",
            "count": len(items),
            "runs": items,
            "paper_trading_only": True,
            "real_order_placement_enabled": False,
        }

    def compare(
        self,
        *,
        symbol: str,
        sizing_mode: str = "fixed_margin_test",
        strategy_id: str = "scalp_momentum_burst",
    ) -> dict[str, Any]:
        normalized_symbol = symbol.upper()
        if normalized_symbol not in ALLOWED_SYMBOLS:
            raise ValueError(f"Unsupported sandbox symbol '{normalized_symbol}'.")
        if sizing_mode not in {"risk_sized", "fixed_margin_test"}:
            raise ValueError("sizing_mode must be risk_sized or fixed_margin_test.")
        if strategy_id not in {"scalp_momentum_burst", "scalp_micro_reversion"}:
            raise ValueError("Unknown experimental strategy.")

        with self._session_factory() as session:
            run = session.scalar(
                select(ScalpRunRecord)
                .where(ScalpRunRecord.symbol == normalized_symbol)
                .order_by(ScalpRunRecord.started_at_utc.desc())
                .limit(1)
            )
            evaluations = (
                session.scalars(
                    select(ScalpEvaluationRecord).where(
                        ScalpEvaluationRecord.run_id == run.run_id,
                        ScalpEvaluationRecord.strategy_id == strategy_id,
                        ScalpEvaluationRecord.sizing_mode == sizing_mode,
                    )
                ).all()
                if run is not None
                else []
            )

        by_key = {(row.leverage, row.fill_mode): row for row in evaluations}
        comparisons = []
        max_leverage = 200 if normalized_symbol == "BTCUSD" else 100
        for leverage in LEVERAGE_SCENARIOS:
            modes = {}
            for fill_mode in ("maker_first", "taker_only", "hybrid"):
                evaluation = by_key.get((leverage, fill_mode))
                modes[fill_mode] = (
                    {
                        "status": evaluation.status,
                        "supported_leverage": evaluation.supported_leverage,
                        "verdict": evaluation.verdict,
                        "metrics": evaluation.metrics_json,
                    }
                    if evaluation is not None
                    else None
                )
            comparisons.append(
                {
                    "leverage": leverage,
                    "status": (
                        "UNSUPPORTED_EXCHANGE_LEVERAGE"
                        if leverage > max_leverage
                        else "NO_SAVED_EVALUATION" if all(value is None for value in modes.values()) else "COMPLETED"
                    ),
                    **modes,
                }
            )
        return {
            "namespace": "scalping",
            "symbol": normalized_symbol,
            "run_id": run.run_id if run else None,
            "fidelity": run.fidelity if run else None,
            "small_sample_warning": normalized_symbol == "XAUTUSD",
            "strategy_id": strategy_id,
            "sizing_mode": sizing_mode,
            "comparisons": comparisons,
            "paper_trading_only": True,
            "real_order_placement_enabled": False,
        }

    def _load_candles(self, symbol: str) -> pd.DataFrame:
        path = self._data_root / "processed" / "delta_india" / symbol / "1m.parquet"
        if not path.exists():
            raise FileNotFoundError(f"No stored Delta India 1m candles found for {symbol}.")
        frame = pd.read_parquet(path)
        required = {"timestamp_utc", "open", "high", "low", "close", "volume"}
        missing = required.difference(frame.columns)
        if missing:
            raise ValueError(f"Stored 1m data is missing columns: {sorted(missing)}")
        frame["timestamp_utc"] = pd.to_datetime(frame["timestamp_utc"], utc=True)
        frame = frame.sort_values("timestamp_utc").drop_duplicates("timestamp_utc", keep="last").reset_index(drop=True)
        return frame

    @staticmethod
    def _load_spec(symbol: str) -> ContractSpecDecimal:
        spec = default_fallback_spec(symbol)
        expected = {"BTCUSD": (27, Decimal("200")), "XAUTUSD": (131253, Decimal("100"))}[symbol]
        if spec.exchange_product_id != expected[0] or spec.max_leverage != expected[1]:
            raise RuntimeError(f"Invalid fixed Delta contract specification for {symbol}.")
        return spec

    def _persist(self, result: dict[str, Any], started: datetime, completed: datetime) -> None:
        run_id = result["run_id"]
        evaluations = result["evaluations"]
        with self._session_factory() as session:
            session.add(
                ScalpRunRecord(
                    run_id=run_id,
                    symbol=result["symbol"],
                    timeframe="1m",
                    fidelity=result["fidelity"],
                    small_sample_warning=result["small_sample_warning"],
                    configuration_json={
                        **result["configuration"],
                        "namespace": result["namespace"],
                        "unsupported_leverage_scenarios": result["unsupported_leverage_scenarios"],
                    },
                    evaluation_count=len(evaluations),
                    started_at_utc=started,
                    completed_at_utc=completed,
                )
            )
            for evaluation in evaluations:
                session.add(
                    ScalpEvaluationRecord(
                        run_id=run_id,
                        symbol=result["symbol"],
                        strategy_id=evaluation["strategy_id"],
                        strategy_version=evaluation["strategy_version"],
                        leverage=evaluation["leverage"],
                        sizing_mode=evaluation["sizing_mode"],
                        fill_mode=evaluation["fill_mode"],
                        supported_leverage=evaluation["supported_leverage"],
                        status=evaluation["status"],
                        fidelity=evaluation["fidelity"],
                        verdict=evaluation["metrics"]["edge_after_costs"],
                        metrics_json=evaluation["metrics"],
                    )
                )
                for order in evaluation["orders"]:
                    session.add(
                        ScalpOrderRecord(
                            run_id=run_id,
                            scenario_key=order["scenario_key"],
                            order_type=order["order_type"],
                            side=order["side"],
                            status=order["status"],
                            requested_lots=order["requested_lots"],
                            filled_lots=order["filled_lots"],
                            fill_mode=order["fill_mode"],
                            maker_lots=order["maker_lots"],
                            taker_lots=order["taker_lots"],
                            limit_price=order["limit_price"],
                            average_fill_price=order["average_fill_price"],
                            note=order["note"],
                            fidelity=order["fidelity"],
                        )
                    )
                for trade in evaluation["trades"]:
                    session.add(
                        ScalpTradeRecord(
                            run_id=run_id,
                            scenario_key=trade["scenario_key"],
                            strategy_id=trade["strategy_id"],
                            strategy_version=trade["strategy_version"],
                            side=trade["side"],
                            leverage=trade["leverage"],
                            sizing_mode=trade["sizing_mode"],
                            fill_mode=trade["fill_mode"],
                            lots=trade["lots"],
                            entry_price=trade["entry_price"],
                            exit_price=trade["exit_price"],
                            exit_reason=trade["exit_reason"],
                            gross_pnl_inr=trade["gross_pnl_inr"],
                            net_pnl_inr=trade["net_pnl_inr"],
                            fees_gst_inr=trade["fees_gst_inr"],
                            maker_fee_gst_inr=trade["maker_fee_gst_inr"],
                            taker_fee_gst_inr=trade["taker_fee_gst_inr"],
                            funding_inr=trade["funding_inr"],
                            slippage_inr=trade["slippage_inr"],
                            hold_seconds=trade["hold_seconds"],
                            hold_bars=trade["hold_bars"],
                            fidelity=trade["fidelity"],
                            entry_time_utc=_parse_dt(trade["entry_time_utc"]),
                            exit_time_utc=_parse_dt(trade["exit_time_utc"]),
                        )
                    )
            session.commit()


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _parse_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return _utc(parsed)

