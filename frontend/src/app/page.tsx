"use client";

import React, { useCallback, useEffect, useState } from "react";
import { BenchmarkPanel } from "@/components/BenchmarkPanel";
import { DataHealthPanel } from "@/components/DataHealthPanel";
import { InstrumentCard } from "@/components/InstrumentCard";
import { LiveMonitorStrip } from "@/components/LiveMonitorStrip";
import { ModelPerformancePanel } from "@/components/ModelPerformancePanel";
import { MultiTimeframeRegimePanel } from "@/components/MultiTimeframeRegimePanel";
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

type TabId = "overview" | "mentor" | "paper" | "research" | "health";

const TABS: { id: TabId; label: string; hint: string }[] = [
  { id: "overview", label: "Overview", hint: "Live prices, charts & current trade decision" },
  { id: "mentor", label: "Mentor", hint: "Plain-English 12-point explanation & practice modes" },
  { id: "paper", label: "Paper Trading", hint: "Virtual ₹9,000 ledger, open positions & risk limits" },
  { id: "research", label: "Research Lab", hint: "Market regimes, ML models, 1m sandbox & system audit" },
  { id: "health", label: "Data Health", hint: "Delta vs Binance feed benchmark & candle integrity" },
];

export default function DashboardPage() {
  const [activeTab, setActiveTab] = useState<TabId>("overview");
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

    const tickerInterval = setInterval(() => {
      loadData(timeframe, false);
    }, 5000);

    const benchInterval = setInterval(() => {
      loadBenchmark(timeframe);
    }, 15000);

    const candleSyncInterval = setInterval(async () => {
      try {
        await triggerSync(timeframe, 20);
        await loadData(timeframe, false);
      } catch {
        // Silent background retry; tickerInterval surfaces persistent errors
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

  const currentTab = TABS.find((t) => t.id === activeTab) ?? TABS[0];

  return (
    <div className="min-h-screen">
      {/* Sticky Clean Top Header */}
      <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-[#070b12]/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 to-emerald-500 text-sm font-bold text-slate-950 shadow-lg shadow-sky-950/40">
              MM
            </div>
            <div>
              <div className="flex items-center gap-2.5">
                <h1 className="text-lg font-bold tracking-tight text-white">MarketMind AI</h1>
                <span className="rounded-full border border-amber-500/40 bg-amber-950/60 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-amber-300">
                  Paper Only
                </span>
              </div>
              <p className="text-[11px] text-slate-400">
                BTCUSD &amp; XAUTUSD &middot; Delta Exchange India
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-xl border border-slate-800 bg-slate-900/90 p-1">
              {TIMEFRAMES.map((tf) => (
                <button
                  key={tf}
                  onClick={() => setTimeframe(tf)}
                  className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                    timeframe === tf
                      ? "bg-sky-500 text-slate-950 shadow-sm"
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
              className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3.5 py-1.5 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/20 disabled:opacity-50"
            >
              {syncing ? "Syncing..." : "Sync Candles"}
            </button>
          </div>
        </div>

        {/* Clean Single-Row Tab Bar */}
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <nav className="flex gap-1 overflow-x-auto pb-0" aria-label="Dashboard sections">
            {TABS.map((tab) => {
              const active = tab.id === activeTab;
              return (
                <button
                  key={tab.id}
                  onClick={() => setActiveTab(tab.id)}
                  className={`whitespace-nowrap border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                    active
                      ? "border-sky-400 text-white"
                      : "border-transparent text-slate-400 hover:border-slate-700 hover:text-slate-200"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {/* Quiet Section Heading */}
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h2 className="text-xl font-semibold tracking-tight text-white">{currentTab.label}</h2>
            <p className="mt-0.5 text-xs text-slate-400">{currentTab.hint}</p>
          </div>
          {data && (
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
              <span>
                Account: <strong className="font-mono text-slate-200">₹{data.virtual_account_balance_inr.toLocaleString("en-IN")}</strong>
              </span>
              <span>
                Baseline: <strong className="font-mono text-slate-200">{data.default_paper_leverage}x</strong>
              </span>
              <span>
                Real Orders: <strong className="text-emerald-300">{data.real_order_placement_enabled ? "ON" : "OFF"}</strong>
              </span>
            </div>
          )}
        </div>

        {error && (
          <div className="rounded-2xl border border-rose-700/50 bg-rose-950/40 p-4 text-sm text-rose-200">
            <strong>Backend Connection Error:</strong> {error}
            <div className="mt-1 text-xs text-rose-300/80">
              Ensure FastAPI is running on <code>http://127.0.0.1:8000</code>. No fake market data is substituted.
            </div>
          </div>
        )}

        {loading && !data ? (
          <div className="rounded-2xl border border-slate-800/80 bg-slate-900/40 p-12 text-center text-sm text-slate-400">
            Loading live market data from Delta Exchange India...
          </div>
        ) : data ? (
          <>
            {activeTab === "overview" && (
              <div className="space-y-6">
                <LiveMonitorStrip />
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
                <TradeScannerPanel />
              </div>
            )}

            {activeTab === "mentor" && (
              <div className="space-y-6">
                <TradingMentorPanel />
                <TradeScannerPanel />
              </div>
            )}

            {activeTab === "paper" && (
              <div className="space-y-6">
                <PaperTradingJournalPanel />
                <RiskLeverageLabPanel />
              </div>
            )}

            {activeTab === "research" && (
              <div className="space-y-6">
                <MultiTimeframeRegimePanel />
                <ModelPerformancePanel />
                <ScalpingLabPanel />
                <StrategyAuditPanel />
              </div>
            )}

            {activeTab === "health" && (
              <div className="space-y-6">
                <DataHealthPanel health={data.data_health} />
                <BenchmarkPanel
                  overview={benchOverview}
                  health={benchHealth}
                  error={benchError}
                />
              </div>
            )}

            <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/60 pt-4 text-[11px] text-slate-500">
              <span>MarketMind AI &middot; Paper Trading Only &middot; Zero real orders</span>
              <span>
                UTC updated: {new Date(data.data_health.checked_at_utc).toISOString().replace(".000Z", "Z")}
              </span>
            </footer>
          </>
        ) : null}
      </main>
    </div>
  );
}
