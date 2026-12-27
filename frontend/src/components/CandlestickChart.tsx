"use client";

import React, { useEffect, useRef } from "react";
import {
  ColorType,
  createChart,
  IChartApi,
  UTCTimestamp,
} from "lightweight-charts";
import type { Candle } from "@/lib/api";

interface CandlestickChartProps {
  candles: Candle[];
  symbol: string;
  timeframe: string;
}

export function CandlestickChart({
  candles,
  symbol,
  timeframe,
}: CandlestickChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#0f172a" },
        textColor: "#cbd5e1",
      },
      grid: {
        vertLines: { color: "#1e293b" },
        horzLines: { color: "#1e293b" },
      },
      width: el.clientWidth,
      height: 300,
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        borderColor: "#334155",
      },
      rightPriceScale: {
        borderColor: "#334155",
      },
    });
    chartRef.current = chart;

    const series = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    const data = candles.map((c) => ({
      time: Math.floor(new Date(c.timestamp_utc).getTime() / 1000) as UTCTimestamp,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));

    series.setData(data);
    chart.timeScale().fitContent();

    const handleResize = () => {
      if (containerRef.current && chartRef.current) {
        chartRef.current.applyOptions({
          width: containerRef.current.clientWidth,
        });
      }
    };
    window.addEventListener("resize", handleResize);

    return () => {
      window.removeEventListener("resize", handleResize);
      chart.remove();
      chartRef.current = null;
    };
  }, [candles, symbol, timeframe]);

  if (candles.length === 0) {
    return (
      <div className="flex h-[300px] items-center justify-center rounded-lg border border-dashed border-slate-700 bg-slate-900/50 text-sm text-slate-400">
        No stored {timeframe} candles yet for {symbol}. Click &ldquo;Sync Candles&rdquo; to fetch real Delta Exchange data.
      </div>
    );
  }

  return <div ref={containerRef} className="w-full overflow-hidden rounded-lg border border-slate-800" />;
}
