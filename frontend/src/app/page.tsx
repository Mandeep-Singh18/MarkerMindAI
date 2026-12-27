"use client";

import React, { useCallback, useEffect, useState } from "react";
import { BenchmarkPanel } from "@/components/BenchmarkPanel";
import { DataHealthPanel } from "@/components/DataHealthPanel";
import { InstrumentCard } from "@/components/InstrumentCard";
import { LiveMonitorStrip } from "@/components/LiveMonitorStrip";
import { MultiTimeframeRegimePanel } from "@/components/MultiTimeframeRegimePanel";
import { ModelPerformancePanel } from "@/components/ModelPerformancePanel";
import { PaperTradingJournalPanel } from "@/components/PaperTradingJournalPanel";
import { RiskLeverageLabPanel } from "@/components/RiskLeverageLabPanel";
import { ScalpingLabPanel } from "@/components/ScalpingLabPanel";
import { StrategyAuditPanel } from "@/components/StrategyAuditPanel";
import { TradeScannerPanel } from "@/components/TradeScannerPanel";
import { TradingMentorPanel } from "@/components/TradingMentorPanel";
import {
  BenchmarkHealthResponse,
  BenchmarkOverviewResponse,
  fetchBenchmarkHealth,
  fetchBenchmarkOverview,
  fetchOverview,
  OverviewResponse,
  triggerSync,
} from "@/lib/api";

const TIMEFRAMES = ["1m", "15m", "1h", "4h", "1d"];

export default function DashboardPage() {
  const [timeframe, setTimeframe] = useState("1h");
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [benchOverview, setBenchOverview] = useState<BenchmarkOverviewResponse | null>(null);
  const [benchHealth, setBenchHealth] = useState<BenchmarkHealthResponse | null>(null);
  const [benchError, setBenchError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadBenchmark = useCallback(async (tf: string) => {
    try {
      setBenchError(null);
      const [ov, hl] = await Promise.all([
        fetchBenchmarkOverview(tf),
        fetchBenchmarkHealth(),
      ]);
      setBenchOverview(ov);
      setBenchHealth(hl);
    } catch (err) {
      setBenchError(err instanceof Error ? err.message : "Failed to load Binance benchmark.");
    }
  }, []);

  const loadData = useCallback(async (tf: string, autoSyncIfEmpty = false) => {
    try {
      setError(null);
      let res = await fetchOverview(tf, 120);
      if (
        autoSyncIfEmpty &&
        res.instruments.some((inst) => inst.candles.length === 0)
      ) {
        await triggerSync(tf, 200);
        res = await fetchOverview(tf, 120);
      }
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load backend market data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    loadData(timeframe, true);
    loadBenchmark(timeframe);

    // Refresh live ticker prices & overview every 5 seconds
    const tickerInterval = setInterval(() => {
      loadData(timeframe, false);
    }, 5000);

    // Refresh cross-exchange benchmark every 15 seconds
    const benchInterval = setInterval(() => {
      loadBenchmark(timeframe);
    }, 15000);

    // Incrementally sync latest candles every 30 seconds so charts stay live
    const candleSyncInterval = setInterval(async () => {
      try {
        await triggerSync(timeframe, 20);
        await loadData(timeframe, false);
      } catch {
        // Silent background retry on next tick; tickerInterval surfaces persistent errors
      }
    }, 30000);

    return () => {
      clearInterval(tickerInterval);
      clearInterval(benchInterval);
      clearInterval(candleSyncInterval);
    };
  }, [timeframe, loadData, loadBenchmark]);

  const handleSync = async () => {
    setSyncing(true);
    setError(null);
    try {
      await triggerSync(timeframe, 200);
      await loadData(timeframe);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sync failed.");
    } finally {
      setSyncing(false);
    }
  };

  return (
    <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-5">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold tracking-tight text-white">MarketMind AI</h1>
            <span className="rounded-full border border-amber-500/50 bg-amber-950/60 px-3 py-0.5 text-xs font-bold uppercase tracking-wide text-amber-300">
              Paper Trading Only
            </span>
            <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 text-xs text-slate-300">
              Phase 11 &middot; Quarantined 1m Lab
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Live Delta Exchange India market data &amp; validated historical storage for BTCUSD and XAUTUSD perpetual futures.
            Real order placement is disabled.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg border border-slate-800 bg-slate-900 p-0.5">
            {TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                onClick={() => setTimeframe(tf)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  timeframe === tf
                    ? "bg-sky-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {tf}
              </button>
            ))}
          </div>
          <button
            onClick={handleSync}
            disabled={syncing}
            className="rounded-lg border border-emerald-500/40 bg-emerald-950/60 px-4 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-900/60 disabled:opacity-50"
          >
            {syncing ? "Syncing..." : "Sync Candles"}
          </button>
        </div>
      </header>

      {error && (
        <div className="rounded-xl border border-rose-700/60 bg-rose-950/40 p-4 text-sm text-rose-200">
          <strong>Backend Connection Error:</strong> {error}
          <div className="mt-1 text-xs text-rose-300/80">
            Ensure FastAPI is running on <code>http://127.0.0.1:8000</code>. No fake market data is substituted.
          </div>
        </div>
      )}

      {loading && !data ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-10 text-center text-sm text-slate-400">
          Loading real market data from Delta Exchange India backend...
        </div>
      ) : data ? (
        <>
          <LiveMonitorStrip />

          <TradeScannerPanel />

          <RiskLeverageLabPanel />

          <PaperTradingJournalPanel />

          <TradingMentorPanel />

          <ModelPerformancePanel />

          <ScalpingLabPanel />

          <StrategyAuditPanel />

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {data.instruments.map((inst) => (
              <InstrumentCard
                key={inst.symbol}
                instrument={inst}
                timeframe={data.timeframe}
                leverageScenarios={data.leverage_research_scenarios}
                defaultPaperLeverage={data.default_paper_leverage}
              />
            ))}
          </div>

          <MultiTimeframeRegimePanel />

          <BenchmarkPanel
            overview={benchOverview}
            health={benchHealth}
            error={benchError}
          />

          <DataHealthPanel health={data.data_health} />

          <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-4 text-xs text-slate-500">
            <span>
              Virtual Account Placeholder: ₹{data.virtual_account_balance_inr.toLocaleString("en-IN")} &middot;
              Default Paper Leverage: {data.default_paper_leverage}x &middot;
              Real Orders: {data.real_order_placement_enabled ? "ENABLED" : "DISABLED"}
            </span>
            <span>
              All timestamps UTC &middot; Last updated:{" "}
              {new Date(data.data_health.checked_at_utc).toISOString().replace(".000Z", "Z")}
            </span>
          </footer>
        </>
      ) : null}
    </main>
  );
}
