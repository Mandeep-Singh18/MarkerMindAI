from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from typing import Any

import duckdb

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

TEXT_SUFFIXES = {".cfg", ".ini", ".js", ".json", ".md", ".py", ".toml", ".ts", ".tsx", ".txt", ".yaml", ".yml"}
PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")
KNOWN_TOKEN_PATTERNS = (
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
)
ASSIGNMENT_RE = re.compile(
    r"""(?i)\b(?:api[_-]?(?:key|secret)|client[_-]?secret|access[_-]?token|password)\b"""
    r"""\s*[:=]\s*["']?([A-Za-z0-9_./+=-]{24,})"""
)
PLACEHOLDERS = {"changeme", "change_me", "example", "placeholder", "your_api_key", "your_secret"}


def _status(name: str, state: str, details: dict[str, Any], severity: str = "error") -> dict[str, Any]:
    return {"name": name, "status": state, "severity": severity, "details": details}


def _truthy(value: str | None) -> bool:
    return value is not None and value.strip().lower() in {"1", "true", "yes", "on"}


def _scan_text_for_secret(content: str) -> bool:
    if PRIVATE_KEY_RE.search(content):
        return True
    if any(pattern.search(content) for pattern in KNOWN_TOKEN_PATTERNS):
        return True
    return any(
        match.group(1).strip().lower() not in PLACEHOLDERS
        for match in ASSIGNMENT_RE.finditer(content)
    )


def _workspace_source_files(project_root: Path) -> list[Path]:
    candidates = []
    for folder in (project_root / "backend" / "app", project_root / "backend" / "scripts", project_root / "frontend" / "src", project_root / "docs"):
        if folder.is_dir():
            candidates.extend(path for path in folder.rglob("*") if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES)
    candidates.extend(
        path
        for path in (project_root / "README.md", project_root / "ARCHITECTURE.md", project_root / "KNOWN_LIMITATIONS.md", project_root / "DEVELOPMENT_LOG.md")
        if path.is_file()
    )
    return candidates


def _secret_scan(paths: list[Path]) -> dict[str, Any]:
    scanned = 0
    findings = 0
    for path in paths:
        try:
            if path.stat().st_size > 2_000_000:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        if _scan_text_for_secret(content):
            findings += 1
    return {"scanned_files": scanned, "files_with_secret_patterns": findings}


def scan_tracked_secrets(project_root: Path) -> dict[str, Any]:
    try:
        root_result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=project_root,
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        git_root = Path(root_result.stdout.strip()).resolve()
        project = project_root.resolve()
        project_relative = project.relative_to(git_root)
        tracked_result = subprocess.run(
            ["git", "ls-files", "-z", "--", project_relative.as_posix()],
            cwd=git_root,
            check=True,
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {
            "status": "UNVERIFIED",
            "scanned_files": 0,
            "files_with_secret_patterns": None,
            "reason": type(exc).__name__,
        }

    relative_paths = [item for item in tracked_result.stdout.decode("utf-8", errors="replace").split("\0") if item]
    candidates = []
    for relative in relative_paths:
        path = (git_root / relative).resolve()
        if path.is_relative_to(project) and path.is_file() and path.suffix.lower() in TEXT_SUFFIXES:
            candidates.append(path)
    scan = _secret_scan(candidates)
    if scan["scanned_files"] == 0:
        return {
            "status": "UNVERIFIED",
            **scan,
            "reason": "No text files under the workspace are tracked by the detected Git repository.",
        }
    return {
        "status": "FAIL" if scan["files_with_secret_patterns"] else "PASS",
        **scan,
        "repository_root_matches_workspace": git_root == project,
    }


def check_safety_configuration() -> dict[str, Any]:
    from pydantic import ValidationError

    from app.core.config import Settings

    try:
        runtime_settings = Settings(_env_file=None)
        settings_error = None
    except ValidationError as exc:
        runtime_settings = None
        settings_error = type(exc).__name__
    live_enabled_env = _truthy(os.environ.get("REAL_TRADING_ENABLED"))
    orders_enabled_env = _truthy(os.environ.get("REAL_ORDER_PLACEMENT_ENABLED"))
    paper_disabled_env = os.environ.get("PAPER_TRADING_ONLY", "").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }
    order_enable_rejected = False
    paper_disable_rejected = False
    try:
        Settings.forbid_real_orders_in_phase_1(True)
    except ValueError:
        order_enable_rejected = True
    try:
        Settings.require_paper_only(False)
    except ValueError:
        paper_disable_rejected = True
    fields = {name.lower() for name in Settings.model_fields}
    live_key_fields = sorted(
        name for name in fields if "live" in name and ("key" in name or "secret" in name)
    )
    real_trading_field_present = "real_trading_enabled" in fields
    return {
        "status": "FAIL"
        if (
            runtime_settings is None
            or runtime_settings.paper_trading_only is not True
            or runtime_settings.real_order_placement_enabled is not False
            or live_enabled_env
            or orders_enabled_env
            or paper_disabled_env
            or not order_enable_rejected
            or not paper_disable_rejected
            or live_key_fields
        )
        else "PASS",
        "paper_trading_only_configured": (
            runtime_settings.paper_trading_only if runtime_settings is not None else None
        ),
        "real_order_placement_configured": (
            runtime_settings.real_order_placement_enabled if runtime_settings is not None else None
        ),
        "configuration_validation_error": settings_error,
        "paper_trading_only_code_default": Settings.model_fields["paper_trading_only"].default,
        "real_order_placement_code_default": Settings.model_fields["real_order_placement_enabled"].default,
        "real_order_enable_attempt_rejected": order_enable_rejected,
        "paper_only_disable_attempt_rejected": paper_disable_rejected,
        "real_trading_env_enabled": live_enabled_env,
        "real_order_env_enabled": orders_enabled_env,
        "paper_only_env_disabled": paper_disabled_env,
        "real_trading_setting_absent": not real_trading_field_present,
        "live_trading_key_fields": live_key_fields,
        "demo_credentials_only": all(name not in fields for name in ("delta_live_api_key", "delta_live_api_secret")),
    }


