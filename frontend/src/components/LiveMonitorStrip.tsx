"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  fetchLiveSnapshot,
  getLiveWebSocketUrl,
  LiveSnapshotResponse,
} from "@/lib/api";

function fmt(val: string | null | undefined, digits = 2): string {
  if (!val) return "—";
  const n = Number(val);
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function statusBadgeClass(status: string): string {
  if (status === "LIVE") {
    return "border-emerald-500/50 bg-emerald-950/60 text-emerald-300";
  }
  if (status === "STALE") {
    return "border-amber-500/50 bg-amber-950/60 text-amber-300";
  }
  return "border-rose-500/50 bg-rose-950/60 text-rose-300";
}

export function LiveMonitorStrip() {
  const [snapshot, setSnapshot] = useState<LiveSnapshotResponse | null>(null);
  const [streamMode, setStreamMode] = useState<"ws" | "rest_fallback">("rest_fallback");
  const retryRef = useRef(0);

  useEffect(() => {
    let active = true;
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let fallbackInterval: ReturnType<typeof setInterval> | null = null;

    const pollSnapshot = async () => {
      try {
        const snap = await fetchLiveSnapshot();
        if (active) setSnapshot(snap);
      } catch {
        // Keep last state; status badge surfaces staleness/disconnect honestly
      }
    };

    const connect = () => {
      if (!active) return;
      try {
        ws = new WebSocket(getLiveWebSocketUrl());
        ws.onopen = () => {
          if (!active) return;
          retryRef.current = 0;
          setStreamMode("ws");
        };
        ws.onmessage = (event) => {
          if (!active) return;
          try {
            const parsed: LiveSnapshotResponse = JSON.parse(event.data);
            setSnapshot(parsed);
          } catch {
            // ignore malformed frame
          }
        };
        ws.onerror = () => {
          ws?.close();
        };
        ws.onclose = () => {
          if (!active) return;
          setStreamMode("rest_fallback");
          retryRef.current += 1;
          const delay = Math.min(1000 * 2 ** (retryRef.current - 1), 15000);
          reconnectTimer = setTimeout(connect, delay);
        };
      } catch {
        setStreamMode("rest_fallback");
      }
    };

    pollSnapshot();
    connect();
    fallbackInterval = setInterval(() => {
      if (ws?.readyState !== WebSocket.OPEN) {
        pollSnapshot();
      }
    }, 3000);

    return () => {
      active = false;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (fallbackInterval) clearInterval(fallbackInterval);
      ws?.close();
    };
  }, []);

  const instruments = snapshot ? Object.values(snapshot.instruments) : [];

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/90 p-4 shadow-md">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
            Live Market Monitor
          </h2>
          <span
            className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase ${statusBadgeClass(
              snapshot?.status ?? "DISCONNECTED"
            )}`}
          >
            {snapshot?.status ?? "DISCONNECTED"}
          </span>
          <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-300">
            stream: {streamMode}
          </span>
        </div>
        {snapshot && (
          <div className="font-mono text-[10px] text-slate-400">
            WS {snapshot.ws_health.connected ? "UP" : "DOWN"} &middot;{" "}
            {snapshot.ws_health.messages_per_second.toFixed(1)} msg/s &middot;{" "}
            reconnects: {snapshot.ws_health.reconnect_count} &middot;{" "}
            updated: {new Date(snapshot.generated_at_utc).toISOString().replace(".000Z", "Z")}
          </div>
        )}
      </div>

      {instruments.length === 0 ? (
        <div className="text-xs text-slate-400">
          Connecting to live Delta Exchange India stream...
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {instruments.map((inst) => (
            <div
              key={inst.symbol}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-3 text-xs"
            >
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-white">{inst.symbol}</span>
                  <span
                    className={`rounded-full border px-1.5 py-0.5 text-[9px] font-bold uppercase ${statusBadgeClass(
                      inst.status
                    )}`}
                  >
                    {inst.status}
                  </span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[9px] text-sky-300">
                    {inst.source}
                  </span>
                </div>
                <div className="mt-1 font-mono text-[10px] text-slate-400">
                  Spread: {fmt(inst.spread_bps, 2)} bps &middot; Basis:{" "}
                  {fmt(inst.mark_index_basis_bps, 2)} bps &middot; Funding 8h:{" "}
                  {inst.funding_rate_pct_raw ? `${fmt(inst.funding_rate_pct_raw, 4)}%` : "—"} &middot;{" "}
                  Age: {inst.age_seconds !== null ? `${inst.age_seconds.toFixed(1)}s` : "—"}
                </div>
              </div>
              <div className="text-right font-mono">
                <div className="text-lg font-bold text-white">
                  ${fmt(inst.last_price, inst.symbol === "BTCUSD" ? 1 : 2)}
                </div>
                <div className="text-[10px] text-slate-400">
                  Mark ${fmt(inst.mark_price, inst.symbol === "BTCUSD" ? 1 : 2)} &middot; Idx $
                  {fmt(inst.index_price, inst.symbol === "BTCUSD" ? 1 : 2)}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
