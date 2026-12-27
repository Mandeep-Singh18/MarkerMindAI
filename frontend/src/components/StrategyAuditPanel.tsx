"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AdvancedStrategyEvaluation,
  AdvancedStrategyReport,
  fetchAdvancedStrategyReport,
  fetchSystemAuditReport,
  SystemAuditReport,
} from "@/lib/api";

function metric(value: string | number | null | undefined, suffix = ""): string {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return `${Number(value).toFixed(2)}${suffix}`;
}

function badgeClass(status: string): string {
  if (status === "PASS" || status === "PASS_WITH_WARNINGS") {
    return "border-emerald-600/50 bg-emerald-950/50 text-emerald-300";
  }
  if (status === "FAIL") return "border-rose-600/50 bg-rose-950/50 text-rose-300";
  return "border-amber-600/50 bg-amber-950/50 text-amber-300";
}

function StrategyRows({ rows }: { rows: AdvancedStrategyEvaluation[] }) {
  if (!rows.length) {
    return <p className="px-3 py-4 text-xs text-slate-500">No evaluation results.</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[760px] text-left text-[10px]">
        <thead className="text-slate-500">
          <tr>
            <th className="px-2 py-2">Strategy / market</th>
            <th className="px-2 py-2">Net P&amp;L</th>
            <th className="px-2 py-2">PF</th>
            <th className="px-2 py-2">Max DD</th>
            <th className="px-2 py-2">Trades</th>
            <th className="px-2 py-2">Verdict</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800/80 text-slate-300">
          {rows.map((row) => (
            <tr key={`${row.strategy_id}-${row.symbol}-${row.timeframe}`}>
              <td className="px-2 py-2">
                <div className="font-medium text-slate-100">{row.strategy_name} {row.strategy_version}</div>
                <div className="text-slate-500">{row.symbol} · {row.timeframe}</div>
              </td>
              <td className="px-2 py-2">{metric(row.metrics.net_pnl_inr)}</td>
              <td className="px-2 py-2">{metric(row.metrics.profit_factor)}</td>
              <td className="px-2 py-2">{metric(row.metrics.max_drawdown_pct, "%")}</td>
              <td className="px-2 py-2">
                {row.metrics.trades_count}
                {row.sample_size_warning && (
                  <span className="ml-1 font-semibold text-amber-300" title={row.warnings.join(" ")}>
                    SMALL_SAMPLE_WARNING
                  </span>
                )}
              </td>
              <td className="px-2 py-2">{row.verdict}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function StrategyAuditPanel() {
  const [research, setResearch] = useState<AdvancedStrategyReport | null>(null);
  const [audit, setAudit] = useState<SystemAuditReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setError(null);
      const [researchReport, auditReport] = await Promise.all([
        fetchAdvancedStrategyReport(),
        fetchSystemAuditReport(),
      ]);
      setResearch(researchReport);
      setAudit(auditReport);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load research and audit reports.");
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 60000);
    return () => clearInterval(timer);
  }, [load]);

  const evaluations = research?.evaluations ?? [];
  const safetyChecks = [
    ["NO LIVE ORDERS", "no_live_orders_or_leverage_mutation"],
    ["LEDGER ISOLATION", "ledger_isolation"],
    ["DECIMAL MATH", "decimal_contract_math"],
    ["PAPER TRADING ONLY", "paper_trading_only"],
  ] as const;

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
            Strategy Laboratory &amp; System Audit
          </h3>
          <p className="mt-1 text-xs text-slate-400">
            Experimental candidates remain disabled in the core paper baseline; reports contain only measured results.
          </p>
        </div>
        <span className={`rounded-full border px-2.5 py-1 text-[10px] font-bold ${badgeClass(audit?.overall_status ?? "NOT_RUN")}`}>
          AUDIT {audit?.overall_status ?? "NOT_RUN"}
        </span>
      </div>

      {error && (
        <p className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          Research/audit report error: {error}
        </p>
      )}

      <div className="mt-4 flex flex-wrap gap-2">
        {safetyChecks.map(([label, name]) => {
          const status = audit?.checks.find((check) => check.name === name)?.status ?? "UNVERIFIED";
          return (
            <span key={name} className={`rounded border px-2 py-1 text-[9px] font-bold ${badgeClass(status)}`}>
              {label}: {status}
            </span>
          );
        })}
      </div>

      {research?.message && (
        <p className="mt-3 text-xs text-slate-500">{research.message}</p>
      )}
      <div className="mt-4 space-y-3">
        <div className="rounded-lg border border-slate-800 bg-slate-950/40">
          <h4 className="px-3 pt-3 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
            Core Strategies
          </h4>
          <StrategyRows rows={evaluations.filter((row) => row.strategy_type === "CORE")} />
        </div>
        <div className="rounded-lg border border-amber-900/50 bg-slate-950/40">
          <h4 className="px-3 pt-3 text-[10px] font-semibold uppercase tracking-wide text-amber-300">
            Experimental Candidates · Out-of-Sample
          </h4>
          <StrategyRows rows={evaluations.filter((row) => row.strategy_type === "EXPERIMENTAL")} />
        </div>
      </div>
      {audit?.checked_at_utc && (
        <p className="mt-3 text-[10px] text-slate-500">Audit checked at {audit.checked_at_utc}</p>
      )}
    </section>
  );
}