def _mounted_route_inventory(project_root: Path, data_root: Path) -> list[dict[str, Any]]:
    database_path = data_root / "system-audit-routes.db"
    temporary_env = {
        "APP_ENV": "test",
        "DATABASE_URL": f"sqlite:///{database_path}",
        "PARQUET_DATA_DIR": str(data_root),
        "PAPER_TRADING_ONLY": "true",
        "REAL_ORDER_PLACEMENT_ENABLED": "false",
    }
    with patch.dict(os.environ, temporary_env):
        from app.main import app

        routes = []
        for route in app.routes:
            path = getattr(route, "path", None)
            methods = sorted(getattr(route, "methods", ()) or ())
            if path is not None:
                routes.append(
                    {
                        "path": path,
                        "methods": methods,
                        "endpoint": getattr(getattr(route, "endpoint", None), "__name__", ""),
                    }
                )
        app.state.engine.dispose()
    try:
        database_path.unlink(missing_ok=True)
    except OSError:
        pass
    return routes


def check_route_safety(routes: list[dict[str, Any]]) -> dict[str, Any]:
    mutating = {"POST", "PUT", "PATCH", "DELETE"}
    forbidden_names = {
        "place_order",
        "submit_order",
        "create_order",
        "execute_order",
        "set_leverage",
        "update_leverage",
        "modify_leverage",
    }
    forbidden = []
    for route in routes:
        path = route["path"].lower()
        methods = set(route["methods"])
        endpoint = route["endpoint"].lower()
        mutating_path = any(segment in path for segment in ("/orders", "/order", "/leverage"))
        live_path = "/live/" in path or path.endswith("/live")
        if (methods & mutating and (mutating_path or live_path)) or endpoint in forbidden_names:
            forbidden.append({"path": route["path"], "methods": sorted(methods), "endpoint": route["endpoint"]})
    return {
        "status": "PASS" if not forbidden else "FAIL",
        "route_count": len(routes),
        "forbidden_mutation_routes": forbidden,
        "read_only_research_routes_present": any(
            route["path"] == "/api/v1/research/advanced-strategies" and "GET" in route["methods"]
            for route in routes
        )
        and any(route["path"] == "/api/v1/system/audit" and "GET" in route["methods"] for route in routes),
    }


