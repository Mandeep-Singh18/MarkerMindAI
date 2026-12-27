"use client";

import React from "react";
import type { DataHealthResponse } from "@/lib/api";

interface DataHealthPanelProps {
  health: DataHealthResponse;
}

export function DataHealthPanel({ health }: DataHealthPanelProps) {
  const statusColor =
    health.status === "healthy"
      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/40"
      : health.status === "degraded"
      ? "bg-amber-500/15 text-amber-300 border-amber-500/40"
      : "bg-rose-500/15 text-rose-300 border-rose-500/40";

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
            Exchange &amp; Data Health
          </h3>
          <p className="mt-0.5 text-xs text-slate-400">
            Provider: <span className="font-mono text-slate-200">{health.exchange.exchange}</span> ({health.exchange.environment}) &middot;{" "}
            Latency: <span className="font-mono text-slate-200">{health.exchange.latency_ms ?? "—"} ms</span> &middot;{" "}
            Products cached: <span className="font-mono text-slate-200">{health.products_cached}</span>
          </p>
        </div>
        <span className={`rounded-full border px-3 py-1 text-xs font-semibold uppercase ${statusColor}`}>
          {health.status}
        </span>
      </div>

      {health.datasets.length > 0 ? (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-xs text-slate-300">
            <thead className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-500">
              <tr>
                <th className="py-2 pr-4">Symbol</th>
                <th className="py-2 pr-4">Timeframe</th>
                <th className="py-2 pr-4">Candles</th>
                <th className="py-2 pr-4">Missing</th>
                <th className="py-2 pr-4">Rejected</th>
                <th className="py-2 pr-4">Duplicates</th>
                <th className="py-2 pr-4">Latest UTC</th>
                <th className="py-2">Validation</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70 font-mono">
              {health.datasets.map((ds) => (
                <tr key={`${ds.symbol}-${ds.timeframe}`}>
                  <td className="py-2 pr-4 font-semibold text-white">{ds.symbol}</td>
                  <td className="py-2 pr-4">{ds.timeframe}</td>
                  <td className="py-2 pr-4">{ds.candle_count}</td>
                  <td className="py-2 pr-4">{ds.last_validation_missing ?? 0}</td>
                  <td className="py-2 pr-4">{ds.last_validation_rejected ?? 0}</td>
                  <td className="py-2 pr-4">{ds.last_validation_duplicates ?? 0}</td>
                  <td className="py-2 pr-4 text-slate-400">
                    {ds.last_timestamp_utc ? new Date(ds.last_timestamp_utc).toISOString().replace(".000Z", "Z") : "—"}
                  </td>
                  <td className="py-2">
                    <span className={ds.last_validation_valid ? "text-emerald-300" : "text-amber-300"}>
                      {ds.last_validation_valid ? "VALID" : "CHECK"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="mt-3 text-xs text-slate-400">
          No historical datasets stored yet. Run a sync to populate BTCUSD and XAUTUSD candles.
        </p>
      )}
    </section>
  );
}
