"use client";

import React, { useEffect, useState } from "react";
import { AnalysisOverviewResponse, fetchAnalysisOverview } from "@/lib/api";

function regimeBadgeClass(regime: string): string {
  switch (regime) {
    case "STRONG_UPTREND":
      return "border-emerald-500/50 bg-emerald-950/60 text-emerald-300";
    case "STRONG_DOWNTREND":
      return "border-rose-500/50 bg-rose-950/60 text-rose-300";
    case "VOLATILITY_COMPRESSION":
      return "border-sky-500/50 bg-sky-950/60 text-sky-300";
    case "VOLATILITY_EXPANSION":
      return "border-purple-500/50 bg-purple-950/60 text-purple-300";
    case "UNSTABLE":
      return "border-amber-500/50 bg-amber-950/60 text-amber-300";
    case "INSUFFICIENT_DATA":
      return "border-slate-700 bg-slate-900 text-slate-400";
    default:
      return "border-slate-600 bg-slate-800/80 text-slate-200";
  }
}

export function MultiTimeframeRegimePanel() {
  const [overview, setOverview] = useState<AnalysisOverviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        setError(null);
        const res = await fetchAnalysisOverview();
        if (active) setOverview(res);
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load regime analysis.");
        }
      }
    };
    load();
    const timer = setInterval(load, 30000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
              Multi-Timeframe Analysis &amp; Regime
            </h3>
            <span className="rounded border border-emerald-600/40 bg-emerald-950/40 px-2 py-0.5 text-[10px] font-semibold uppercase text-emerald-300">
              Zero Look-Ahead
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Deterministic regimes with a separate calibrated ML advisory; no LLM-invented probabilities.
          </p>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          Regime analysis error: {error}
        </div>
      )}

      {overview && (
        <div className="mt-4 space-y-5">
          {Object.entries(overview.instruments).map(([symbol, entries]) => (
            <div key={symbol}>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-sky-300">
                delta_india:{symbol}
              </h4>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
                {entries.map((entry) => {
                  const f = entry.latest_features;
                  return (
                    <div
                      key={`${symbol}-${entry.timeframe}`}
                      className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-bold text-white">{entry.timeframe}</span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[9px] font-bold uppercase ${regimeBadgeClass(
                            entry.regime
                          )}`}
                        >
                          {entry.regime}
                        </span>
                      </div>
                      <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-400">
                        <span>Rule Score: {(entry.confidence * 100).toFixed(0)}%</span>
                        <span>{entry.bar_count} bars</span>
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-1.5 font-mono text-[10px] text-slate-300">
                        <div>RSI: {f?.rsi_14 ?? "—"}</div>
                        <div>ADX: {f?.adx_14 ?? "—"}</div>
                        <div>ATR%: {f?.atr_pct != null ? `${f.atr_pct.toFixed(2)}%` : "—"}</div>
                        <div>BB%ile: {f?.vol_percentile != null ? `${f.vol_percentile.toFixed(0)}%` : "—"}</div>
                      </div>
                      <div className="mt-2 truncate font-mono text-[9px] text-slate-500">
                        {entry.ema_alignment}
                      </div>
                      {entry.evidence.length > 0 && (
                        <ul className="mt-2 space-y-0.5 text-[10px] text-emerald-200/80">
                          {entry.evidence.slice(0, 2).map((ev, i) => (
                            <li key={i}>+ {ev}</li>
                          ))}
                        </ul>
                      )}
                      {entry.opposing_evidence.length > 0 && (
                        <ul className="mt-1 space-y-0.5 text-[10px] text-amber-200/80">
                          {entry.opposing_evidence.slice(0, 1).map((ev, i) => (
                            <li key={i}>- {ev}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
