"""CLI report generator for MarketMind AI data quality & missing-candle gaps."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import get_settings
from app.services.data_quality_service import DataQualityService


def main() -> None:
    parser = argparse.ArgumentParser(description="MarketMind AI — Data Quality & Gap Report")
    parser.add_argument("--json", action="store_true", help="Output full JSON instead of summary table")
    parser.add_argument("--gaps-symbol", default="XAUTUSD", help="Symbol for detailed gap breakdown")
    parser.add_argument("--gaps-timeframe", default="15m", help="Timeframe for detailed gap breakdown")
    args = parser.parse_args()

    settings = get_settings()
    service = DataQualityService(settings)
    report = service.get_full_quality_report()

    if args.json:
        print(json.dumps(report, indent=2))
        return

    print(
        f"{'EXCHANGE':<13} {'SYMBOL':<9} {'TF':<4} {'BARS':>6} {'DUP':>4} {'BAD':>4} "
        f"{'ALIGN':>5} {'GAPS':>5} {'MISS':>5} {'WKND':>4} {'STATUS':<7} {'EARLIEST UTC':<22} {'LATEST UTC':<22}"
    )
    print("-" * 124)
    for s in report["series"]:
        early = (s["earliest_utc"] or "-")[:19]
        late = (s["latest_utc"] or "-")[:19]
        print(
            f"{s['exchange']:<13} {s['symbol']:<9} {s['timeframe']:<4} "
            f"{s['total_bars']:>6} {s['duplicate_count']:>4} {s['ohlc_failure_count']:>4} "
            f"{s['non_aligned_count']:>5} {s['missing_gap_count']:>5} {s['total_missing_bars']:>5} "
            f"{s['weekend_gap_count']:>4} {s['staleness_status']:<7} {early:<22} {late:<22}"
        )

    gap_detail = service.get_gaps(symbol=args.gaps_symbol, timeframe=args.gaps_timeframe)
    print(f"\nDetailed Gaps for delta_india:{gap_detail['symbol']} ({gap_detail['timeframe']}):")
    if gap_detail["gap_count"] == 0:
        print(
            f"  0 gaps found across {gap_detail['total_bars']} bars "
            f"({gap_detail['earliest_utc']} -> {gap_detail['latest_utc']})."
        )
    else:
        for g in gap_detail["gaps"][:15]:
            print(
                f"  MISSING {g['missing_bars']} bars ({g['duration_minutes']} min) | "
                f"UTC: {g['start_utc']} -> {g['end_utc']} | "
                f"IST: {g['start_ist']} -> {g['end_ist']} | weekend={g['crosses_weekend']}"
            )


if __name__ == "__main__":
    main()
