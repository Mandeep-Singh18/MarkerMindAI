from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.paper.execution_sim import simulate_fill
from app.paper.order_models import EngineState, OrderStatus, OrderType, PositionStatus
from app.paper.position_monitor import (
    compute_funding_delta_inr,
    evaluate_open_position_on_mark,
)
from app.risk.margin_calculator import (
    HUNDRED,
    ZERO,
    compute_margin_and_costs,
    q_dec,
)
from app.risk.risk_gate import PortfolioState
from app.schemas.live import LiveStatus
from app.services.live_monitor import DeltaLiveMonitor
from app.services.risk_backtest_service import RiskBacktestService
from app.services.strategy_service import StrategyService
from app.storage.models import (
    ExecutionJournalRecord,
    PaperEquitySnapshotRecord,
    PaperOrderRecord,
    PaperPositionRecord,
    PaperTradeRecord,
)


def _as_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


class PaperTradingEngine:
    """Internal live-market paper trading engine strictly isolated under ledger='live_paper'.

    Safety invariants:
    - Real order placement is permanently disabled.
    - Starts strictly at `25x` isolated baseline leverage; NEVER auto-escalates leverage.
    - Only the independent Phase 7 RiskGate can approve new paper entries.
    - All calculations use exact Python Decimal in strict UTC.
    """

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        live_monitor: DeltaLiveMonitor,
        strategy_service: StrategyService,
        risk_service: RiskBacktestService,
        ledger: str = "live_paper",
        active_leverage: int | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._live_monitor = live_monitor
        self._strategy_service = strategy_service
        self._risk_service = risk_service
        self.ledger = ledger
        # Always start at 25x baseline; never auto-escalate
        self.active_leverage = active_leverage if active_leverage is not None else settings.default_paper_leverage
        self.starting_equity_inr = Decimal(str(settings.virtual_account_balance_inr))
        self.state = EngineState.PAUSED

    def _log_event(self, session: Session, event_type: str, message: str, symbol: str | None = None, details: dict | None = None) -> None:
        session.add(
            ExecutionJournalRecord(
                ledger=self.ledger,
                event_type=event_type,
                symbol=symbol,
                message=message,
                details=details or {},
            )
        )

    def _compute_account_state(self, session: Session, now_utc: datetime) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, int, dict[str, int]]:
        closed_trades = session.scalars(
            select(PaperTradeRecord)
            .where(PaperTradeRecord.ledger == self.ledger)
            .order_by(PaperTradeRecord.closed_at_utc.asc())
        ).all()

        realized_total = sum((Decimal(t.net_pnl_inr) for t in closed_trades), ZERO)
        today = now_utc.date()
        daily_realized = sum(
            (Decimal(t.net_pnl_inr) for t in closed_trades if _as_utc(t.closed_at_utc).date() == today),
            ZERO,
        )
        consecutive_losses = 0
        for t in reversed(closed_trades):
            if Decimal(t.net_pnl_inr) < ZERO:
                consecutive_losses += 1
            else:
                break

        open_positions = session.scalars(
            select(PaperPositionRecord).where(
                PaperPositionRecord.ledger == self.ledger,
                PaperPositionRecord.status == PositionStatus.OPEN.value,
            )
        ).all()
        margin_used = sum((Decimal(p.margin_used_inr) for p in open_positions), ZERO)
        open_risk = sum((Decimal(p.est_risk_loss_inr) for p in open_positions), ZERO)
        pos_by_sym: dict[str, int] = {}
        for p in open_positions:
            pos_by_sym[p.symbol] = pos_by_sym.get(p.symbol, 0) + 1

        equity = self.starting_equity_inr + realized_total
        available_margin = max(ZERO, equity - margin_used)
        return equity, available_margin, margin_used, open_risk, daily_realized, consecutive_losses, pos_by_sym

    async def get_status(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        snap = await self._live_monitor.get_snapshot()

        with self._session_factory() as session:
            equity, avail_margin, margin_used, open_risk, daily_pnl, loss_streak, pos_by_sym = (
                self._compute_account_state(session, now)
            )
            open_positions = session.scalars(
                select(PaperPositionRecord).where(
                    PaperPositionRecord.ledger == self.ledger,
                    PaperPositionRecord.status == PositionStatus.OPEN.value,
                )
            ).all()
            upnl_total = ZERO
            for p in open_positions:
                st = snap.instruments.get(p.symbol)
                if st and st.mark_price is not None:
                    diff = (st.mark_price - Decimal(p.entry_price)) if p.side == "LONG" else (Decimal(p.entry_price) - st.mark_price)
                    upnl_total += diff * Decimal(p.quantity_asset) * self._risk_service.policy.usd_to_inr

            closed_count = len(
                session.scalars(
                    select(PaperTradeRecord.id).where(PaperTradeRecord.ledger == self.ledger)
                ).all()
            )
            pending_count = len(
                session.scalars(
                    select(PaperOrderRecord.id).where(
                        PaperOrderRecord.ledger == self.ledger,
                        PaperOrderRecord.status.in_([OrderStatus.PENDING.value, OrderStatus.PARTIALLY_FILLED.value]),
                    )
                ).all()
            )

        open_risk_pct = q_dec((open_risk / equity) * HUNDRED, "0.01") if equity > ZERO else ZERO
        daily_loss_pct = q_dec((min(ZERO, daily_pnl) / equity) * HUNDRED, "0.01") if equity > ZERO else ZERO

        return {
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "ledger": self.ledger,
            "engine_state": self.state.value,
            "active_leverage": self.active_leverage,
            "starting_equity_inr": str(q_dec(self.starting_equity_inr, "0.01")),
            "equity_inr": str(q_dec(equity, "0.01")),
            "unrealized_pnl_inr": str(q_dec(upnl_total, "0.01")),
            "margin_used_inr": str(q_dec(margin_used, "0.01")),
            "available_margin_inr": str(q_dec(avail_margin, "0.01")),
            "open_risk_inr": str(q_dec(open_risk, "0.01")),
            "open_risk_pct": str(open_risk_pct),
            "daily_realized_pnl_inr": str(q_dec(daily_pnl, "0.01")),
            "daily_loss_pct": str(daily_loss_pct),
            "consecutive_losses": loss_streak,
            "paused_by_loss_streak": loss_streak >= self._risk_service.policy.consecutive_loss_pause_count,
            "open_positions_count": sum(pos_by_sym.values()),
            "pending_orders_count": pending_count,
            "closed_trades_count": closed_count,
            "feed_status": snap.status.value,
            "checked_at_utc": now.isoformat(),
        }

    async def get_positions(self) -> dict[str, Any]:
        snap = await self._live_monitor.get_snapshot()
        with self._session_factory() as session:
            rows = session.scalars(
                select(PaperPositionRecord)
                .where(
                    PaperPositionRecord.ledger == self.ledger,
                    PaperPositionRecord.status == PositionStatus.OPEN.value,
                )
                .order_by(PaperPositionRecord.opened_at_utc.desc())
            ).all()
        items: list[dict[str, Any]] = []
        for p in rows:
            st = snap.instruments.get(p.symbol)
            mark = st.mark_price if st else None
            upnl = None
            sl_dist = p.stop_loss_distance_pct
            liq_dist = p.liquidation_distance_pct
            if mark is not None:
                spec = self._risk_service.load_contract_spec(p.symbol)
                chk = evaluate_open_position_on_mark(
                    spec=spec,
                    side=p.side,
                    quantity_asset=Decimal(p.quantity_asset),
                    entry_price=Decimal(p.entry_price),
                    stop_loss=Decimal(p.stop_loss),
                    take_profit=Decimal(p.take_profit),
                    liquidation_price=Decimal(p.liquidation_price),
                    mark_price=mark,
                    fx_usd_to_inr=self._risk_service.policy.usd_to_inr,
                    gst_rate=self._risk_service.policy.gst_rate,
                    fee_includes_gst=self._risk_service.policy.fee_includes_gst,
                )
                upnl = str(chk.unrealized_pnl_inr)
                sl_dist = str(chk.stop_loss_distance_pct)
                liq_dist = str(chk.liquidation_distance_pct)
            items.append(
                {
                    "position_id": p.position_id,
                    "ledger": p.ledger,
                    "symbol": p.symbol,
                    "side": p.side,
                    "leverage": p.leverage,
                    "sizing_mode": p.sizing_mode,
                    "lots": p.lots,
                    "quantity_asset": p.quantity_asset,
                    "entry_price": p.entry_price,
                    "mark_price": str(mark) if mark is not None else None,
                    "stop_loss": p.stop_loss,
                    "take_profit": p.take_profit,
                    "liquidation_price": p.liquidation_price,
                    "notional_usd": p.notional_usd,
                    "notional_inr": p.notional_inr,
                    "margin_used_inr": p.margin_used_inr,
                    "available_margin_after_inr": p.available_margin_after_inr,
                    "stop_loss_distance_pct": sl_dist,
                    "liquidation_distance_pct": liq_dist,
                    "unrealized_pnl_inr": upnl,
                    "funding_accrued_inr": p.funding_accrued_inr,
                    "opened_at_utc": _as_utc(p.opened_at_utc).isoformat(),
                }
            )
        return {"ledger": self.ledger, "count": len(items), "positions": items}

    def get_orders(self, limit: int = 50) -> dict[str, Any]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(PaperOrderRecord)
                .where(PaperOrderRecord.ledger == self.ledger)
                .order_by(PaperOrderRecord.created_at_utc.desc())
                .limit(limit)
            ).all()
        return {
            "ledger": self.ledger,
            "count": len(rows),
            "orders": [
                {
                    "order_id": o.order_id,
                    "symbol": o.symbol,
                    "side": o.side,
                    "order_type": o.order_type,
                    "status": o.status,
                    "leverage": o.leverage,
                    "sizing_mode": o.sizing_mode,
                    "lots_requested": o.lots_requested,
                    "lots_filled": o.lots_filled,
                    "limit_price": o.limit_price,
                    "avg_fill_price": o.avg_fill_price,
                    "stop_loss": o.stop_loss,
                    "take_profit": o.take_profit,
                    "fees_gst_inr": o.fees_gst_inr,
                    "slippage_inr": o.slippage_inr,
                    "strategy_id": o.strategy_id,
                    "created_at_utc": _as_utc(o.created_at_utc).isoformat(),
                }
                for o in rows
            ],
        }

    def get_trades(self, limit: int = 50) -> dict[str, Any]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(PaperTradeRecord)
                .where(PaperTradeRecord.ledger == self.ledger)
                .order_by(PaperTradeRecord.closed_at_utc.desc())
                .limit(limit)
            ).all()
        return {
            "ledger": self.ledger,
            "count": len(rows),
            "trades": [
                {
                    "trade_id": t.trade_id,
                    "position_id": t.position_id,
                    "symbol": t.symbol,
                    "side": t.side,
                    "leverage": t.leverage,
                    "sizing_mode": t.sizing_mode,
                    "lots": t.lots,
                    "entry_price": t.entry_price,
                    "exit_price": t.exit_price,
                    "exit_reason": t.exit_reason,
                    "gross_pnl_inr": t.gross_pnl_inr,
                    "fees_gst_inr": t.fees_gst_inr,
                    "funding_inr": t.funding_inr,
                    "slippage_inr": t.slippage_inr,
                    "liquidation_penalty_inr": t.liquidation_penalty_inr,
                    "net_pnl_inr": t.net_pnl_inr,
                    "r_multiple": t.r_multiple,
                    "stop_loss_distance_pct": t.stop_loss_distance_pct,
                    "liquidation_distance_pct": t.liquidation_distance_pct,
                    "opened_at_utc": _as_utc(t.opened_at_utc).isoformat(),
                    "closed_at_utc": _as_utc(t.closed_at_utc).isoformat(),
                }
                for t in rows
            ],
        }

    def _close_position_record(
        self,
        session: Session,
        pos: PaperPositionRecord,
        exit_price: Decimal,
        exit_reason: str,
        exit_fee_gst_inr: Decimal,
        liq_penalty_inr: Decimal,
        now_utc: datetime,
    ) -> PaperTradeRecord:
        entry_px = Decimal(pos.entry_price)
        qty = Decimal(pos.quantity_asset)
        fx = self._risk_service.policy.usd_to_inr
        gross_usd = (exit_price - entry_px) * qty if pos.side == "LONG" else (entry_px - exit_price) * qty
        gross_inr = q_dec(gross_usd * fx, "0.01")
        total_fees = q_dec(Decimal(pos.entry_fees_gst_inr) + exit_fee_gst_inr, "0.01")
        funding = Decimal(pos.funding_accrued_inr)
        slippage = Decimal(pos.entry_slippage_inr)
        net_inr = gross_inr - total_fees - funding - slippage - liq_penalty_inr
        if exit_reason == "LIQUIDATION":
            net_inr = max(-Decimal(pos.margin_used_inr), net_inr)
        net_inr = q_dec(net_inr, "0.01")
        est_risk = Decimal(pos.est_risk_loss_inr)
        r_mult = q_dec(net_inr / est_risk, "0.01") if est_risk > ZERO else ZERO

        pos.status = PositionStatus.CLOSED.value
        pos.closed_at_utc = now_utc

        trade = PaperTradeRecord(
            trade_id=f"PT-{uuid.uuid4().hex[:10].upper()}",
            position_id=pos.position_id,
            ledger=self.ledger,
            symbol=pos.symbol,
            side=pos.side,
            leverage=pos.leverage,
            sizing_mode=pos.sizing_mode,
            lots=pos.lots,
            entry_price=pos.entry_price,
            exit_price=str(q_dec(exit_price, "0.0001")),
            exit_reason=exit_reason,
            gross_pnl_inr=str(gross_inr),
            fees_gst_inr=str(total_fees),
            funding_inr=str(funding),
            slippage_inr=str(slippage),
            liquidation_penalty_inr=str(q_dec(liq_penalty_inr, "0.01")),
            net_pnl_inr=str(net_inr),
            r_multiple=str(r_mult),
            stop_loss_distance_pct=pos.stop_loss_distance_pct,
            liquidation_distance_pct=pos.liquidation_distance_pct,
            opened_at_utc=_as_utc(pos.opened_at_utc),
            closed_at_utc=now_utc,
        )
        session.add(trade)
        self._log_event(
            session,
            exit_reason,
            f"Closed {pos.symbol} {pos.side} ({exit_reason}) @ {exit_price}, net ₹{net_inr}",
            symbol=pos.symbol,
            details={"trade_id": trade.trade_id, "position_id": pos.position_id, "net_pnl_inr": str(net_inr)},
        )
        return trade

    async def monitor_positions_and_orders(self, now_utc: datetime | None = None) -> dict[str, Any]:
        """Step 1: Monitor open positions against MARK price + settle 4h/8h funding + check pending limit orders."""
        now = now_utc or datetime.now(timezone.utc)
        snap = await self._live_monitor.get_snapshot()
        closed_ids: list[str] = []
        funding_events = 0

        with self._session_factory() as session:
            open_pos = session.scalars(
                select(PaperPositionRecord).where(
                    PaperPositionRecord.ledger == self.ledger,
                    PaperPositionRecord.status == PositionStatus.OPEN.value,
                )
            ).all()
            for p in open_pos:
                st = snap.instruments.get(p.symbol)
                if st is None or st.mark_price is None or st.status != LiveStatus.LIVE:
                    continue
                spec = self._risk_service.load_contract_spec(p.symbol)

                # Settle funding strictly on contract interval (8h BTCUSD, 4h XAUTUSD)
                fr = st.funding_rate_8h_fraction or Decimal("0.00005")
                f_delta, intervals = compute_funding_delta_inr(
                    spec=spec,
                    side=p.side,
                    quantity_asset=Decimal(p.quantity_asset),
                    mark_price=st.mark_price,
                    funding_rate_per_interval=fr,
                    last_funding_at_utc=_as_utc(p.last_funding_at_utc),
                    now_utc=now,
                    fx_usd_to_inr=self._risk_service.policy.usd_to_inr,
                )
                if intervals > 0:
                    p.funding_accrued_inr = str(q_dec(Decimal(p.funding_accrued_inr) + f_delta, "0.01"))
                    p.last_funding_at_utc = _as_utc(p.last_funding_at_utc) + timedelta(
                        hours=intervals * spec.funding_interval_hours
                    )
                    funding_events += 1
                    self._log_event(
                        session,
                        "FUNDING",
                        f"Settled {intervals} funding interval(s) on {p.symbol}: ₹{f_delta}",
                        symbol=p.symbol,
                    )

                chk = evaluate_open_position_on_mark(
                    spec=spec,
                    side=p.side,
                    quantity_asset=Decimal(p.quantity_asset),
                    entry_price=Decimal(p.entry_price),
                    stop_loss=Decimal(p.stop_loss),
                    take_profit=Decimal(p.take_profit),
                    liquidation_price=Decimal(p.liquidation_price),
                    mark_price=st.mark_price,
                    fx_usd_to_inr=self._risk_service.policy.usd_to_inr,
                    gst_rate=self._risk_service.policy.gst_rate,
                    fee_includes_gst=self._risk_service.policy.fee_includes_gst,
                )
                if chk.should_close and chk.exit_price is not None and chk.exit_reason is not None:
                    tr = self._close_position_record(
                        session=session,
                        pos=p,
                        exit_price=chk.exit_price,
                        exit_reason=chk.exit_reason,
                        exit_fee_gst_inr=chk.exit_fee_gst_inr,
                        liq_penalty_inr=chk.liquidation_penalty_inr,
                        now_utc=now,
                    )
                    closed_ids.append(tr.trade_id)

            # Record equity snapshot
            equity, avail_margin, margin_used, _open_risk, daily_pnl, loss_streak, _ = (
                self._compute_account_state(session, now)
            )
            session.add(
                PaperEquitySnapshotRecord(
                    ledger=self.ledger,
                    equity_inr=str(q_dec(equity, "0.01")),
                    available_margin_inr=str(q_dec(avail_margin, "0.01")),
                    margin_used_inr=str(q_dec(margin_used, "0.01")),
                    unrealized_pnl_inr="0.00",
                    daily_realized_pnl_inr=str(q_dec(daily_pnl, "0.01")),
                    consecutive_losses=loss_streak,
                    snapshot_at_utc=now,
                )
            )
            session.commit()

        return {"closed_trades": closed_ids, "funding_events": funding_events}

    async def step(self, symbols: list[str] | None = None, timeframes: list[str] | None = None) -> dict[str, Any]:
        """Execute one deterministic live-paper cycle: monitor -> scan -> risk gate -> simulate fill."""
        mon = await self.monitor_positions_and_orders()
        snap = await self._live_monitor.get_snapshot()

        if snap.status != LiveStatus.LIVE:
            return {
                "action": "HALT",
                "reason": f"Feed status is '{snap.status.value}'; refusing new paper entries.",
                "monitor": mon,
                "orders_created": [],
            }

        scan = self._strategy_service.scan(
            symbols=symbols or self._settings.tracked_symbol_list,
            timeframes=timeframes or ["15m", "1h"],
        )
        orders_created: list[str] = []
        rejections: list[dict[str, Any]] = []
        now = datetime.now(timezone.utc)

        for sig in scan["signals"]:
            if sig["action"] not in ("LONG", "SHORT") or not sig["entry_price"] or not sig["stop_loss"]:
                continue
            sym = sig["symbol"]
            st = snap.instruments.get(sym)
            if st is None or st.status != LiveStatus.LIVE or st.best_bid is None or st.best_ask is None:
                rejections.append({"symbol": sym, "reasons": ["STALE_FEED"]})
                continue

            spec = self._risk_service.load_contract_spec(sym)
            with self._session_factory() as session:
                equity, avail_margin, _mu, open_risk, daily_pnl, loss_streak, pos_by_sym = (
                    self._compute_account_state(session, now)
                )
                state = PortfolioState(
                    equity_inr=equity,
                    available_margin_inr=avail_margin,
                    daily_realized_pnl_inr=daily_pnl,
                    open_risk_inr=open_risk,
                    open_positions_by_symbol=pos_by_sym,
                    consecutive_losses=loss_streak,
                )
                entry_px = Decimal(sig["entry_price"])
                stop_px = Decimal(sig["stop_loss"])
                target_px = Decimal(sig["targets"][0]) if sig["targets"] else None

                decision = self._risk_service.risk_gate.evaluate(
                    spec=spec,
                    state=state,
                    side=sig["action"],
                    entry_price=entry_px,
                    stop_loss=stop_px,
                    target_price=target_px,
                    leverage=self.active_leverage,
                    sizing_mode="risk_sized",
                    feed_stale=False,
                )
                if not decision.approved:
                    rejections.append({"symbol": sym, "reasons": decision.rejection_reasons})
                    self._log_event(
                        session,
                        "RISK_REJECT",
                        f"Rejected {sym} {sig['action']}: {decision.rejection_reasons[0] if decision.rejection_reasons else 'unknown'}",
                        symbol=sym,
                        details=decision.to_dict(),
                    )
                    session.commit()
                    continue

                fill = simulate_fill(
                    spec=spec,
                    order_type=OrderType.MARKET,
                    side=sig["action"],
                    lots_remaining=decision.lots,
                    limit_price=None,
                    best_bid=st.best_bid,
                    best_ask=st.best_ask,
                    fx_usd_to_inr=self._risk_service.policy.usd_to_inr,
                    gst_rate=self._risk_service.policy.gst_rate,
                    fee_includes_gst=self._risk_service.policy.fee_includes_gst,
                    slippage_bps=self._risk_service.policy.slippage_bps,
                    now_utc=now,
                )
                order_id = f"PO-{uuid.uuid4().hex[:10].upper()}"
                order = PaperOrderRecord(
                    order_id=order_id,
                    ledger=self.ledger,
                    symbol=sym,
                    side=sig["action"],
                    order_type=OrderType.MARKET.value,
                    status=fill.status.value,
                    leverage=self.active_leverage,
                    sizing_mode="risk_sized",
                    lots_requested=decision.lots,
                    lots_filled=fill.lots_filled,
                    avg_fill_price=str(fill.fill_price) if fill.fill_price else None,
                    stop_loss=str(stop_px),
                    take_profit=str(target_px) if target_px else None,
                    notional_usd=str(decision.notional_usd),
                    notional_inr=str(decision.notional_inr),
                    margin_used_inr=str(decision.margin_used_inr),
                    fees_gst_inr=str(fill.fee_gst_inr),
                    slippage_inr=str(fill.slippage_inr),
                    strategy_id=sig["strategy_id"],
                )
                session.add(order)
                if fill.lots_filled > 0 and fill.fill_price is not None:
                    bd = compute_margin_and_costs(
                        spec=spec,
                        side=sig["action"],
                        entry_price=fill.fill_price,
                        lots=fill.lots_filled,
                        leverage=self.active_leverage,
                        fx_usd_to_inr=self._risk_service.policy.usd_to_inr,
                        gst_rate=self._risk_service.policy.gst_rate,
                        fee_includes_gst=self._risk_service.policy.fee_includes_gst,
                        slippage_bps=self._risk_service.policy.slippage_bps,
                    )
                    pos = PaperPositionRecord(
                        position_id=f"PP-{uuid.uuid4().hex[:10].upper()}",
                        ledger=self.ledger,
                        symbol=sym,
                        side=sig["action"],
                        status=PositionStatus.OPEN.value,
                        leverage=self.active_leverage,
                        sizing_mode="risk_sized",
                        lots=fill.lots_filled,
                        quantity_asset=str(bd.quantity_asset),
                        entry_price=str(fill.fill_price),
                        stop_loss=str(stop_px),
                        take_profit=str(target_px or (fill.fill_price + abs(fill.fill_price - stop_px) * Decimal("2"))),
                        liquidation_price=str(bd.liquidation_price),
                        notional_usd=str(bd.notional_usd),
                        notional_inr=str(bd.notional_inr),
                        margin_used_inr=str(bd.initial_margin_inr),
                        available_margin_after_inr=str(decision.available_margin_after_inr),
                        stop_loss_distance_pct=str(decision.stop_loss_distance_pct),
                        liquidation_distance_pct=str(bd.liquidation_distance_pct),
                        entry_fees_gst_inr=str(fill.fee_gst_inr),
                        entry_slippage_inr=str(fill.slippage_inr),
                        est_risk_loss_inr=str(decision.est_risk_loss_inr),
                        last_funding_at_utc=now,
                        opened_at_utc=now,
                    )
                    session.add(pos)
                    self._log_event(
                        session,
                        "OPEN_POSITION",
                        f"Opened {sym} {sig['action']} {fill.lots_filled} lots @ {fill.fill_price} ({self.active_leverage}x)",
                        symbol=sym,
                        details={"order_id": order_id, "position_id": pos.position_id},
                    )
                orders_created.append(order_id)
                session.commit()

        return {
            "action": "STEP_COMPLETED",
            "ledger": self.ledger,
            "active_leverage": self.active_leverage,
            "monitor": mon,
            "signals_evaluated": scan["count"],
            "orders_created": orders_created,
            "rejections": rejections,
        }

    async def close_position(self, position_id: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        snap = await self._live_monitor.get_snapshot()
        with self._session_factory() as session:
            pos = session.scalar(
                select(PaperPositionRecord).where(
                    PaperPositionRecord.position_id == position_id,
                    PaperPositionRecord.ledger == self.ledger,
                    PaperPositionRecord.status == PositionStatus.OPEN.value,
                )
            )
            if pos is None:
                raise ValueError(f"Open paper position '{position_id}' not found.")
            st = snap.instruments.get(pos.symbol)
            exit_px = st.mark_price if (st and st.mark_price is not None) else Decimal(pos.entry_price)
            spec = self._risk_service.load_contract_spec(pos.symbol)
            chk = evaluate_open_position_on_mark(
                spec=spec,
                side=pos.side,
                quantity_asset=Decimal(pos.quantity_asset),
                entry_price=Decimal(pos.entry_price),
                stop_loss=Decimal(pos.stop_loss),
                take_profit=Decimal(pos.take_profit),
                liquidation_price=Decimal(pos.liquidation_price),
                mark_price=exit_px,
                fx_usd_to_inr=self._risk_service.policy.usd_to_inr,
                gst_rate=self._risk_service.policy.gst_rate,
                fee_includes_gst=self._risk_service.policy.fee_includes_gst,
            )
            tr = self._close_position_record(
                session=session,
                pos=pos,
                exit_price=exit_px,
                exit_reason="MANUAL_CLOSE",
                exit_fee_gst_inr=chk.exit_fee_gst_inr,
                liq_penalty_inr=ZERO,
                now_utc=now,
            )
            session.commit()
            return {"closed": True, "trade_id": tr.trade_id, "net_pnl_inr": tr.net_pnl_inr}
