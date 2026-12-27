"""Lightweight optional Delta Exchange India public WebSocket tape & L2 recorder.

Writes append-only timestamped JSONL under data/raw/delta_tape/ for future
Phase 11 / order-flow research. Public read-only streams only — no API keys, no orders.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import get_settings


def _parse_delta_ts_utc(raw_ts: Any) -> str:
    if raw_ts is None:
        return datetime.now(timezone.utc).isoformat()
    ts = float(raw_ts)
    if ts > 1e14:
        ts /= 1_000_000.0
    elif ts > 1e11:
        ts /= 1_000.0
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def normalize_ws_message(raw_text: str, received_at_utc: datetime | None = None) -> dict[str, Any] | None:
    """Normalize a raw Delta public WebSocket JSON frame into an append-only tape record."""
    recv = received_at_utc or datetime.now(timezone.utc)
    try:
        payload = json.loads(raw_text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None

    msg_type = payload.get("type")
    if not msg_type or msg_type in ("subscriptions", "heartbeat"):
        return None

    symbol = payload.get("symbol")
    exch_ts = _parse_delta_ts_utc(payload.get("timestamp"))
    return {
        "exchange": "delta_india",
        "channel": msg_type,
        "symbol": symbol,
        "exchange_timestamp_utc": exch_ts,
        "received_at_utc": recv.isoformat(),
        "payload": payload,
    }


def compute_backoff_seconds(attempt: int, base: float = 1.0, cap: float = 30.0) -> float:
    return min(base * (2 ** max(0, attempt - 1)), cap)


async def record_delta_tape(
    ws_url: str,
    symbols: list[str],
    out_dir: Path,
    channels: list[str] | None = None,
    duration_seconds: float | None = None,
    max_messages: int | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = out_dir / f"delta_tape_{stamp}.jsonl"

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass  # Windows event loop fallback uses KeyboardInterrupt

    # Verified live on wss://public-socket.india.delta.exchange:
    # 'trades' and 'candlestick_1m' are accepted on the unauthenticated public socket.
    active_channels = channels or ["trades", "candlestick_1m"]
    subscribe_msg = {
        "type": "subscribe",
        "payload": {
            "channels": [{"name": ch, "symbols": symbols} for ch in active_channels]
        },
    }

    captured = 0
    reconnects = 0
    channels_seen: dict[str, int] = {}
    started_at = datetime.now(timezone.utc)

    with out_path.open("a", encoding="utf-8") as fh:
        attempt = 0
        try:
            while not stop_event.is_set():
                if duration_seconds is not None:
                    elapsed = (datetime.now(timezone.utc) - started_at).total_seconds()
                    if elapsed >= duration_seconds:
                        break
                if max_messages is not None and captured >= max_messages:
                    break

                try:
                    async with websockets.connect(ws_url, ping_interval=20, ping_timeout=20) as ws:
                        attempt = 0
                        await ws.send(json.dumps(subscribe_msg))
                        while not stop_event.is_set():
                            remaining = None
                            if duration_seconds is not None:
                                remaining = duration_seconds - (
                                    datetime.now(timezone.utc) - started_at
                                ).total_seconds()
                                if remaining <= 0:
                                    break
                            timeout = min(remaining, 5.0) if remaining is not None else 5.0
                            try:
                                frame = await asyncio.wait_for(ws.recv(), timeout=timeout)
                            except asyncio.TimeoutError:
                                continue

                            record = normalize_ws_message(frame)
                            if record is None:
                                continue
                            fh.write(json.dumps(record) + "\n")
                            fh.flush()
                            captured += 1
                            ch = str(record["channel"])
                            channels_seen[ch] = channels_seen.get(ch, 0) + 1

                            if max_messages is not None and captured >= max_messages:
                                break
                except (OSError, websockets.WebSocketException):
                    if stop_event.is_set():
                        break
                    attempt += 1
                    reconnects += 1
                    await asyncio.sleep(compute_backoff_seconds(attempt))
        except KeyboardInterrupt:
            pass

    return {
        "ws_url": ws_url,
        "symbols": symbols,
        "output_file": str(out_path),
        "captured_messages": captured,
        "channels_seen": channels_seen,
        "reconnects": reconnects,
        "started_at_utc": started_at.isoformat(),
        "ended_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="MarketMind AI — Delta Public WS Tape/L2 Recorder")
    parser.add_argument("--symbols", default="BTCUSD,XAUTUSD", help="Comma-separated Delta symbols")
    parser.add_argument("--duration", type=float, default=None, help="Optional duration in seconds")
    parser.add_argument("--max-messages", type=int, default=None, help="Optional max messages to record")
    args = parser.parse_args()

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    out_dir = settings.parquet_root / "raw" / "delta_tape"
    summary = asyncio.run(
        record_delta_tape(
            ws_url=settings.delta_ws_url,
            symbols=symbols,
            out_dir=out_dir,
            duration_seconds=args.duration,
            max_messages=args.max_messages,
        )
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
