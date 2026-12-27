from __future__ import annotations

from typing import Any


def evaluate_promotion(
    challenger: dict[str, Any],
    champion: dict[str, Any] | None,
    *,
    minimum_trades: int = 100,
    max_drawdown_pct: float = 20.0,
    drawdown_tolerance_pct: float = 1.0,
) -> dict[str, Any]:
    """Return a deterministic promotion decision and every measured gate value."""
    reasons: list[dict[str, Any]] = []
    trade_count = int(challenger.get("trade_count", 0))
    if trade_count < minimum_trades:
        return {
            "verdict": "HOLD_INSUFFICIENT_SAMPLE",
            "promoted": False,
            "reasons": [
                {
                    "check": "minimum_sample_size",
                    "passed": False,
                    "observed": trade_count,
                    "required": minimum_trades,
                    "message": f"Only {trade_count} trades; {minimum_trades} required.",
                }
            ],
        }

    checks = [
        ("out_of_sample", bool(challenger.get("out_of_sample_validated", False)), challenger.get("out_of_sample_validated"), True),
        ("positive_expectancy", float(challenger.get("expectancy_r", 0.0)) > 0, challenger.get("expectancy_r"), "> 0 R"),
        ("profit_factor", challenger.get("profit_factor") is not None and float(challenger["profit_factor"]) > 1.0, challenger.get("profit_factor"), "> 1.0"),
        ("maximum_drawdown", float(challenger.get("max_drawdown_pct", float("inf"))) <= max_drawdown_pct, challenger.get("max_drawdown_pct"), f"<= {max_drawdown_pct}%"),
    ]
    if champion is not None:
        checks.append(
            (
                "brier_not_worse",
                float(challenger.get("brier_score", float("inf"))) <= float(champion.get("brier_score", float("inf"))),
                challenger.get("brier_score"),
                f"<= champion {champion.get('brier_score')}",
            )
        )
        champion_dd = float(champion.get("max_drawdown_pct", 0.0))
        challenger_dd = float(challenger.get("max_drawdown_pct", float("inf")))
        dd_limit = champion_dd + drawdown_tolerance_pct
        checks.append(("drawdown_not_worse", challenger_dd <= dd_limit, challenger_dd, f"<= champion {champion_dd} + {drawdown_tolerance_pct}pp"))
    reasons.extend(
        {
            "check": name,
            "passed": passed,
            "observed": observed,
            "required": required,
            "message": f"{name}: observed {observed}; required {required}.",
        }
        for name, passed, observed, required in checks
    )
    passed = all(item["passed"] for item in reasons)
    return {
        "verdict": "PROMOTE" if passed else "REJECT",
        "promoted": passed,
        "reasons": reasons,
    }