def check_data_integrity(data_root: Path, database_url: str) -> dict[str, Any]:
    from app.core.config import Settings
    from app.services.data_quality_service import DataQualityService

    settings = Settings(_env_file=None, parquet_data_dir=str(data_root))
    report = DataQualityService(settings).get_full_quality_report()
    series = report["series"]
    duplicates = sum(item["duplicate_count"] for item in series)
    invalid = sum(item["ohlc_failure_count"] + item["non_aligned_count"] for item in series)
    non_finite_rows = 0
    for exchange_dir in (data_root / "processed").iterdir() if (data_root / "processed").is_dir() else []:
        if not exchange_dir.is_dir():
            continue
        for parquet in exchange_dir.rglob("*.parquet"):
            connection = duckdb.connect(database=":memory:")
            try:
                count = connection.execute(
                    """
                    SELECT COUNT(*) FROM read_parquet(?)
                    WHERE NOT isfinite(open) OR NOT isfinite(high) OR NOT isfinite(low)
                       OR NOT isfinite(close) OR NOT isfinite(volume)
                    """,
                    [str(parquet)],
                ).fetchone()[0]
            finally:
                connection.close()
            non_finite_rows += int(count)
    invalid += non_finite_rows

    wrong_separation = []
    for item in series:
        exchange, symbol = item["exchange"], item["symbol"]
        if exchange == "delta_india" and symbol not in {"BTCUSD", "XAUTUSD"}:
            wrong_separation.append(f"{exchange}:{symbol}")
        if exchange == "binance_usdm" and not symbol.endswith("USDT"):
            wrong_separation.append(f"{exchange}:{symbol}")

    db_rows: list[tuple[str, str, int]] = []
    sqlite_path: Path | None = None
    if database_url.startswith("sqlite:///"):
        raw_path = database_url.removeprefix("sqlite:///")
        sqlite_path = Path(raw_path)
        if not sqlite_path.is_absolute():
            sqlite_path = (BACKEND_DIR / sqlite_path).resolve()
    if sqlite_path is not None and sqlite_path.is_file():
        uri = f"file:{sqlite_path.as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as connection:
            table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ohlcv_candles'"
            ).fetchone()
            if table:
                db_rows = connection.execute(
                    "SELECT exchange, symbol, COUNT(*) FROM ohlcv_candles GROUP BY exchange, symbol"
                ).fetchall()
    for exchange, symbol, _count in db_rows:
        if (exchange == "delta_india" and symbol not in {"BTCUSD", "XAUTUSD"}) or (
            exchange == "binance_usdm" and not symbol.endswith("USDT")
        ):
            wrong_separation.append(f"database:{exchange}:{symbol}")

    xaut_series = [item for item in series if item["exchange"] == "delta_india" and item["symbol"] == "XAUTUSD"]
    xaut_gaps = [
        {
            "timeframe": item["timeframe"],
            "gap_count": item["missing_gap_count"],
            "missing_bars": item["total_missing_bars"],
            "earliest_utc": item["earliest_utc"],
            "latest_utc": item["latest_utc"],
            "sample": item["gaps_sample"],
        }
        for item in xaut_series
    ]
    return {
        "status": "FAIL" if duplicates or invalid or wrong_separation else "PASS",
        "processed_series_count": len(series),
        "duplicates": duplicates,
        "invalid_or_non_aligned_rows": invalid,
        "non_finite_rows": non_finite_rows,
        "delta_binance_separation_status": "FAIL" if wrong_separation else "PASS",
        "separation_violations": wrong_separation,
        "database_exchange_symbol_rows": [
            {"exchange": exchange, "symbol": symbol, "candle_count": count}
            for exchange, symbol, count in db_rows
        ],
        "xautusd_delta_gaps": xaut_gaps,
        "xautusd_gap_status": "PASS" if xaut_series and all(item["missing_gap_count"] == 0 for item in xaut_series) else (
            "WARN" if xaut_series else "UNVERIFIED"
        ),
    }


def check_ledger_isolation() -> dict[str, Any]:
    from app.storage.models import Base

    groups = {
        "strategy_phase6": {"signal_journal"},
        "backtest_phase7": {"risk_rejection_journal", "backtest_runs"},
        "paper_phase8": {"paper_orders", "paper_positions", "paper_trades", "paper_equity_snapshots", "execution_journal"},
        "mentor_phase9": {"mentor_sessions", "mentor_predictions", "user_trade_ideas", "mentor_mistakes"},
        "ml_phase10": {"model_registry", "model_evaluations", "prediction_journal", "drift_alerts"},
        "scalping_phase11": {"scalp_runs", "scalp_orders", "scalp_trades", "scalp_evaluations"},
    }
    table_group = {table: group for group, tables in groups.items() for table in tables}
    missing = sorted(table for table in table_group if table not in Base.metadata.tables)
    overlaps = []
    foreign_key_violations = []
    for table in Base.metadata.tables.values():
        source_group = table_group.get(table.name)
        if source_group is None:
            continue
        for foreign_key in table.foreign_keys:
            target_table = foreign_key.column.table.name
            target_group = table_group.get(target_table)
            if target_group is not None and source_group != target_group:
                foreign_key_violations.append(
                    {"source": table.name, "target": target_table}
                )
    table_names = list(table_group)
    for index, name in enumerate(table_names):
        for other in table_names[index + 1 :]:
            if name == other:
                overlaps.append(name)
    return {
        "status": "FAIL" if missing or overlaps or foreign_key_violations else "PASS",
        "missing_expected_tables": missing,
        "cross_ledger_foreign_keys": foreign_key_violations,
        "overlapping_table_names": overlaps,
        "table_counts": {
            group: len(tables)
            for group, tables in groups.items()
        },
        "scalping_foreign_keys_stay_in_scalp_tables": not any(
            row["source"].startswith("scalp_") and not row["target"].startswith("scalp_")
            for row in foreign_key_violations
        ),
    }


