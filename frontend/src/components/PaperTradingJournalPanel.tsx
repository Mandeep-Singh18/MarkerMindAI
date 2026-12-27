"use client";

import React, { useEffect, useState } from "react";
import {
  fetchPaperPositions,
  fetchPaperStatus,
  fetchPaperTrades,
  PaperPositionItem,
  PaperStatusResponse,
  PaperTradeItem,
} from "@/lib/api";

export function PaperTradingJournalPanel() {
  const [status, setStatus] = useState<PaperStatusResponse | null>(null);
  const [positions, setPositions] = useState<PaperPositionItem[]>([]);
  const [trades, setTrades] = useState<PaperTradeItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        setError(null);
        const [st, pos, tr] = await Promise.all([
          fetchPaperStatus(),
          fetchPaperPositions(),
          fetchPaperTrades(),
        ]);
        if (active) {
          setStatus(st);
          setPositions(pos.positions);
          setTrades(tr.trades);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load paper trading ledger.");
        }
      }
    };
    load();
    const timer = setInterval(load, 10000);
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
              Paper Trading Journal
            </h3>
            <span className="rounded border border-amber-500/50 bg-amber-950/60 px-2 py-0.5 text-[10px] font-bold uppercase text-amber-300">
              Paper Trading Only &mdash; Live Paper (25x Baseline)
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Isolated <code>live_paper</code> ledger &mdash; never mixed with <code>historical_backtest</code> or real funds.
          </p>
        </div>
        {status && (
          <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 font-mono text-[10px] text-slate-300">
            Engine: {status.engine_state} &middot; {status.active_leverage}x Isolated
          </span>
        )}
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {status && (
        <div className="mt-4 grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
          <Stat label="Virtual Equity" value={`₹${status.equity_inr}`} />
          <Stat label="Available Margin" value={`₹${status.available_margin_inr}`} />
          <Stat label="Open Risk %" value={`${status.open_risk_pct}%`} />
          <Stat label="Daily Loss %" value={`${status.daily_loss_pct}%`} />
          <Stat
            label="Loss Streak"
            value={
              status.paused_by_loss_streak
                ? `${status.consecutive_losses} (PAUSED)`
                : `${status.consecutive_losses}`
            }
          />
        </div>
      )}

      <div className="mt-4">
        <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Open Paper Positions ({positions.length})
        </h4>
        {positions.length === 0 ? (
          <p className="text-xs text-slate-500">No open paper positions.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="py-1.5 pr-3">Symbol / Side</th>
                  <th className="py-1.5 pr-3">Lev</th>
                  <th className="py-1.5 pr-3">Notional</th>
                  <th className="py-1.5 pr-3">Entry / Mark</th>
                  <th className="py-1.5 pr-3">Unrealized P&amp;L</th>
                  <th className="py-1.5 pr-3">SL Dist %</th>
                  <th className="py-1.5">Liq Dist %</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono text-[11px]">
                {positions.map((p) => (
                  <tr key={p.position_id}>
                    <td className="py-1.5 pr-3 text-white">{p.symbol} {p.side}</td>
                    <td className="py-1.5 pr-3">{p.leverage}x</td>
                    <td className="py-1.5 pr-3">₹{p.notional_inr}</td>
                    <td className="py-1.5 pr-3">${p.entry_price} / ${p.mark_price ?? "—"}</td>
                    <td className="py-1.5 pr-3">₹{p.unrealized_pnl_inr ?? "—"}</td>
                    <td className="py-1.5 pr-3">{p.stop_loss_distance_pct}%</td>
                    <td className="py-1.5">{p.liquidation_distance_pct}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="mt-4 border-t border-slate-800 pt-3">
        <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Closed Paper Trades ({trades.length})
        </h4>
        {trades.length === 0 ? (
          <p className="text-xs text-slate-500">No closed paper trades yet (zero fake trades).</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="py-1.5 pr-3">Symbol / Side</th>
                  <th className="py-1.5 pr-3">Exit</th>
                  <th className="py-1.5 pr-3">Fees+GST</th>
                  <th className="py-1.5 pr-3">Funding</th>
                  <th className="py-1.5">Net P&amp;L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono text-[11px]">
                {trades.map((t) => (
                  <tr key={t.trade_id}>
                    <td className="py-1.5 pr-3 text-white">{t.symbol} {t.side} ({t.leverage}x)</td>
                    <td className="py-1.5 pr-3">{t.exit_reason}</td>
                    <td className="py-1.5 pr-3">₹{t.fees_gst_inr}</td>
                    <td className="py-1.5 pr-3">₹{t.funding_inr}</td>
                    <td className="py-1.5">₹{t.net_pnl_inr}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2">
      <div className="text-[10px] uppercase tracking-wider text-slate-500">{label}</div>
      <div className="mt-0.5 font-mono text-xs text-slate-100">{value}</div>
    </div>
  );
}
