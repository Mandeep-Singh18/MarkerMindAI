from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import joblib
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.storage.models import (
    DriftAlertRecord,
    ModelEvaluationRecord,
    ModelRegistryRecord,
    PredictionJournalRecord,
)


class ModelRegistry:
    """Local joblib/JSON artifact store with SQLite metadata and prediction journals."""

    def __init__(self, session_factory: sessionmaker[Session], models_dir: Path) -> None:
        self._session_factory = session_factory
        self.models_dir = models_dir

    def register(
        self,
        *,
        model_name: str,
        symbol: str,
        timeframe: str,
        model: Any,
        metadata: dict[str, Any],
    ) -> str:
        self.models_dir.mkdir(parents=True, exist_ok=True)
        version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        model_id = f"{symbol.upper()}-{timeframe}-{model_name}-{version}-{uuid.uuid4().hex[:8]}"
        artifact = self.models_dir / f"{model_id}.joblib"
        metadata_path = self.models_dir / f"{model_id}.json"
        joblib.dump(model, artifact)
        payload = {**metadata, "model_id": model_id, "version": version, "model_name": model_name}
        metadata_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        with self._session_factory() as session:
            session.add(
                ModelRegistryRecord(
                    id=model_id,
                    model_name=model_name,
                    version=version,
                    symbol=symbol.upper(),
                    timeframe=timeframe,
                    artifact_path=str(artifact),
                    metadata_json=payload,
                )
            )
            session.commit()
        return model_id

    def load_model(self, model_id: str) -> tuple[Any, dict[str, Any]]:
        with self._session_factory() as session:
            record = session.get(ModelRegistryRecord, model_id)
            if record is None:
                raise ValueError(f"Unknown model id '{model_id}'.")
            model = joblib.load(record.artifact_path)
            return model, dict(record.metadata_json)

    def get_record(self, model_id: str) -> ModelRegistryRecord | None:
        with self._session_factory() as session:
            row = session.get(ModelRegistryRecord, model_id)
            if row is None:
                return None
            session.expunge(row)
            return row

    def latest_champion(self, symbol: str, timeframe: str) -> ModelRegistryRecord | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ModelRegistryRecord)
                .where(
                    ModelRegistryRecord.symbol == symbol.upper(),
                    ModelRegistryRecord.timeframe == timeframe,
                    ModelRegistryRecord.is_champion.is_(True),
                )
                .order_by(ModelRegistryRecord.created_at_utc.desc())
                .limit(1)
            )
            if row is None:
                return None
            session.expunge(row)
            return row

    def list_models(self, symbol: str | None = None, timeframe: str | None = None) -> list[dict[str, Any]]:
        stmt = select(ModelRegistryRecord).order_by(ModelRegistryRecord.created_at_utc.desc())
        if symbol:
            stmt = stmt.where(ModelRegistryRecord.symbol == symbol.upper())
        if timeframe:
            stmt = stmt.where(ModelRegistryRecord.timeframe == timeframe)
        with self._session_factory() as session:
            records = session.scalars(stmt).all()
            public_fields = (
                "training_utc_window",
                "hyperparameters",
                "metrics",
                "feature_importance",
                "feature_list",
                "git_revision",
                "data_sha256",
                "validation",
            )
            return [
                {
                    "model_id": row.id,
                    "model_name": row.model_name,
                    "version": row.version,
                    "symbol": row.symbol,
                    "timeframe": row.timeframe,
                    "role": "Champion" if row.is_champion else "Challenger",
                    "is_champion": row.is_champion,
                    "created_at_utc": _iso(row.created_at_utc),
                    **{key: row.metadata_json[key] for key in public_fields if key in row.metadata_json},
                }
                for row in records
            ]

    def add_evaluation(self, model_id: str, metrics: dict[str, Any], evaluation_type: str = "oos") -> None:
        with self._session_factory() as session:
            session.add(
                ModelEvaluationRecord(
                    model_id=model_id,
                    evaluation_type=evaluation_type,
                    metrics_json=metrics,
                )
            )
            session.commit()

    def latest_evaluation(self, model_id: str) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ModelEvaluationRecord)
                .where(ModelEvaluationRecord.model_id == model_id, ModelEvaluationRecord.evaluation_type == "oos")
                .order_by(ModelEvaluationRecord.evaluated_at_utc.desc())
                .limit(1)
            )
            return dict(row.metrics_json) if row is not None else None

    def record_prediction(
        self,
        *,
        model_id: str,
        model_version: str,
        symbol: str,
        timeframe: str,
        timestamp_utc: datetime,
        probabilities: dict[str, float],
        predicted_label: int,
        feature_hash: str,
        outcome_label: int | None = None,
    ) -> None:
        timestamp = timestamp_utc.astimezone(timezone.utc)
        with self._session_factory() as session:
            existing = session.scalar(
                select(PredictionJournalRecord).where(
                    PredictionJournalRecord.model_id == model_id,
                    PredictionJournalRecord.symbol == symbol.upper(),
                    PredictionJournalRecord.timeframe == timeframe,
                    PredictionJournalRecord.timestamp_utc == timestamp,
                )
            )
            if existing is None:
                session.add(
                    PredictionJournalRecord(
                        model_id=model_id,
                        model_version=model_version,
                        symbol=symbol.upper(),
                        timeframe=timeframe,
                        timestamp_utc=timestamp,
                        probabilities_json=probabilities,
                        predicted_label=predicted_label,
                        feature_hash=feature_hash,
                        outcome_label=outcome_label,
                        outcome_resolved_at_utc=(
                            datetime.now(timezone.utc) if outcome_label is not None else None
                        ),
                    )
                )
                session.commit()

    def resolve_prediction(
        self, model_id: str, symbol: str, timeframe: str, timestamp_utc: datetime, outcome: int
    ) -> None:
        with self._session_factory() as session:
            row = session.scalar(
                select(PredictionJournalRecord).where(
                    PredictionJournalRecord.model_id == model_id,
                    PredictionJournalRecord.symbol == symbol.upper(),
                    PredictionJournalRecord.timeframe == timeframe,
                    PredictionJournalRecord.timestamp_utc == timestamp_utc.astimezone(timezone.utc),
                    PredictionJournalRecord.outcome_label.is_(None),
                )
            )
            if row is not None:
                row.outcome_label = int(outcome)
                row.outcome_resolved_at_utc = datetime.now(timezone.utc)
                session.commit()

    def list_pending_predictions(self, model_id: str) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(PredictionJournalRecord)
                .where(
                    PredictionJournalRecord.model_id == model_id,
                    PredictionJournalRecord.outcome_label.is_(None),
                )
                .order_by(PredictionJournalRecord.timestamp_utc.asc())
            ).all()
            return [
                {
                    "timestamp_utc": _iso(row.timestamp_utc),
                    "symbol": row.symbol,
                    "timeframe": row.timeframe,
                }
                for row in rows
            ]

    def list_predictions(self, *, symbol: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        stmt = select(PredictionJournalRecord).order_by(PredictionJournalRecord.timestamp_utc.desc()).limit(limit)
        if symbol:
            stmt = stmt.where(PredictionJournalRecord.symbol == symbol.upper())
        with self._session_factory() as session:
            rows = session.scalars(stmt).all()
            return [
                {
                    "id": row.id,
                    "model_id": row.model_id,
                    "model_version": row.model_version,
                    "symbol": row.symbol,
                    "timeframe": row.timeframe,
                    "timestamp_utc": _iso(row.timestamp_utc),
                    "probabilities": row.probabilities_json,
                    "predicted_label": row.predicted_label,
                    "outcome_label": row.outcome_label,
                    "outcome_resolved_at_utc": _iso(row.outcome_resolved_at_utc),
                    "created_at_utc": _iso(row.created_at_utc),
                }
                for row in rows
            ]

    def add_drift_alert(self, model_id: str, alert_type: str, severity: str, details: dict[str, Any]) -> None:
        with self._session_factory() as session:
            recent = session.scalar(
                select(DriftAlertRecord)
                .where(
                    DriftAlertRecord.model_id == model_id,
                    DriftAlertRecord.alert_type == alert_type,
                    DriftAlertRecord.created_at_utc >= datetime.now(timezone.utc) - timedelta(hours=1),
                )
                .limit(1)
            )
            if recent is not None:
                return
            session.add(
                DriftAlertRecord(
                    model_id=model_id,
                    alert_type=alert_type,
                    severity=severity,
                    details_json=details,
                )
            )
            session.commit()

    def list_drift_alerts(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(DriftAlertRecord).order_by(DriftAlertRecord.created_at_utc.desc()).limit(limit)
            ).all()
            return [
                {
                    "id": row.id,
                    "model_id": row.model_id,
                    "alert_type": row.alert_type,
                    "severity": row.severity,
                    "details": row.details_json,
                    "created_at_utc": _iso(row.created_at_utc),
                }
                for row in rows
            ]


def data_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def current_git_revision(workspace_dir: Path) -> str | None:
    try:
        root = Path(
            subprocess.run(
                ["git", "rev-parse", "--show-toplevel"],
                check=True,
                capture_output=True,
                text=True,
                timeout=2,
                cwd=workspace_dir,
            ).stdout.strip()
        ).resolve()
        if root != workspace_dir.resolve():
            return None
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
            cwd=workspace_dir,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).isoformat() if value.tzinfo is None else value.isoformat()
