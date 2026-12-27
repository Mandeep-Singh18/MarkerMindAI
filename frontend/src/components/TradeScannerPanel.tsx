"use client";

import React, { useCallback, useEffect, useState } from "react";
import { fetchSignalScan, SignalScanResponse } from "@/lib/api";

function actionBadge(action: string): string {
  switch (action) {
    case "LONG":
      return "border-emerald-500/60 bg-emerald-950/70 text-emerald-300";
    case "SHORT":
      return "border-rose-500/60 bg-rose-950/70 text-rose-300";
    case "WATCH":
      return "border-amber-500/60 bg-amber-950/70 text-amber-300";
    default:
      return "border-slate-600 bg-slate-800 text-slate-300";
  }
}

export function TradeScannerPanel() {
  const [scan, setScan] = useState<SignalScanResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runScan = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchSignalScan("BTCUSD,XAUTUSD", "15m,1h");
      setScan(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run strategy scan.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    runScan();
    const timer = setInterval(runScan, 60000);
    return () => clearInterval(timer);
  }, [runScan]);

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
              Trade Scanner &amp; Active Strategy
            </h3>
            <span className="rounded border border-sky-500/40 bg-sky-950/50 px-2 py-0.5 text-[10px] font-semibold uppercase text-sky-300">
              Deterministic Rules &middot; 15m / 1h
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Paper research only &mdash; Risk engine &amp; position sizing arrive in Phase 7. Defaults strictly to NO TRADE when edge is absent.
          </p>
        </div>
        <button
          onClick={runScan}
          disabled={loading}
          className="rounded-lg border border-sky-500/40 bg-sky-950/60 px-3 py-1.5 text-xs font-semibold text-sky-200 hover:bg-sky-900/60 disabled:opacity-50"
        >
          {loading ? "Scanning..." : "Re-scan Now"}
        </button>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          Scanner error: {error}
        </div>
      )}

      {scan && (
        <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
          {scan.signals.map((sig) => (
            <div
              key={`${sig.symbol}-${sig.timeframe}`}
              className="rounded-lg border border-slate-800 bg-slate-950/70 p-4 text-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-white">
                    {sig.symbol} ({sig.timeframe})
                  </span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    {sig.regime}
                  </span>
                </div>
                <span
                  className={`rounded-full border px-2.5 py-0.5 text-[10px] font-bold uppercase ${actionBadge(
                    sig.action
                  )}`}
                >
                  {sig.action.replace("_", " ")}
                </span>
              </div>

              <div className="mt-1.5 text-[10px] text-slate-400">
                Strategy: <span className="font-mono text-slate-200">{sig.strategy_id}</span> v{sig.strategy_version}
                {sig.higher_timeframe ? ` · HTF ${sig.higher_timeframe}` : ""} &middot; Rule Score:{" "}
                {(sig.confidence * 100).toFixed(0)}%
              </div>

              {(sig.action === "LONG" || sig.action === "SHORT") && (
                <div className="mt-3 grid grid-cols-2 gap-2 rounded border border-slate-800/80 bg-slate-900/60 p-2.5 font-mono text-[11px] sm:grid-cols-4">
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">Entry</div>
                    <div className="text-white">${sig.entry_price ?? "—"}</div>
                  </div>
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">Stop-Loss</div>
                    <div className="text-rose-300">${sig.stop_loss ?? "—"}</div>
                  </div>
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">Targets</div>
                    <div className="text-emerald-300">
                      {sig.targets.length > 0 ? sig.targets.map((t) => `$${t}`).join(" / ") : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[9px] uppercase text-slate-500">R:R</div>
                    <div className="text-sky-300">{sig.reward_risk_ratio ?? "—"}</div>
                  </div>
                </div>
              )}

              {sig.evidence.length > 0 && (
                <ul className="mt-2.5 space-y-0.5 text-[10px] text-emerald-200/85">
                  {sig.evidence.slice(0, 3).map((ev, i) => (
                    <li key={i}>+ {ev}</li>
                  ))}
                </ul>
              )}

              {sig.opposing_evidence.length > 0 && (
                <ul className="mt-1.5 space-y-0.5 text-[10px] text-amber-200/85">
                  {sig.opposing_evidence.slice(0, 2).map((ev, i) => (
                    <li key={i}>- {ev}</li>
                  ))}
                </ul>
              )}

              {sig.invalidation_reason && (
                <div className="mt-2 border-t border-slate-800/70 pt-1.5 text-[10px] text-slate-400">
                  Invalidation: <span className="text-slate-300">{sig.invalidation_reason}</span>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
