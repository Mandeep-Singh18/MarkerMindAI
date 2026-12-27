"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  fetchMentorProgress,
  fetchMentorReport,
  MentorProgressResponse,
  MentorReportResponse,
} from "@/lib/api";

const MODES = [
  { id: "learn", label: "Learn Mode" },
  { id: "think_first", label: "Think First" },
  { id: "independent_trader", label: "Independent Trader" },
];

export function TradingMentorPanel() {
  const [mode, setMode] = useState("learn");
  const [symbol, setSymbol] = useState("BTCUSD");
  const [report, setReport] = useState<MentorReportResponse | null>(null);
  const [progress, setProgress] = useState<MentorProgressResponse | null>(null);
  const [showJson, setShowJson] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setError(null);
      const [rep, prog] = await Promise.all([
        fetchMentorReport(symbol, "1h", mode),
        fetchMentorProgress(),
      ]);
      setReport(rep);
      setProgress(prog);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load mentor report.");
    }
  }, [symbol, mode]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
              Trading Mentor &amp; Decision Reports
            </h3>
            <span className="rounded border border-emerald-500/40 bg-emerald-950/50 px-2 py-0.5 text-[10px] font-semibold uppercase text-emerald-300">
              Verified Evidence &middot; Zero LLM Fabrication
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            12-point deterministic explanation backed by an immutable JSON snapshot.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
          >
            <option value="BTCUSD">BTCUSD</option>
            <option value="XAUTUSD">XAUTUSD</option>
          </select>
          <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5">
            {MODES.map((m) => (
              <button
                key={m.id}
                onClick={() => setMode(m.id)}
                className={`rounded px-2.5 py-1 text-[11px] font-medium ${
                  mode === m.id ? "bg-sky-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {progress && (
        <div className="mt-3 flex flex-wrap gap-3 text-[11px] font-mono text-slate-300">
          <span>Think-First: {progress.think_first_aligned}/{progress.think_first_total} ({progress.accuracy_vs_system_pct}%)</span>
          <span>Streak: {progress.current_alignment_streak}</span>
          <span>Ideas Approved: {progress.independent_ideas_approved}/{progress.independent_ideas_total}</span>
          {progress.recurring_mistakes.length > 0 && (
            <span className="text-amber-300">
              Top Mistake: {progress.recurring_mistakes[0].tag} ({progress.recurring_mistakes[0].count}x)
            </span>
          )}
        </div>
      )}

      {report && !report.revealed && (
        <div className="mt-4 rounded-lg border border-sky-600/40 bg-sky-950/30 p-3 text-xs text-sky-200">
          <strong>Think First Mode:</strong> {report.prompt} (System action is{" "}
          <span className="font-mono font-bold">MASKED</span> until you submit via{" "}
          <code>POST /api/v1/mentor/think-first/submit</code>.)
        </div>
      )}

      {report && report.revealed && report.explanation_points.length > 0 && (
        <div className="mt-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-mono text-slate-300">
              Decision: <strong className="text-white">{report.system_action}</strong> ({report.symbol} {report.timeframe})
            </span>
            <button
              onClick={() => setShowJson((v) => !v)}
              className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-[10px] font-mono text-sky-300 hover:bg-slate-800"
            >
              {showJson ? "Hide Verified Evidence JSON" : "View Verified Evidence JSON"}
            </button>
          </div>

          <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
            {report.explanation_points.map((pt) => (
              <div
                key={pt.id}
                className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 text-xs"
              >
                <div className="font-semibold text-sky-300">
                  {pt.id}. {pt.question}
                </div>
                <div className="mt-1 text-slate-300">{pt.answer}</div>
              </div>
            ))}
          </div>

          {showJson && report.evidence_json && (
            <pre className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-black/60 p-3 font-mono text-[10px] text-emerald-300">
              {JSON.stringify(report.evidence_json, null, 2)}
            </pre>
          )}
        </div>
      )}
    </section>
  );
}
