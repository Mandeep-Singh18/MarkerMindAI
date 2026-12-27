from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ResearchReportService:
    """Serves generated research and audit reports without mutating their ledgers."""

    def __init__(self, reports_dir: Path) -> None:
        self._reports_dir = reports_dir

    def advanced_strategies(self) -> dict[str, Any]:
        path = self._reports_dir / "advanced_strategies.json"
        if not path.is_file():
            return {
                "status": "NOT_EVALUATED",
                "evaluations": [],
                "strategy_summary": [],
                "message": "Run backend/scripts/evaluate_advanced_strategies.py to generate this report.",
            }
        with path.open(encoding="utf-8") as file:
            report = json.load(file)
        if not isinstance(report, dict):
            raise ValueError(f"Advanced strategy report must be a JSON object: {path}")
        return report

    def system_audit(self) -> dict[str, Any]:
        path = self._reports_dir / "phase12_audit.json"
        if not path.is_file():
            return {
                "status": "NOT_RUN",
                "checks": [],
                "message": "Run backend/scripts/system_audit.py to generate this report.",
            }
        with path.open(encoding="utf-8") as file:
            report = json.load(file)
        if not isinstance(report, dict):
            raise ValueError(f"System audit report must be a JSON object: {path}")
        return report
