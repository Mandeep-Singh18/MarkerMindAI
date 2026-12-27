from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.analysis.features import compute_features
from app.backtest.engine import BacktestEngine
from app.core.config import Settings
from app.ml.champion_challenger import evaluate_promotion
from app.ml.drift import detect_brier_drift, detect_feature_drift
from app.ml.labeling import label_triple_barrier
from app.ml.models import FEATURE_COLUMNS, feature_importance, fit_calibrated_model, multiclass_brier_score
from app.ml.backtest_strategy import CalibratedBarrierStrategy
from app.ml.registry import ModelRegistry, current_git_revision, data_file_sha256
from app.ml.validation import purged_walk_forward_splits
from app.schemas.market import Timeframe
from app.services.risk_backtest_service import RiskBacktestService
from app.strategies.router import StrategyRouter
from app.storage.models import ModelRegistryRecord, PredictionJournalRecord

MODEL_NAMES = ("logistic_regression", "random_forest", "lightgbm")
CLASSES = np.asarray([-1, 0, 1])


class MLResearchService:
    """Runs strictly chronological offline research; no trading or risk controls are mutated."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        parquet_root: Path,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._processed_dir = parquet_root / "processed" / "delta_india"
        self.registry = ModelRegistry(session_factory, parquet_root / "models")

    def _dataset_path(self, symbol: str, timeframe: str) -> Path:
        return self._processed_dir / symbol.upper() / f"{timeframe}.parquet"

    def train(
        self,
        *,
        symbol: str,
        timeframe: str,
        horizon_bars: int = 24,
        n_splits: int = 3,
    ) -> dict[str, Any]:
        sym = symbol.upper()
        path = self._dataset_path(sym, timeframe)
        if not path.exists():
            raise FileNotFoundError(f"No stored Delta Parquet data for {sym} {timeframe}.")
        raw = pd.read_parquet(path)
        if raw.empty:
            raise ValueError(f"Stored Delta dataset for {sym} {timeframe} is empty.")
        raw["timestamp_utc"] = pd.to_datetime(raw["timestamp_utc"], utc=True)
        raw = raw.sort_values("timestamp_utc").drop_duplicates("timestamp_utc").reset_index(drop=True)
        risk_service = RiskBacktestService(self._settings, self._session_factory)
        contract_spec = risk_service.load_contract_spec(sym)
        features = compute_features(raw)
        labels = label_triple_barrier(
            raw,
            features,
            symbol=sym,
            timeframe=timeframe,
            horizon_bars=horizon_bars,
            spec=contract_spec,
            gst_rate=self._settings.gst_rate,
            fee_includes_gst=self._settings.fee_includes_gst,
            usd_to_inr=self._settings.usd_to_inr_delta,
            slippage_bps=self._settings.default_slippage_bps,
        )
        usable = labels["label"].notna() & features[["ema_20", "ema_50", "ema_200", "atr_14"]].notna().all(axis=1)
        source_rows = np.flatnonzero(usable.to_numpy())
        if len(source_rows) < (n_splits + 2) * (horizon_bars + 1):
            raise ValueError(
                f"Insufficient labeled history ({len(source_rows)} rows) for "
                f"{n_splits} purged folds with {horizon_bars}-bar embargo."
            )
        x = features.loc[usable, FEATURE_COLUMNS].reset_index(drop=True)
        y = labels.loc[usable, "label"].astype(int).reset_index(drop=True)
        ends = labels.loc[usable, "label_end_index"].astype(int).to_numpy() - int(source_rows[0])
        folds = list(
            purged_walk_forward_splits(
                len(x),
                n_splits=n_splits,
                max_horizon_bars=horizon_bars,
                label_end_indices=ends,
            )
        )
        if not folds:
            raise ValueError("No valid purged walk-forward folds could be constructed.")

        dataset_hash = data_file_sha256(path)
        artifacts: list[dict[str, Any]] = []
        for model_name in MODEL_NAMES:
            oos_rows: list[dict[str, Any]] = []
            fold_backtests: list[dict[str, Any]] = []
            final_model = None
            final_fold = None
            for fold in folds:
                train_idx, val_idx, test_idx = (
                    fold.train_indices,
                    fold.validation_indices,
                    fold.test_indices,
                )
                fitted = fit_calibrated_model(
                    model_name,
                    x.iloc[train_idx],
                    y.iloc[train_idx],
                    x.iloc[val_idx],
                    y.iloc[val_idx],
                    calibration_method="sigmoid",
                )
                probs = _align_probabilities(fitted.predict_proba(x.iloc[test_idx]), fitted.classes_)
                predicted = CLASSES[np.argmax(probs, axis=1)]
                test_start_utc = raw.iloc[source_rows[test_idx[0]]]["timestamp_utc"].to_pydatetime()
                test_end_utc = raw.iloc[source_rows[test_idx[-1]]]["timestamp_utc"].to_pydatetime()
                probabilities_by_timestamp = {
                    pd.Timestamp(raw.iloc[source_rows[sample_idx]]["timestamp_utc"]).value: float(
                        probs[local_idx, 2]
                    )
                    for local_idx, sample_idx in enumerate(test_idx)
                }
                research_strategy = CalibratedBarrierStrategy(
                    fitted,
                    FEATURE_COLUMNS,
                    test_start_utc,
                    test_end_utc,
                    probabilities_by_timestamp,
                )
                backtest = BacktestEngine(
                    policy=risk_service.policy,
                    router=StrategyRouter(strategies=[research_strategy]),
                ).run(
                    spec=contract_spec,
                    df=raw,
                    timeframe=timeframe,
                    leverage=self._settings.default_paper_leverage,
                    starting_equity_inr=Decimal(str(self._settings.virtual_account_balance_inr)),
                    sizing_mode="risk_sized",
                    warmup_bars=60,
                    include_trades=True,
                    max_holding_bars=horizon_bars,
                    features_df=features,
                )
                if backtest["status"] != "COMPLETED":
                    raise RuntimeError(
                        f"Phase 7 OOS backtest failed for {model_name}: {backtest['status']}."
                    )
                fold_backtests.append(backtest)
                for local_idx, sample_idx in enumerate(test_idx):
                    source_idx = int(source_rows[sample_idx])
                    row = raw.iloc[source_idx]
                    oos_rows.append(
                        {
                            "sample_idx": int(sample_idx),
                            "source_idx": source_idx,
                            "timestamp": row["timestamp_utc"].to_pydatetime(),
                            "probabilities": probs[local_idx],
                            "predicted_label": int(predicted[local_idx]),
                            "outcome": int(y.iloc[sample_idx]),
                            "feature_hash": _feature_hash(x.iloc[sample_idx]),
                        }
                    )
                final_model, final_fold = fitted, fold

            if final_model is None or final_fold is None:
                raise RuntimeError(f"No fitted walk-forward artifact was produced for {model_name}.")
            y_oos = np.asarray([item["outcome"] for item in oos_rows], dtype=int)
            prob_oos = np.vstack([item["probabilities"] for item in oos_rows])
            metrics = _oos_metrics(
                y_oos,
                prob_oos,
                [trade for fold_result in fold_backtests for trade in fold_result.get("trades", [])],
                [float(fold_result["metrics"]["max_drawdown_pct"]) for fold_result in fold_backtests],
                self._settings.ml_minimum_trades,
            )
            train_times = raw.iloc[source_rows[final_fold.train_indices]]["timestamp_utc"]
            train_x = x.iloc[final_fold.train_indices]
            baseline_values = {
                name: train_x[name].dropna().tail(512).astype(float).tolist()
                for name in FEATURE_COLUMNS
                if train_x[name].notna().sum() >= 2
            }
            metadata = {
                "symbol": sym,
                "timeframe": timeframe,
                "feature_list": FEATURE_COLUMNS,
                "feature_importance": feature_importance(final_model, FEATURE_COLUMNS),
                "feature_baseline": baseline_values,
                "training_utc_window": {
                    "start": train_times.iloc[0].isoformat(),
                    "end": train_times.iloc[-1].isoformat(),
                },
                "hyperparameters": {
                    "model": model_name,
                    "horizon_bars": horizon_bars,
                    "take_profit_atr": 2.0,
                    "stop_loss_atr": 1.0,
                    "calibration": "sigmoid (validation fold only)",
                },
                "metrics": metrics,
                "git_revision": current_git_revision(self._processed_dir.resolve().parents[3]),
                "data_sha256": dataset_hash,
                "validation": {
                    "method": "expanding purged walk-forward",
                    "fold_count": len(folds),
                    "max_horizon_bars": horizon_bars,
                    "embargo_gap_bars": horizon_bars,
                },
            }
            model_id = self.registry.register(
                model_name=model_name,
                symbol=sym,
                timeframe=timeframe,
                model=final_model,
                metadata=metadata,
            )
            # Insert the prediction journal entries first with no outcome. Resolve them only afterward.
            for item in oos_rows:
                probabilities = {str(cls): float(item["probabilities"][i]) for i, cls in enumerate(CLASSES)}
                self.registry.record_prediction(
                    model_id=model_id,
                    model_version=self.registry.get_record(model_id).version,
                    symbol=sym,
                    timeframe=timeframe,
                    timestamp_utc=item["timestamp"],
                    probabilities=probabilities,
                    predicted_label=item["predicted_label"],
                    feature_hash=item["feature_hash"],
                )
            self.registry.add_evaluation(model_id, metrics, "oos")
            for item in oos_rows:
                self.registry.resolve_prediction(
                    model_id, sym, timeframe, item["timestamp"], item["outcome"]
                )
            public_metadata = {key: value for key, value in metadata.items() if key != "feature_baseline"}
            artifacts.append({"model_id": model_id, "model_name": model_name, **public_metadata})

        return {
            "symbol": sym,
            "timeframe": timeframe,
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "source_rows": len(raw),
            "labeled_rows": len(y),
            "walk_forward_folds": len(folds),
            "embargo_gap_bars": horizon_bars,
            "challengers": artifacts,
        }

    def promote(self, model_id: str) -> dict[str, Any]:
        challenger_record = self.registry.get_record(model_id)
        if challenger_record is None:
            raise ValueError(f"Unknown model id '{model_id}'.")
        if challenger_record.is_champion:
            raise ValueError("The selected model is already Champion.")
        challenger = self.registry.latest_evaluation(model_id)
        if challenger is None:
            raise ValueError("Model has no recorded out-of-sample evaluation.")
        champion_record = self.registry.latest_champion(
            challenger_record.symbol, challenger_record.timeframe
        )
        champion = (
            self.registry.latest_evaluation(champion_record.id) if champion_record is not None else None
        )
        result = evaluate_promotion(
            challenger,
            champion,
            minimum_trades=self._settings.ml_minimum_trades,
            max_drawdown_pct=self._settings.ml_max_drawdown_pct,
            drawdown_tolerance_pct=self._settings.ml_drawdown_tolerance_pct,
        )
        result.update(
            {
                "model_id": model_id,
                "champion_model_id": champion_record.id if champion_record else None,
                "paper_trading_only": self._settings.paper_trading_only,
            }
        )
        if result["verdict"] == "PROMOTE":
            with self._session_factory() as session:
                current = session.scalar(
                    select(ModelRegistryRecord).where(
                        ModelRegistryRecord.symbol == challenger_record.symbol,
                        ModelRegistryRecord.timeframe == challenger_record.timeframe,
                        ModelRegistryRecord.is_champion.is_(True),
                    )
                )
                if current is not None:
                    current.is_champion = False
                selected = session.get(ModelRegistryRecord, model_id)
                if selected is None:
                    raise ValueError(f"Model id '{model_id}' disappeared during promotion.")
                selected.is_champion = True
                session.commit()
        return result

    def predict_advisory(self, symbol: str, timeframe: str, feature_frame: pd.DataFrame) -> dict[str, Any] | None:
        champion = self.registry.latest_champion(symbol, timeframe)
        if champion is None or feature_frame.empty:
            return None
        model, metadata = self.registry.load_model(champion.id)
        columns = metadata.get("feature_list", [])
        if not columns or any(column not in feature_frame for column in columns):
            raise ValueError("Champion feature schema does not match the causal feature frame.")
        current = feature_frame.iloc[[-1]][columns]
        probabilities = _align_probabilities(model.predict_proba(current), model.classes_)[0]
        timestamp = pd.to_datetime(feature_frame.iloc[-1]["timestamp_utc"], utc=True).to_pydatetime()
        pred_label = int(CLASSES[int(np.argmax(probabilities))])
        self.registry.record_prediction(
            model_id=champion.id,
            model_version=champion.version,
            symbol=symbol,
            timeframe=timeframe,
            timestamp_utc=timestamp,
            probabilities={str(cls): float(probabilities[i]) for i, cls in enumerate(CLASSES)},
            predicted_label=pred_label,
            feature_hash=_feature_hash(current.iloc[0]),
        )
        return {
            "ml_prob_calibrated": float(probabilities[2]),
            "model_version": champion.version,
            "drift_status": self.drift(symbol, timeframe)["status"],
        }

    def drift(self, symbol: str | None = None, timeframe: str | None = None) -> dict[str, Any]:
        models = self.registry.list_models(symbol, timeframe)
        champion = next((item for item in models if item["is_champion"]), None)
        alerts = self.registry.list_drift_alerts()
        if champion is None:
            return {"status": "OK", "message": "No Champion model registered.", "alerts": alerts}
        record = self.registry.get_record(champion["model_id"])
        if record is None:
            raise ValueError("Champion model registry record is missing.")
        metadata = record.metadata_json
        self._resolve_matured_predictions(record, metadata)
        path = self._dataset_path(record.symbol, record.timeframe)
        feature_drift = {"status": "OK", "features": {}}
        if path.exists():
            recent = pd.read_parquet(path)
            if not recent.empty:
                recent["timestamp_utc"] = pd.to_datetime(recent["timestamp_utc"], utc=True)
                current = compute_features(recent).tail(200)
                baseline = metadata.get("feature_baseline", {})
                feature_drift = detect_feature_drift(
                    baseline,
                    {key: current[key].dropna().tolist() for key in baseline if key in current},
                )
        with self._session_factory() as session:
            predictions = session.scalars(
                select(PredictionJournalRecord)
                .where(
                    PredictionJournalRecord.model_id == record.id,
                    PredictionJournalRecord.outcome_label.is_not(None),
                )
                .order_by(PredictionJournalRecord.timestamp_utc.desc())
                .limit(100)
            ).all()
        predictions.reverse()
        brier = detect_brier_drift(
            [int(row.outcome_label) for row in predictions],
            [
                [float(row.probabilities_json.get(str(cls), 0.0)) for cls in CLASSES]
                for row in predictions
            ],
            CLASSES.tolist(),
            float(metadata.get("metrics", {}).get("brier_score", 0.0)),
        )
        status = "DRIFT_WARNING" if feature_drift["status"] == "DRIFT_WARNING" or brier["status"] == "DRIFT_WARNING" else "OK"
        if feature_drift["status"] == "DRIFT_WARNING":
            self.registry.add_drift_alert(record.id, "feature", "warning", feature_drift)
        if brier["status"] == "DRIFT_WARNING":
            self.registry.add_drift_alert(record.id, "calibration", "warning", brier)
        return {
            "model_id": record.id,
            "status": status,
            "feature_drift": feature_drift,
            "calibration_drift": brier,
            "alerts": self.registry.list_drift_alerts(),
        }

    def _resolve_matured_predictions(
        self, record: ModelRegistryRecord, metadata: dict[str, Any]
    ) -> None:
        pending = self.registry.list_pending_predictions(record.id)
        path = self._dataset_path(record.symbol, record.timeframe)
        if not pending or not path.exists():
            return
        raw = pd.read_parquet(path)
        if raw.empty:
            return
        raw["timestamp_utc"] = pd.to_datetime(raw["timestamp_utc"], utc=True)
        raw = raw.sort_values("timestamp_utc").drop_duplicates("timestamp_utc").reset_index(drop=True)
        latest_completed = raw.iloc[-1]["timestamp_utc"]
        timeframe = Timeframe(record.timeframe)
        now = pd.Timestamp.now(tz="UTC")
        if (now - latest_completed).total_seconds() < timeframe.seconds and len(raw) > 1:
            latest_completed = raw.iloc[-2]["timestamp_utc"]
        horizon = int(metadata.get("hyperparameters", {}).get("horizon_bars", 24))
        if horizon < 1:
            raise ValueError("Champion metadata is missing a positive label horizon.")
        duration = pd.Timedelta(seconds=timeframe.seconds * horizon)
        features = compute_features(raw)
        labels = label_triple_barrier(
            raw,
            features,
            symbol=record.symbol,
            timeframe=record.timeframe,
            horizon_bars=horizon,
            spec=RiskBacktestService(self._settings, self._session_factory).load_contract_spec(
                record.symbol
            ),
            gst_rate=self._settings.gst_rate,
            fee_includes_gst=self._settings.fee_includes_gst,
            usd_to_inr=self._settings.usd_to_inr_delta,
            slippage_bps=self._settings.default_slippage_bps,
        )
        row_indices = {
            timestamp.value: index for index, timestamp in enumerate(raw["timestamp_utc"])
        }
        for prediction in pending:
            prediction_ts = pd.Timestamp(prediction["timestamp_utc"])
            if prediction_ts + duration > latest_completed:
                continue
            index = row_indices.get(prediction_ts.value)
            if index is None or pd.isna(labels.iloc[index]["label"]):
                continue
            self.registry.resolve_prediction(
                record.id,
                record.symbol,
                record.timeframe,
                prediction_ts.to_pydatetime(),
                int(labels.iloc[index]["label"]),
            )


def _align_probabilities(probabilities: np.ndarray, classes: np.ndarray) -> np.ndarray:
    aligned = np.zeros((len(probabilities), len(CLASSES)), dtype=float)
    for column, cls in enumerate(classes):
        aligned[:, int(np.where(CLASSES == cls)[0][0])] = probabilities[:, column]
    return aligned


def _feature_hash(row: pd.Series) -> str:
    serialized = json.dumps({key: None if pd.isna(value) else float(value) for key, value in row.items()}, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _oos_metrics(
    y_true: np.ndarray,
    probabilities: np.ndarray,
    trades: list[dict[str, Any]],
    fold_drawdowns: list[float],
    minimum_trades: int,
) -> dict[str, Any]:
    pnls = np.asarray([float(trade["net_pnl_inr"]) for trade in trades], dtype=float)
    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]
    profit_factor = float(wins.sum() / abs(losses.sum())) if len(losses) else None
    r_multiples = [float(trade["r_multiple"]) for trade in trades]
    return {
        "out_of_sample_validated": True,
        "trade_count": len(trades),
        "brier_score": multiclass_brier_score(y_true, probabilities, CLASSES),
        "profit_factor": profit_factor,
        "expectancy_r": float(np.mean(r_multiples)) if r_multiples else 0.0,
        "max_drawdown_pct": max(fold_drawdowns, default=0.0),
        "minimum_trades_required": minimum_trades,
        "sample_size_warning": len(trades) < minimum_trades,
        "prediction_count": int(len(y_true)),
    }
