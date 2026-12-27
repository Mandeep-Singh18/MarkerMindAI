from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings
from app.strategies.advanced.evaluation import evaluate_advanced_strategies


def main() -> None:
    settings = Settings(_env_file=(BACKEND_DIR / ".env", PROJECT_ROOT / ".env"))
    data_root = settings.parquet_root
    if not data_root.is_absolute():
        data_root = (BACKEND_DIR / data_root).resolve()
    report = evaluate_advanced_strategies(
        data_root=data_root,
        minimum_trades=settings.advanced_strategy_minimum_trades,
    )
    reports_dir = data_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path = reports_dir / "advanced_strategies.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(
        f"Advanced strategy report: {report_path}\n"
        f"Evaluations: {len(report['evaluations'])}; "
        f"minimum trades: {report['evaluation_design']['minimum_trade_count']}"
    )
    print(f"{'STRATEGY':<24} {'TRADES':>7} {'NET INR':>12} {'AVG R':>8} {'VERDICT'}")
    for item in report["strategy_summary"]:
        print(
            f"{item['strategy_id']:<24} {item['trade_count']:>7} "
            f"{item['net_pnl_inr']:>12} {str(item['expectancy_r']):>8} {item['verdict']}"
        )


if __name__ == "__main__":
    main()
