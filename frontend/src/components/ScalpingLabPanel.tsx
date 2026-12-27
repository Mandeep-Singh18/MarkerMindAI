"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  fetchScalpingCompare,
  fetchScalpingRuns,
  runScalpingExperiment,
  ScalpingCompareResponse,
  ScalpingModeResult,
  ScalpingRunItem,
} from "@/lib/api";

const STRATEGIES = [
  { id: "scalp_momentum_burst", label: "Momentum Burst v0.1.0" },
  { id: "scalp_micro_reversion", label: "Micro Reversion v0.1.0" },
];

function showMoney(value?: string): string {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return `₹${Number(value).toFixed(2)}`;
}

function showPercent(value?: number | null): string {
  return value == null || !Number.isFinite(value) ? "—" : `${value.toFixed(2)}%`;
}

function ModeMetrics({ result }: { result: ScalpingModeResult | null }) {
  if (!result) {
    return <span className="text-slate-500">No saved evaluation</span>;
  }
  if (!result.supported_leverage) {
    return (
      <span className="font-semibold text-rose-300">
        UNSUPPORTED_EXCHANGE_LEVERAGE
      </span>
    );
  }
  const metrics = result.metrics;
  return (
    <div className="space-y-0.5">
      <div>Fees+GST {showMoney(metrics.total_fees_gst_inr)}</div>
      <div>Fee drag {showPercent(metrics.fee_gst_drag_pct_of_gross_profit)}</div>
      <div>Net P&amp;L {showMoney(metrics.net_pnl_inr)}</div>
      <div>Liq {showPercent(metrics.liquidation_frequency_pct)}</div>
      <div>Trades {metrics.trade_count ?? "—"}</div>
      <div className="text-[10px] text-amber-300">{result.verdict}</div>
    </div>
  );
}

export function ScalpingLabPanel() {
  const [symbol, setSymbol] = useState<"BTCUSD" | "XAUTUSD">("BTCUSD");
  const [strategyId, setStrategyId] = useState(STRATEGIES[0].id);
  const [sizingMode, setSizingMode] = useState<"risk_sized" | "fixed_margin_test">(
    "fixed_margin_test"
  );
  const [comparison, setComparison] = useState<ScalpingCompareResponse | null>(null);
  const [runs, setRuns] = useState<ScalpingRunItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastRunId, setLastRunId] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    try {
      setError(null);
      const [runResponse, compareResponse] = await Promise.all([
        fetchScalpingRuns(),
        fetchScalpingCompare(symbol, sizingMode, strategyId),
      ]);
      setRuns(runResponse.runs);
      setComparison(compareResponse);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load sandbox results.");
    } finally {
      setLoading(false);
    }
  }, [symbol, sizingMode, strategyId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const result = await runScalpingExperiment({ symbol });
      setLastRunId(result.run_id);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sandbox run failed.");
    } finally {
      setRunning(false);
    }
  };

  return (
    <section className="rounded-xl border border-rose-800/70 bg-slate-900/90 p-5">
      <div className="rounded-lg border border-rose-600/50 bg-rose-950/50 px-3 py-2 text-xs font-bold tracking-wide text-rose-200">
        EXPERIMENTAL 1m SANDBOX — QUARANTINED FROM 25x CORE PAPER ENGINE
      </div>

      <div className="mt-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-100">
              1m Scalping Lab
            </h3>
            {comparison?.fidelity ? (
              <span className="rounded border border-sky-700/70 bg-sky-950/50 px-2 py-0.5 font-mono text-[10px] text-sky-200">
                {comparison.fidelity}
              </span>
            ) : (
              <span className="rounded border border-slate-700 px-2 py-0.5 text-[10px] text-slate-400">
                NO SAVED RUN
              </span>
            )}
            {symbol === "XAUTUSD" && (
              <span className="rounded border border-amber-700/70 bg-amber-950/50 px-2 py-0.5 font-mono text-[10px] text-amber-200">
                SMALL_SAMPLE_WARNING
              </span>
            )}
          </div>
          <p className="mt-1 max-w-3xl text-[11px] text-slate-400">
            Historical research only. 18% GST, USD/INR 85, fees exclude GST; no orders,
            no core ledger writes, and no Phase 10 registry access. Candle-only fills
            require trade-through, but remain low fidelity.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={symbol}
            onChange={(event) => setSymbol(event.target.value as "BTCUSD" | "XAUTUSD")}
            className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
            aria-label="Scalping symbol"
          >
            <option value="BTCUSD">BTCUSD</option>
            <option value="XAUTUSD">XAUTUSD</option>
          </select>
          <select
            value={strategyId}
            onChange={(event) => setStrategyId(event.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
            aria-label="Experimental strategy"
          >
            {STRATEGIES.map((strategy) => (
              <option key={strategy.id} value={strategy.id}>
                {strategy.label}
              </option>
            ))}
          </select>
          <select
            value={sizingMode}
            onChange={(event) =>
              setSizingMode(event.target.value as "risk_sized" | "fixed_margin_test")
            }
            className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
            aria-label="Sizing mode"
          >
            <option value="fixed_margin_test">Fixed-margin stress</option>
            <option value="risk_sized">Risk-sized</option>
          </select>
          <button
            onClick={handleRun}
            disabled={running}
            className="rounded border border-rose-500/60 bg-rose-950/60 px-3 py-1.5 text-xs font-semibold text-rose-100 hover:bg-rose-900/70 disabled:opacity-50"
          >
            {running ? "Running isolated research..." : "Run 1m research"}
          </button>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded border border-rose-700/50 bg-rose-950/30 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {symbol === "XAUTUSD" && (
        <p className="mt-2 text-[10px] text-amber-300">
          XAUTUSD max leverage is 100x; 125x–200x scenarios are explicitly unsupported and
          are never clamped.
        </p>
      )}

      {lastRunId && (
        <p className="mt-2 font-mono text-[10px] text-slate-500">
          Latest run: {lastRunId}
        </p>
      )}

      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[880px] text-left text-[10px] text-slate-300">
          <thead className="border-b border-slate-800 uppercase tracking-wider text-slate-500">
            <tr>
              <th className="py-2 pr-3">Leverage</th>
              <th className="py-2 pr-3">Maker-first</th>
              <th className="py-2 pr-3">Taker-only</th>
              <th className="py-2">Hybrid</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70 font-mono">
            {comparison?.comparisons.map((row) => (
              <tr key={row.leverage}>
                <td className="py-2 pr-3 font-semibold text-white">
                  {row.leverage}x
                  {row.status === "UNSUPPORTED_EXCHANGE_LEVERAGE" && (
                    <div className="text-[9px] text-rose-300">UNSUPPORTED</div>
                  )}
                </td>
                <td className="py-2 pr-3 align-top">
                  <ModeMetrics result={row.maker_first} />
                </td>
                <td className="py-2 pr-3 align-top">
                  <ModeMetrics result={row.taker_only} />
                </td>
                <td className="py-2 align-top">
                  <ModeMetrics result={row.hybrid} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {!loading && runs.length === 0 && (
        <p className="mt-2 text-[10px] text-slate-500">
          No sandbox run has been saved. Metrics stay blank until an explicit research run completes.
        </p>
      )}
      {runs.length > 0 && (
        <p className="mt-2 text-[10px] text-slate-500">
          {runs.length} isolated run(s) saved in the scalping namespace. The latest row set is selected by
          symbol, strategy, and sizing mode.
        </p>
      )}
    </section>
  );
}