def check_decimal_contract_math() -> dict[str, Any]:
    from app.core.config import Settings
    from app.risk.margin_calculator import ContractSpecDecimal
    from app.risk.risk_gate import RiskPolicy
    from app.services.risk_backtest_service import default_fallback_spec
    from app.strategies.advanced import ADVANCED_STRATEGIES

    settings = Settings(_env_file=None)
    policy = RiskPolicy()
    expected = {
        "BTCUSD": (27, Decimal("0.001"), Decimal("200"), Decimal("0.25"), 8),
        "XAUTUSD": (131253, Decimal("0.001"), Decimal("100"), Decimal("0.50"), 4),
    }
    mismatches = []
    for symbol, values in expected.items():
        spec = default_fallback_spec(symbol)
        actual = (
            spec.exchange_product_id,
            spec.contract_value,
            spec.max_leverage,
            spec.base_maintenance_margin_pct,
            spec.funding_interval_hours,
        )
        if actual != values or not isinstance(spec.contract_value, Decimal):
            mismatches.append(symbol)
    checks = {
        "usd_to_inr": str(policy.usd_to_inr),
        "gst_rate": str(policy.gst_rate),
        "fee_includes_gst": policy.fee_includes_gst,
        "settings_usd_to_inr": str(Decimal(str(settings.usd_to_inr_delta))),
        "settings_gst_rate": str(Decimal(str(settings.gst_rate))),
        "settings_fee_includes_gst": settings.fee_includes_gst,
        "contracts_match_delta_india_specs": not mismatches,
        "xaut_leverage_cap_preserved": default_fallback_spec("XAUTUSD").max_leverage == Decimal("100"),
        "advanced_candidates_remain_experimental": all(candidate.experimental for candidate in (cls() for cls in ADVANCED_STRATEGIES)),
    }
    expected_values = (
        checks["usd_to_inr"] == "85"
        and checks["gst_rate"] == "0.18"
        and checks["fee_includes_gst"] is False
        and checks["settings_usd_to_inr"] == "85.0"
        and checks["settings_gst_rate"] == "0.18"
        and checks["settings_fee_includes_gst"] is False
    )
    checks["status"] = "PASS" if expected_values and not mismatches and checks["advanced_candidates_remain_experimental"] else "FAIL"
    checks["contract_mismatches"] = mismatches
    return checks


def _markdown_report(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 12 System Audit",
        "",
        f"- Overall: **{report['overall_status']}**",
        f"- Checked at (UTC): `{report['checked_at_utc']}`",
        "",
        "## Checks",
        "",
        "| Check | Status | Severity |",
        "|---|---|---|",
    ]
    for check in report["checks"]:
        lines.append(f"| `{check['name']}` | **{check['status']}** | {check['severity']} |")
    lines.extend(["", "## Data Integrity", ""])
    data = report["data_integrity"]
    lines.extend(
        [
            f"- Processed series: {data['processed_series_count']}",
            f"- Duplicate candles: {data['duplicates']}",
            f"- Invalid/non-aligned/non-finite rows: {data['invalid_or_non_aligned_rows']}",
            f"- Delta/Binance separation: **{data['delta_binance_separation_status']}**",
            f"- XAUTUSD gap status: **{data['xautusd_gap_status']}**",
            "",
            "### XAUTUSD Delta gaps by timeframe",
            "",
            "| Timeframe | Gap ranges | Missing bars | Coverage UTC |",
            "|---|---:|---:|---|",
        ]
    )
    for gap in data["xautusd_delta_gaps"]:
        lines.append(
            f"| {gap['timeframe']} | {gap['gap_count']} | {gap['missing_bars']} | "
            f"{gap['earliest_utc']} → {gap['latest_utc']} |"
        )
    tracked = report["tracked_secret_scan"]
    workspace = report["workspace_secret_scan"]
    lines.extend(
        [
            "",
            "## Security details",
            "",
            f"- Mounted route audit: **{report['route_audit']['status']}** "
            f"({report['route_audit']['route_count']} routes; "
            f"{len(report['route_audit']['forbidden_mutation_routes'])} forbidden mutators)",
            f"- Tracked-file secret scan: **{tracked['status']}** "
            f"({tracked['scanned_files']} text files scanned; "
            f"{tracked['files_with_secret_patterns']} candidate findings)",
            f"- Workspace source scan: **{workspace['status']}** "
            f"({workspace['scanned_files']} text files scanned; "
            f"{workspace['files_with_secret_patterns']} candidate findings)",
            "",
            "Secret values are never included in this report. `UNVERIFIED` is not a pass.",
            "",
        ]
    )
    return "\n".join(lines)


