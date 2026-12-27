from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections import deque
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

import websockets

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.schemas.live import (
    LiveInstrumentState,
    LiveSnapshotResponse,
    LiveStatus,
    LiveWSHealth,
)

logger = logging.getLogger(__name__)

BPS_MULT = Decimal("10000")
HUNDRED = Decimal("100")
TWO = Decimal("2")
ZERO = Decimal("0")

KNOWN_PRODUCT_IDS = {
    "BTCUSD": 27,
    "XAUTUSD": 131253,
}


def to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value))
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _q(val: Decimal | None, places: str = "0.0001") -> Decimal | None:
    if val is None:
        return None
    return val.quantize(Decimal(places), rounding=ROUND_HALF_UP)


def parse_delta_timestamp_utc(raw_ts: Any) -> datetime:
    """Normalize Delta timestamps (microseconds, milliseconds, or seconds) to UTC datetime."""
    if raw_ts is None:
        return datetime.now(timezone.utc)
    ts = float(raw_ts)
    if ts > 1e14:  # microseconds
        ts /= 1_000_000.0
    elif ts > 1e11:  # milliseconds
        ts /= 1_000.0
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def compute_reconnect_backoff(
    attempt: int,
    base: float = 1.0,
    cap: float = 30.0,
    jitter: float = 0.25,
) -> float:
    """Exponential backoff with bounded jitter."""
    exp = min(base * (2 ** max(0, attempt - 1)), cap)
    if jitter <= 0:
        return exp
    return round(max(0.1, exp + random.uniform(-jitter * exp, jitter * exp)), 3)


def compute_freshness(
    last_update_utc: datetime | None,
    stale_after_seconds: float,
    now_utc: datetime | None = None,
) -> tuple[float | None, LiveStatus]:
    now = now_utc or datetime.now(timezone.utc)
    if last_update_utc is None:
        return None, LiveStatus.DISCONNECTED
    ts = (
        last_update_utc.replace(tzinfo=timezone.utc)
        if last_update_utc.tzinfo is None
        else last_update_utc.astimezone(timezone.utc)
    )
    age = round(max(0.0, (now - ts).total_seconds()), 2)
    if age <= stale_after_seconds:
        return age, LiveStatus.LIVE
    return age, LiveStatus.STALE


