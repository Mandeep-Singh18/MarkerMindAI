"use client";

import React from "react";
import type {
  BenchmarkHealthResponse,
  BenchmarkOverviewResponse,
} from "@/lib/api";

interface BenchmarkPanelProps {
  overview: BenchmarkOverviewResponse | null;
  health: BenchmarkHealthResponse | null;
  error: string | null;
}

function fmtNum(val: string | number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || val === "") return "—";
  const n = Number(val);
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function BenchmarkPanel({
  overview,
  health,
  error,
}: BenchmarkPanelProps) {
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
              Exchange &amp; Feed Benchmark
            </h3>
            <span className="rounded border border-sky-500/40 bg-sky-950/60 px-2 py-0.5 text-[10px] font-semibold uppercase text-sky-300">
              Binance Public Read-Only
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Separate exchange identities &mdash; OHLCV data is{" "}
            <strong className="text-slate-200">never merged</strong> between Delta India and Binance USD-M.
          </p>
        </div>

        {health && (
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 font-mono text-slate-300">
              Delta: {health.exchanges.delta_india.status.toUpperCase()} ({health.exchanges.delta_india.latency_ms ?? "—"}ms)
            </span>
            <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 font-mono text-slate-300">
              Binance: {health.exchanges.binance_usdm.status.toUpperCase()} ({health.exchanges.binance_usdm.latency_ms ?? "—"}ms)
            </span>
          </div>
        )}
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          Benchmark warning: {error}
        </div>
      )}

      {overview && (
        <>
          <div className="mt-3 rounded-lg border border-amber-600/40 bg-amber-950/30 px-3 py-2 text-[11px] text-amber-200">
            <strong className="font-mono uppercase">{overview.gold_basis_warning}:</strong>{" "}
            {overview.gold_basis_explanation}
          </div>

          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Comparison</th>
                  <th className="py-2 pr-3">Delta Mark</th>
                  <th className="py-2 pr-3">Binance Mark</th>
                  <th className="py-2 pr-3">Basis (bps)</th>
                  <th className="py-2 pr-3">Spread bps (D / B)</th>
                  <th className="py-2 pr-3">Funding Ann. % (D / B)</th>
                  <th className="py-2 pr-3">Corr (overlap)</th>
                  <th className="py-2 pr-3">Skew (s)</th>
                  <th className="py-2">Flags</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono">
                {overview.comparisons.map((row) => (
                  <tr key={`${row.primary_instrument_id}-${row.secondary_instrument_id}`}>
                    <td className="py-2.5 pr-3 font-sans">
                      <div className="font-semibold text-white">
                        {row.primary_instrument_id.split(":")[1]} vs {row.secondary_instrument_id.split(":")[1]}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        {row.primary_instrument_id} / {row.secondary_instrument_id}
                      </div>
                    </td>
                    {!row.available ? (
                      <td colSpan={8} className="py-2.5 text-slate-400">
                        Unavailable: {row.unavailable_reason}
                      </td>
                    ) : (
                      <>
                        <td className="py-2.5 pr-3 text-slate-100">${fmtNum(row.delta_mark_price, 2)}</td>
                        <td className="py-2.5 pr-3 text-slate-100">${fmtNum(row.binance_mark_price, 2)}</td>
                        <td className="py-2.5 pr-3 font-semibold text-sky-300">
                          {row.basis_bps ? `${fmtNum(row.basis_bps, 2)} bps` : "—"}
                        </td>
                        <td className="py-2.5 pr-3">
                          {fmtNum(row.delta_spread_bps, 2)} / {fmtNum(row.binance_spread_bps, 2)}
                        </td>
                        <td className="py-2.5 pr-3">
                          {fmtNum(row.delta_funding_annualized_pct, 2)}% / {fmtNum(row.binance_funding_annualized_pct, 2)}%
                        </td>
                        <td className="py-2.5 pr-3">
                          {row.close_price_correlation !== null
                            ? `${row.close_price_correlation.toFixed(4)} (${row.overlapping_candle_count})`
                            : `— (${row.overlapping_candle_count})`}
                        </td>
                        <td className={`py-2.5 pr-3 ${row.skew_exceeds_threshold ? "text-amber-300 font-semibold" : "text-slate-400"}`}>
                          {fmtNum(row.timestamp_skew_seconds, 2)}s
                        </td>
                        <td className="py-2.5 font-sans">
                          {row.flags.length === 0 ? (
                            <span className="text-[10px] text-emerald-300">OK</span>
                          ) : (
                            <div className="flex flex-wrap gap-1">
                              {row.flags.map((flag) => (
                                <span
                                  key={flag}
                                  className="rounded border border-amber-600/40 bg-amber-950/50 px-1.5 py-0.5 font-mono text-[9px] text-amber-200"
                                >
                                  {flag}
                                </span>
                              ))}
                            </div>
                          )}
                        </td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
