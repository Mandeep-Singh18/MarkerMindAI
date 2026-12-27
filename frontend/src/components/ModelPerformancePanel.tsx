"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  fetchMLDrift,
  fetchMLModels,
  MLDriftResponse,
  MLModelSummary,
  promoteMLModel,
} from "@/lib/api";

function metric(value: number | null | undefined, digits = 3): string {
  return value == null || !Number.isFinite(value) ? "—" : value.toFixed(digits);
}

export function ModelPerformancePanel() {
  const [models, setModels] = useState<MLModelSummary[]>([]);
  const [drift, setDrift] = useState<MLDriftResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyModel, setBusyModel] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setError(null);
      const [modelResponse, driftResponse] = await Promise.all([fetchMLModels(), fetchMLDrift()]);
      setModels(modelResponse.models);
      setDrift(driftResponse);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load model research.");
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 30000);
    return () => clearInterval(timer);
  }, [load]);

  const promote = async (model: MLModelSummary) => {
    setBusyModel(model.model_id);
    setNotice(null);
    try {
      const result = await promoteMLModel(model.model_id);
      const failed = result.reasons.filter((reason) => !reason.passed);
      setNotice(
        failed.length
          ? `${result.verdict}: ${failed.map((reason) => reason.message).join(" ")}`
          : `${result.verdict}: all promotion checks passed.`
      );
      await load();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Promotion request failed.");
    } finally {
      setBusyModel(null);
    }
  };

  const driftClass =
    drift?.status === "DRIFT_WARNING"
      ? "border-amber-500/50 bg-amber-950/50 text-amber-300"
      : "border-emerald-500/40 bg-emerald-950/40 text-emerald-300";

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
            Model Performance &amp; Champion–Challenger
          </h3>
          <p className="mt-1 text-xs text-slate-400">
            Chronological purged out-of-sample results. Promotion is explicit and never changes the Phase 7 risk gate.
          </p>
        </div>
        <span className={`rounded-full border px-2.5 py-1 text-[10px] font-bold ${driftClass}`}>
          {drift?.status ?? "—"}
        </span>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          Model research error: {error}
        </div>
      )}
      {notice && (
        <div className="mt-3 rounded-lg border border-sky-700/50 bg-sky-950/40 px-3 py-2 text-xs text-sky-200">
          {notice}
        </div>
      )}
      {!error && models.length === 0 && (
        <p className="mt-4 rounded-lg border border-slate-800 bg-slate-950/50 p-4 text-xs text-slate-400">
          No trained models registered. Metrics will appear after a research training run.
        </p>
      )}

      <div className="mt-4 space-y-3">
        {models.map((model) => {
          const metrics = model.metrics;
          const important = Object.entries(model.feature_importance ?? {}).slice(0, 5);
          return (
            <article key={model.model_id} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <strong className="text-xs text-white">{model.symbol} · {model.timeframe}</strong>
                  <span className="font-mono text-[10px] text-slate-300">{model.model_name} · {model.version}</span>
                  <span className={`rounded border px-1.5 py-0.5 text-[9px] font-bold uppercase ${
                    model.is_champion
                      ? "border-emerald-600/50 bg-emerald-950/50 text-emerald-300"
                      : "border-sky-700/50 bg-sky-950/40 text-sky-300"
                  }`}>
                    {model.role}
                  </span>
                </div>
                {!model.is_champion && (
                  <button
                    onClick={() => void promote(model)}
                    disabled={busyModel !== null}
                    className="rounded border border-sky-600/50 px-2 py-1 text-[10px] text-sky-200 hover:bg-sky-950 disabled:opacity-50"
                  >
                    {busyModel === model.model_id ? "Checking..." : "Run promotion gate"}
                  </button>
                )}
              </div>
              <div className="mt-2 text-[10px] text-slate-500">
                Training window: {model.training_utc_window
                  ? `${model.training_utc_window.start} — ${model.training_utc_window.end}`
                  : "—"}
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2 text-[10px] text-slate-300 sm:grid-cols-5">
                <span>Brier: {metric(metrics?.brier_score)}</span>
                <span>Profit factor: {metric(metrics?.profit_factor)}</span>
                <span>Expectancy: {metric(metrics?.expectancy_r)} R</span>
                <span>Max DD: {metric(metrics?.max_drawdown_pct, 2)}%</span>
                <span>Trades: {metrics?.trade_count ?? "—"}</span>
              </div>
              {metrics?.sample_size_warning && (
                <p className="mt-2 text-[10px] font-semibold text-amber-300">
                  Small sample: {metrics.trade_count ?? 0} / {metrics.minimum_trades_required ?? "configured minimum"} out-of-sample trades; promotion is blocked.
                </p>
              )}
              {important.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-slate-400">
                  <span className="text-slate-500">Top features:</span>
                  {important.map(([name, value]) => (
                    <span key={name}>{name} {metric(value, 3)}</span>
                  ))}
                </div>
              )}
            </article>
          );
        })}
      </div>
      <p className="mt-3 text-[10px] text-slate-500">
        Drift status: feature PSI/KS and rolling Brier score; insufficient calibration samples are not represented as a pass.
      </p>
    </section>
  );
}