def perform_audit(project_root: Path, backend_dir: Path, data_root: Path, database_url: str) -> dict[str, Any]:
    from app.core.config import Settings

    env_values = {
        "REAL_TRADING_ENABLED": _truthy(os.environ.get("REAL_TRADING_ENABLED")),
        "REAL_ORDER_PLACEMENT_ENABLED": _truthy(os.environ.get("REAL_ORDER_PLACEMENT_ENABLED")),
        "PAPER_TRADING_ONLY_DISABLED": os.environ.get("PAPER_TRADING_ONLY", "").strip().lower()
        in {"0", "false", "no", "off"},
    }
    safety = check_safety_configuration()
    tracked = scan_tracked_secrets(project_root)
    workspace = _secret_scan(_workspace_source_files(project_root))
    if workspace["files_with_secret_patterns"]:
        workspace_status = "FAIL"
    elif workspace["scanned_files"] == 0:
        workspace_status = "UNVERIFIED"
    else:
        workspace_status = "PASS"
    workspace["status"] = workspace_status

    with tempfile.TemporaryDirectory(prefix="marketmind-audit-") as temporary:
        routes = _mounted_route_inventory(project_root, Path(temporary))
    route_audit = check_route_safety(routes)
    data = check_data_integrity(data_root, database_url)
    ledgers = check_ledger_isolation()
    decimals = check_decimal_contract_math()
    checks = [
        _status("paper_trading_only", safety["status"], safety),
        _status("no_live_orders_or_leverage_mutation", route_audit["status"], route_audit),
        _status("tracked_secret_scan", tracked["status"], tracked),
        _status("workspace_secret_scan", workspace["status"], workspace),
        _status("data_integrity_and_exchange_separation", data["status"], data),
        _status(
            "xautusd_gap_report",
            data["xautusd_gap_status"],
            {"xautusd_delta_gaps": data["xautusd_delta_gaps"]},
            severity="warning",
        ),
        _status("ledger_isolation", ledgers["status"], ledgers),
        _status("decimal_contract_math", decimals["status"], decimals),
    ]
    blocking = any(check["status"] in {"FAIL", "UNVERIFIED"} and check["severity"] == "error" for check in checks)
    warnings = any(check["status"] == "WARN" for check in checks)
    report = {
        "audit_version": "1.0",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "overall_status": "FAIL" if blocking else "PASS_WITH_WARNINGS" if warnings else "PASS",
        "environment_flags": env_values,
        "checks": checks,
        "route_audit": route_audit,
        "tracked_secret_scan": tracked,
        "workspace_secret_scan": workspace,
        "data_integrity": data,
        "ledger_isolation": ledgers,
        "decimal_contract_math": decimals,
        "paper_trading_only": safety["paper_trading_only_code_default"],
        "real_order_placement_enabled": safety["real_order_placement_code_default"],
        "real_trading_enabled": False,
        "data_root": str(data_root),
    }
    return report


def main() -> int:
    from app.core.config import Settings

    parser = argparse.ArgumentParser(description="Run MarketMind AI Phase 12 safety and data audit.")
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    settings = Settings(_env_file=(BACKEND_DIR / ".env", PROJECT_ROOT / ".env"))
    data_root = args.data_root or settings.parquet_root
    if not data_root.is_absolute():
        data_root = (BACKEND_DIR / data_root).resolve()
    reports_dir = args.output_dir or (data_root / "reports")
    report = perform_audit(PROJECT_ROOT, BACKEND_DIR, data_root, settings.database_url)
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / "phase12_audit.json"
    markdown_path = reports_dir / "phase12_audit.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    markdown_path.write_text(_markdown_report(report), encoding="utf-8")

    print(f"Overall: {report['overall_status']}")
    for check in report["checks"]:
        print(f"{check['status']:<12} {check['name']}")
    print(f"JSON: {json_path}")
    print(f"Markdown: {markdown_path}")
    return 0 if report["overall_status"] in {"PASS", "PASS_WITH_WARNINGS"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