class DeltaLiveMonitor:
    """Async in-memory real-time monitor for Delta Exchange India (public WS + REST fallback).

    Safety guarantees:
    - Public market data only (no API keys, no orders).
    - Uses verified public-socket channels (`trades`, `candlestick_1m`) plus automatic
      REST polling fallback for ticker fields (mark/index/bid/ask/funding/OI) so snapshots
      never stall or serve stale data disguised as live.
    - All prices/spreads/basis/funding stored as Python Decimal in strict UTC.
    """

    def __init__(
        self,
        settings: Settings,
        delta_adapter: DeltaAdapter,
        stale_after_seconds: float = 15.0,
        rest_poll_interval_seconds: float = 3.0,
    ) -> None:
        self._settings = settings
        self._delta = delta_adapter
        self._ws_url = settings.delta_ws_url
        self._symbols = settings.tracked_symbol_list
        self._stale_after_seconds = stale_after_seconds
        self._rest_poll_interval = rest_poll_interval_seconds

        self._lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task[Any]] = []
        self._msg_times: deque[float] = deque(maxlen=500)

        self._ws_connected = False
        self._started_at: datetime | None = None
        self._reconnect_count = 0
        self._messages_total = 0
        self._last_message_utc: datetime | None = None
        self._last_error: str | None = None
        self._accepted_channels: list[str] = []
        self._rejected_channels: list[dict[str, Any]] = []
        self._rest_fallback_active = True

        self._states: dict[str, LiveInstrumentState] = {
            sym: LiveInstrumentState(
                exchange="delta_india",
                instrument_id=f"delta_india:{sym}",
                symbol=sym,
                product_id=KNOWN_PRODUCT_IDS.get(sym),
                source="rest_fallback",
                status=LiveStatus.DISCONNECTED,
            )
            for sym in self._symbols
        }

    async def start(self) -> None:
        if self._tasks:
            return
        self._stop_event.clear()
        self._started_at = datetime.now(timezone.utc)
        # Prime state immediately with one REST poll so snapshot is populated right away
        await self.poll_rest_once()
        self._tasks = [
            asyncio.create_task(self._ws_loop(), name="delta-live-ws"),
            asyncio.create_task(self._rest_fallback_loop(), name="delta-rest-fallback"),
        ]

    async def stop(self) -> None:
        self._stop_event.set()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self._ws_connected = False

    def _recompute_derived(self, st: LiveInstrumentState) -> None:
        if st.best_bid is not None and st.best_ask is not None and st.best_ask >= st.best_bid:
            st.spread = _q(st.best_ask - st.best_bid, "0.000001")
            mid = (st.best_bid + st.best_ask) / TWO
            if mid > ZERO:
                st.spread_bps = _q((st.spread / mid) * BPS_MULT, "0.01")
        if st.mark_price is not None and st.index_price is not None and st.index_price > ZERO:
            st.mark_index_basis = _q(st.mark_price - st.index_price, "0.000001")
            st.mark_index_basis_bps = _q((st.mark_index_basis / st.index_price) * BPS_MULT, "0.01")
        if st.funding_rate_pct_raw is not None:
            st.funding_rate_8h_fraction = _q(st.funding_rate_pct_raw / HUNDRED, "0.00000001")

    async def apply_ws_payload(self, payload: dict[str, Any]) -> str | None:
        """Apply a decoded Delta public WebSocket JSON payload. Returns symbol updated or None."""
        msg_type = str(payload.get("type", ""))
        now_utc = datetime.now(timezone.utc)

        if msg_type == "subscriptions":
            accepted: list[str] = []
            rejected: list[dict[str, Any]] = []
            for ch in payload.get("channels") or []:
                if isinstance(ch, dict):
                    if ch.get("error"):
                        rejected.append({"name": ch.get("name"), "error": ch.get("error")})
                    elif ch.get("name"):
                        accepted.append(str(ch["name"]))
            async with self._lock:
                self._accepted_channels = accepted
                self._rejected_channels = rejected
            return None

        if msg_type in ("heartbeat", "error", ""):
            return None

        symbol = str(payload.get("symbol", "")).upper()
        if not symbol or symbol not in self._states:
            return None

        ts_utc = parse_delta_timestamp_utc(payload.get("timestamp"))
        seq = payload.get("sequence_no") or payload.get("seq_no")

        async with self._lock:
            st = self._states[symbol]
            if msg_type == "trades":
                price = to_decimal(payload.get("price"))
                if price is not None:
                    st.last_price = price
                st.last_trade_size = to_decimal(payload.get("size"))
                buyer_role = payload.get("buyer_role")
                st.last_trade_side = "buy" if buyer_role == "taker" else ("sell" if buyer_role == "maker" else None)
            elif msg_type.startswith("candlestick_"):
                st.candle_1m_open = to_decimal(payload.get("open"))
                st.candle_1m_high = to_decimal(payload.get("high"))
                st.candle_1m_low = to_decimal(payload.get("low"))
                close_px = to_decimal(payload.get("close"))
                if close_px is not None:
                    st.candle_1m_close = close_px
                    st.last_price = close_px
                st.candle_1m_volume = to_decimal(payload.get("volume"))
                if payload.get("candle_start_time") is not None:
                    st.candle_1m_timestamp_utc = parse_delta_timestamp_utc(payload.get("candle_start_time"))
            elif msg_type == "v2/ticker":
                if payload.get("close") is not None:
                    st.last_price = to_decimal(payload.get("close"))
                if payload.get("mark_price") is not None:
                    st.mark_price = to_decimal(payload.get("mark_price"))
                if payload.get("spot_price") is not None:
                    st.index_price = to_decimal(payload.get("spot_price"))
                if payload.get("funding_rate") is not None:
                    st.funding_rate_pct_raw = to_decimal(payload.get("funding_rate"))
                if payload.get("oi") is not None:
                    st.open_interest = to_decimal(payload.get("oi"))
                quotes = payload.get("quotes") or {}
                if quotes.get("best_bid") is not None:
                    st.best_bid = to_decimal(quotes.get("best_bid"))
                if quotes.get("best_ask") is not None:
                    st.best_ask = to_decimal(quotes.get("best_ask"))
            else:
                return None

            if seq is not None:
                try:
                    seq_int = int(seq)
                    if st.sequence_id is None or seq_int >= st.sequence_id:
                        st.sequence_id = seq_int
                except (TypeError, ValueError):
                    pass

            st.last_ws_update_utc = ts_utc
            st.last_update_utc = ts_utc
            st.source = "ws"
            st.ws_messages_count += 1
            self._recompute_derived(st)

            self._messages_total += 1
            self._last_message_utc = now_utc
            self._msg_times.append(time.monotonic())

        return symbol

    async def poll_rest_once(self) -> None:
        """Fetch live REST tickers for all tracked symbols as fallback / ticker enrichment."""
        for sym in self._symbols:
            try:
                ticker = await self._delta.get_ticker(sym)
                async with self._lock:
                    st = self._states[sym]
                    st.product_id = ticker.instrument_id or st.product_id
                    if ticker.mark_price is not None:
                        st.mark_price = to_decimal(ticker.mark_price)
                    if ticker.spot_price is not None:
                        st.index_price = to_decimal(ticker.spot_price)
                    if ticker.best_bid is not None:
                        st.best_bid = to_decimal(ticker.best_bid)
                    if ticker.best_ask is not None:
                        st.best_ask = to_decimal(ticker.best_ask)
                    if ticker.funding_rate is not None:
                        st.funding_rate_pct_raw = to_decimal(ticker.funding_rate)
                    if ticker.open_interest is not None:
                        st.open_interest = to_decimal(ticker.open_interest)

                    now = datetime.now(timezone.utc)
                    ws_age, _ws_status = compute_freshness(
                        st.last_ws_update_utc, self._stale_after_seconds, now
                    )
                    # Only override last_price and source if WS is not fresh
                    if ws_age is None or ws_age > self._stale_after_seconds:
                        if ticker.last_price is not None:
                            st.last_price = to_decimal(ticker.last_price)
                        st.source = "rest_fallback"
                        st.last_update_utc = ticker.exchange_timestamp_utc
                    st.last_rest_update_utc = ticker.exchange_timestamp_utc
                    self._recompute_derived(st)
            except Exception as exc:
                async with self._lock:
                    self._last_error = f"REST fallback error ({sym}): {exc}"
                logger.warning("REST fallback poll failed for %s: %s", sym, exc)

    async def _rest_fallback_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._rest_poll_interval)
                break
            except asyncio.TimeoutError:
                await self.poll_rest_once()

    async def _ws_loop(self) -> None:
        subscribe_msg = {
            "type": "subscribe",
            "payload": {
                "channels": [
                    {"name": "trades", "symbols": self._symbols},
                    {"name": "candlestick_1m", "symbols": self._symbols},
                ]
            },
        }
        attempt = 0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    self._ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                    open_timeout=15,
                ) as ws:
                    attempt = 0
                    async with self._lock:
                        self._ws_connected = True
                    await ws.send(json.dumps(subscribe_msg))
                    while not self._stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
                        except asyncio.TimeoutError:
                            continue
                        try:
                            payload = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(payload, dict):
                            await self.apply_ws_payload(payload)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                async with self._lock:
                    self._ws_connected = False
                    self._reconnect_count += 1
                    self._last_error = f"WS error: {exc}"
                attempt += 1
                delay = compute_reconnect_backoff(attempt)
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                    break
                except asyncio.TimeoutError:
                    continue

    async def get_snapshot(self) -> LiveSnapshotResponse:
        now = datetime.now(timezone.utc)
        now_mono = time.monotonic()
        async with self._lock:
            recent_msgs = sum(1 for t in self._msg_times if now_mono - t <= 10.0)
            mps = round(recent_msgs / 10.0, 2)
            uptime = (
                round(max(0.0, (now - self._started_at).total_seconds()), 2)
                if self._started_at
                else 0.0
            )

            instruments_copy: dict[str, LiveInstrumentState] = {}
            statuses: list[LiveStatus] = []
            for sym, st in self._states.items():
                age, status = compute_freshness(
                    st.last_update_utc, self._stale_after_seconds, now
                )
                ws_age, _ = compute_freshness(
                    st.last_ws_update_utc, self._stale_after_seconds, now
                )
                source = "ws" if (self._ws_connected and ws_age is not None and ws_age <= self._stale_after_seconds) else "rest_fallback"
                instruments_copy[sym] = st.model_copy(
                    update={"age_seconds": age, "status": status, "source": source}
                )
                statuses.append(status)

            if any(s == LiveStatus.LIVE for s in statuses):
                overall = LiveStatus.LIVE
            elif any(s == LiveStatus.STALE for s in statuses):
                overall = LiveStatus.STALE
            else:
                overall = LiveStatus.DISCONNECTED

            health = LiveWSHealth(
                ws_url=self._ws_url,
                connected=self._ws_connected,
                started_at_utc=self._started_at,
                uptime_seconds=uptime,
                reconnect_count=self._reconnect_count,
                messages_total=self._messages_total,
                messages_per_second=mps,
                last_message_utc=self._last_message_utc,
                last_error=self._last_error,
                accepted_channels=list(self._accepted_channels),
                rejected_channels=list(self._rejected_channels),
                rest_fallback_active=self._rest_fallback_active,
                rest_poll_interval_seconds=self._rest_poll_interval,
            )

        return LiveSnapshotResponse(
            paper_trading_only=self._settings.paper_trading_only,
            real_order_placement_enabled=self._settings.real_order_placement_enabled,
            exchange="delta_india",
            status=overall,
            generated_at_utc=now,
            ws_health=health,
            instruments=instruments_copy,
        )
