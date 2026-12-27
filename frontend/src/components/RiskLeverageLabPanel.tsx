"use client";

import React, { useEffect, useState } from "react";
import {
  BacktestRunItem,
  fetchBacktestRuns,
  fetchRiskRejections,
  RiskRejectionItem,
} from "@/lib/api";

const LEVERAGES = [25, 50, 75, 100, 125, 150, 175, 200];

export function RiskLeverageLabPanel() {
  const [runs, setRuns] = useState<BacktestRunItem[]>([]);
  const [rejections, setRejections] = useState<RiskRejectionItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        setError(null);
        const [r, rej] = await Promise.all([fetchBacktestRuns(), fetchRiskRejections()]);
        if (active) {
          setRuns(r.runs);
          setRejections(rej.records);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load risk/backtest data.");
        }
      }
    };
    load();
    return () => {
      active = false;
    };
  }, []);

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
              Risk &amp; Leverage Lab
            </h3>
            <span className="rounded border border-amber-500/40 bg-amber-950/50 px-2 py-0.5 text-[10px] font-bold uppercase text-amber-300">
              Paper Trading Only
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            ₹9,000 placeholder &middot; 0.25% risk/trade &middot; 1.0% daily loss cap &middot; 0.50% combined open risk &middot;
            25x default baseline &middot; 18% GST conservative (`USD_TO_INR_DELTA=85`).
          </p>
        </div>
      </div>

      <div className="mt-3 grid grid-cols-1 gap-2 text-[11px] sm:grid-cols-2">
        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
          <div className="font-semibold text-white">BTCUSD Leverage Limits (Max 200x, 8h funding)</div>
          <div className="mt-1.5 flex flex-wrap gap-1 font-mono text-[10px]">
            {LEVERAGES.map((l) => (
              <span
                key={l}
                className={
                  l === 25
                    ? "rounded border border-emerald-500/60 bg-emerald-950/60 px-1.5 py-0.5 text-emerald-300"
                    : "rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-slate-300"
                }
              >
                {l}x
              </span>
            ))}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
          <div className="font-semibold text-white">XAUTUSD Leverage Limits (Max 100x, 4h funding)</div>
          <div className="mt-1.5 flex flex-wrap gap-1 font-mono text-[10px]">
            {LEVERAGES.map((l) =>
              l <= 100 ? (
                <span
                  key={l}
                  className={
                    l === 25
                      ? "rounded border border-emerald-500/60 bg-emerald-950/60 px-1.5 py-0.5 text-emerald-300"
                      : "rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-slate-300"
                  }
                >
                  {l}x
                </span>
              ) : (
                <span
                  key={l}
                  className="rounded border border-rose-900/60 bg-rose-950/30 px-1.5 py-0.5 text-rose-300/70 line-through"
                  title="UNSUPPORTED_EXCHANGE_LEVERAGE"
                >
                  {l}x
                </span>
              )
            )}
          </div>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {runs.length > 0 ? (
        <div className="mt-4 overflow-x-auto">
          <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Saved Historical Backtest Runs (Never Mixed With Live Paper)
          </h4>
          <table className="w-full text-left text-xs text-slate-300">
            <thead className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-500">
              <tr>
                <th className="py-1.5 pr-3">Symbol / TF</th>
                <th className="py-1.5 pr-3">Mode</th>
                <th className="py-1.5 pr-3">Lev</th>
                <th className="py-1.5 pr-3">Net P&amp;L</th>
                <th className="py-1.5 pr-3">Max DD</th>
                <th className="py-1.5 pr-3">Trades / Rej / Liq</th>
                <th className="py-1.5 pr-3">Sharpe</th>
                <th className="py-1.5">RoR (50% DD)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70 font-mono text-[11px]">
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="py-1.5 pr-3 text-white">{r.symbol} {r.timeframe}</td>
                  <td className="py-1.5 pr-3 text-slate-400">{r.sizing_mode}</td>
                  <td className="py-1.5 pr-3">
                    {r.supported_leverage ? `${r.leverage}x` : (
                      <span className="text-[10px] text-rose-300">UNSUPPORTED ({r.leverage}x)</span>
                    )}
                  </td>
                  <td className="py-1.5 pr-3">₹{r.net_pnl_inr} ({r.net_pnl_pct}%)</td>
                  <td className="py-1.5 pr-3">{r.max_drawdown_pct}%</td>
                  <td className="py-1.5 pr-3">{r.trades_count} / {r.rejections_count} / {r.liquidations_count}</td>
                  <td className="py-1.5 pr-3">{r.sharpe_ratio ?? "—"}</td>
                  <td className="py-1.5">{r.metrics.ruin_prob_50pct != null ? `${r.metrics.ruin_prob_50pct}%` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="mt-3 text-xs text-slate-500">
          No historical backtest runs saved yet. Run POST /api/v1/backtest/run to populate.
        </p>
      )}

      {rejections.length > 0 && (
        <div className="mt-4 border-t border-slate-800 pt-3">
          <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Recent Risk Gate Evaluations
          </h4>
          <ul className="space-y-1 text-[10px] text-slate-300 font-mono">
            {rejections.slice(0, 5).map((rej) => (
              <li key={rej.id} className="rounded border border-slate-800/80 bg-slate-950/60 px-2.5 py-1.5">
                <span className={rej.approved ? "text-emerald-300 font-bold" : "text-rose-300 font-bold"}>
                  {rej.approved ? "APPROVED" : "REJECTED"}
                </span>{" "}
                {rej.symbol} {rej.side} @ {rej.leverage}x ({rej.sizing_mode}) &middot; SL {rej.stop_loss_distance_pct}%
                {rej.liquidation_distance_pct ? ` / Liq ${rej.liquidation_distance_pct}%` : ""}
                {rej.rejection_reasons.length > 0 ? ` — ${rej.rejection_reasons[0]}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
