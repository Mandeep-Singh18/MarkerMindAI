"use client";

import React from "react";
import type { InstrumentOverview } from "@/lib/api";
import { CandlestickChart } from "./CandlestickChart";

interface InstrumentCardProps {
  instrument: InstrumentOverview;
  timeframe: string;
  leverageScenarios: number[];
  defaultPaperLeverage: number;
}

function fmt(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return val.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function InstrumentCard({
  instrument,
  timeframe,
  leverageScenarios,
  defaultPaperLeverage,
}: InstrumentCardProps) {
  const { symbol, product, ticker, ticker_error, candles } = instrument;
  const digits = symbol === "BTCUSD" ? 1 : 2;
  const supported = new Set(product?.supported_leverage_scenarios ?? []);

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5 shadow-lg">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-xl font-semibold tracking-tight text-white">{symbol}</h2>
            <span className="rounded bg-slate-800 px-2 py-0.5 text-xs font-medium text-sky-300">
              PERPETUAL
            </span>
            <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400">
              Delta India {product ? `#${product.exchange_product_id}` : ""}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            {product?.description ?? "Contract specification not yet synced."}
          </p>
        </div>

        <div className="text-right">
          <div className="text-2xl font-bold tabular-nums text-white">
            ${fmt(ticker?.last_price, digits)}
          </div>
          <div className="text-xs text-slate-400">
            Mark ${fmt(ticker?.mark_price, digits)} &middot; Spot ${fmt(ticker?.spot_price, digits)}
          </div>
        </div>
      </div>

      {ticker_error && (
        <div className="mb-3 rounded-lg border border-amber-700/60 bg-amber-950/40 px-3 py-2 text-xs text-amber-200">
          Live ticker warning: {ticker_error}
        </div>
      )}

      <div className="mb-4 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
        <Metric label="Bid / Ask" value={`${fmt(ticker?.best_bid, digits)} / ${fmt(ticker?.best_ask, digits)}`} />
        <Metric label="Spread" value={ticker?.spread_bps != null ? `${fmt(ticker.spread_bps, 2)} bps` : "—"} />
        <Metric label="Funding Rate" value={ticker?.funding_rate != null ? `${(ticker.funding_rate * 100).toFixed(4)}%` : "—"} />
        <Metric label="Open Interest" value={ticker?.open_interest_usd != null ? `$${fmt(ticker.open_interest_usd / 1e6, 2)}M` : "—"} />
        <Metric label="Basis" value={ticker?.basis_bps != null ? `${fmt(ticker.basis_bps, 2)} bps` : "—"} />
        <Metric label="24h Range" value={`${fmt(ticker?.low_24h, digits)} - ${fmt(ticker?.high_24h, digits)}`} />
        <Metric label="24h Turnover" value={ticker?.turnover_usd_24h != null ? `$${fmt(ticker.turnover_usd_24h / 1e6, 2)}M` : "—"} />
        <Metric label="Stored Candles" value={`${candles.length} (${timeframe})`} />
      </div>

      <CandlestickChart candles={candles} symbol={symbol} timeframe={timeframe} />

      {product && (
        <div className="mt-4 space-y-2 border-t border-slate-800 pt-3 text-xs text-slate-300">
          <div className="flex flex-wrap gap-x-5 gap-y-1">
            <span>Contract Value: <strong className="text-white">{product.contract_value} {product.underlying_asset}</strong></span>
            <span>Tick: <strong className="text-white">{product.tick_size}</strong></span>
            <span>Taker Fee: <strong className="text-white">{(product.taker_fee_rate * 100).toFixed(3)}%</strong></span>
            <span>Maker Fee: <strong className="text-white">{(product.maker_fee_rate * 100).toFixed(3)}%</strong></span>
            <span>Maint. Margin: <strong className="text-white">{product.maintenance_margin_pct}%</strong></span>
            <span>Max Leverage: <strong className="text-emerald-300">{product.max_leverage}x</strong></span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-slate-400">Leverage Scenarios:</span>
            {leverageScenarios.map((lev) => {
              const allowed = supported.has(lev);
              const isDefault = lev === defaultPaperLeverage;
              return (
                <span
                  key={lev}
                  className={
                    !allowed
                      ? "rounded border border-slate-800 bg-slate-950 px-2 py-0.5 text-slate-600 line-through"
                      : isDefault
                      ? "rounded border border-emerald-500/60 bg-emerald-950/60 px-2 py-0.5 font-semibold text-emerald-300"
                      : "rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-slate-300"
                  }
                  title={
                    !allowed
                      ? `Exceeds Delta exchange limit (${product.max_leverage}x) for ${symbol}`
                      : isDefault
                      ? "Default starting paper-trading leverage"
                      : "Allowed for isolated research simulation"
                  }
                >
                  {lev}x
                </span>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2">
      <div className="text-[10px] uppercase tracking-wider text-slate-500">{label}</div>
      <div className="mt-0.5 font-mono text-xs text-slate-100">{value}</div>
    </div>
  );
}
