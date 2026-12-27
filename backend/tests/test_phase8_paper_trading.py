from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from sqlalchemy import func, select

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.main import create_app
from app.paper.execution_sim import simulate_fill
from app.paper.order_models import OrderStatus, OrderType, PositionStatus
from app.paper.position_monitor import compute_funding_delta_inr, evaluate_open_position_on_mark
from app.services.risk_backtest_service import default_fallback_spec
from app.storage.models import BacktestRunRecord, PaperPositionRecord, PaperTradeRecord


def test_limit_order_no_mere_touch_fill_and_partial_fill() -> None:
    btc = default_fallback_spec("BTCUSD")
    # Limit BUY at 50000; ask touches 50000 exactly -> must stay PENDING
    r_touch = simulate_fill(
        spec=btc,
        order_type=OrderType.LIMIT,
        side="LONG",
        lots_remaining=5,
        limit_price=Decimal("50000"),
        best_bid=Decimal("49999.5"),
        best_ask=Decimal("50000"),
        crossing_buffer_bps=Decimal("1"),
    )
    assert r_touch.status == OrderStatus.PENDING
    assert r_touch.lots_filled == 0

    # Ask crosses well below limit with depth cap -> PARTIALLY_FILLED at maker fee + GST
    r_partial = simulate_fill(
        spec=btc,
        order_type=OrderType.LIMIT,
        side="LONG",
        lots_remaining=5,
        limit_price=Decimal("50000"),
        best_bid=Decimal("49990"),
        best_ask=Decimal("49991"),
        crossing_buffer_bps=Decimal("1"),
        available_depth_lots=2,
    )
    assert r_partial.status == OrderStatus.PARTIALLY_FILLED
    assert r_partial.lots_filled == 2
    assert r_partial.is_maker is True
    assert r_partial.fee_gst_inr > Decimal("0")


def test_market_order_spread_slippage_fee_gst() -> None:
    btc = default_fallback_spec("BTCUSD")
    res = simulate_fill(
        spec=btc,
        order_type=OrderType.MARKET,
        side="LONG",
        lots_remaining=2,
        limit_price=None,
        best_bid=Decimal("49999"),
        best_ask=Decimal("50000"),
        slippage_bps=Decimal("2"),
    )
    assert res.status == OrderStatus.FILLED
    assert res.lots_filled == 2
    assert res.fill_price > Decimal("50000")  # worse than best_ask due to slippage
    assert res.slippage_inr > Decimal("0")
    assert res.fee_gst_inr > Decimal("0")
    assert res.is_maker is False


def test_mark_price_liquidation_and_sl_tp() -> None:
    xaut = default_fallback_spec("XAUTUSD")
    # Forced liquidation on MARK price drop
    liq_chk = evaluate_open_position_on_mark(
        spec=xaut,
        side="LONG",
        quantity_asset=Decimal("0.01"),
        entry_price=Decimal("3600"),
        stop_loss=Decimal("3580"),
        take_profit=Decimal("3660"),
        liquidation_price=Decimal("3565"),
        mark_price=Decimal("3560"),
    )
    assert liq_chk.should_close is True
    assert liq_chk.exit_reason == "LIQUIDATION"
    assert liq_chk.liquidation_penalty_inr > Decimal("0")
    assert liq_chk.exit_fee_gst_inr > Decimal("0")

    # Take-profit hit
    tp_chk = evaluate_open_position_on_mark(
        spec=xaut,
        side="LONG",
        quantity_asset=Decimal("0.01"),
        entry_price=Decimal("3600"),
        stop_loss=Decimal("3580"),
        take_profit=Decimal("3660"),
        liquidation_price=Decimal("3565"),
        mark_price=Decimal("3665"),
    )
    assert tp_chk.should_close is True
    assert tp_chk.exit_reason == "TAKE_PROFIT"
    assert tp_chk.liquidation_penalty_inr == Decimal("0")


def test_funding_accrual_4h_vs_8h_schedules() -> None:
    btc = default_fallback_spec("BTCUSD")  # 8h
    xaut = default_fallback_spec("XAUTUSD")  # 4h
    t0 = datetime(2026, 12, 27, 0, 0, tzinfo=timezone.utc)
    t8 = t0 + timedelta(hours=8)

    f_btc, i_btc = compute_funding_delta_inr(
        btc, "LONG", Decimal("0.1"), Decimal("50000"), Decimal("0.0001"), t0, t8
    )
    f_xaut, i_xaut = compute_funding_delta_inr(
        xaut, "LONG", Decimal("0.1"), Decimal("50000"), Decimal("0.0001"), t0, t8
    )
    assert i_btc == 1
    assert i_xaut == 2
    assert f_xaut == f_btc * Decimal("2")


async def test_paper_engine_ledger_isolation_stale_halt_and_api(
    test_settings: Settings, mock_adapter: DeltaAdapter
) -> None:
    app = create_app(settings=test_settings, adapter=mock_adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Verify status defaults: 25x baseline, isolated live_paper ledger, zero fake trades
        r_st = await client.get("/api/v1/paper/status")
        assert r_st.status_code == 200
        st = r_st.json()
        assert st["paper_trading_only"] is True
        assert st["real_order_placement_enabled"] is False
        assert st["ledger"] == "live_paper"
        assert st["active_leverage"] == 25
        assert st["closed_trades_count"] == 0

        # 2. Stale/disconnected feed halts step cleanly (no orders placed)
        r_step = await client.post("/api/v1/paper/control", json={"action": "step"})
        assert r_step.status_code == 200
        assert r_step.json()["action"] == "HALT"

        # 3. Verify historical_backtest table is completely untouched
        with app.state.session_factory() as session:
            bt_count = session.scalar(select(func.count(BacktestRunRecord.id)))
            assert bt_count == 0

            # Seed 3 losing closed live_paper trades -> verify loss-streak pause activates
            now = datetime.now(timezone.utc)
            for idx in range(3):
                session.add(
                    PaperTradeRecord(
                        trade_id=f"TEST-LOSS-{idx}",
                        position_id=f"POS-{idx}",
                        ledger="live_paper",
                        symbol="BTCUSD",
                        side="LONG",
                        leverage=25,
                        sizing_mode="risk_sized",
                        lots=1,
                        entry_price="50000",
                        exit_price="49800",
                        exit_reason="STOP_LOSS",
                        gross_pnl_inr="-17.00",
                        fees_gst_inr="2.00",
                        funding_inr="0.00",
                        slippage_inr="1.00",
                        liquidation_penalty_inr="0.00",
                        net_pnl_inr="-20.00",
                        r_multiple="-1.00",
                        stop_loss_distance_pct="0.40",
                        liquidation_distance_pct="3.60",
                        opened_at_utc=now - timedelta(hours=2),
                        closed_at_utc=now - timedelta(minutes=10 - idx),
                    )
                )
            # Also seed an open position and verify manual close works
            session.add(
                PaperPositionRecord(
                    position_id="POS-OPEN-1",
                    ledger="live_paper",
                    symbol="XAUTUSD",
                    side="LONG",
                    status=PositionStatus.OPEN.value,
                    leverage=25,
                    sizing_mode="risk_sized",
                    lots=1,
                    quantity_asset="0.001",
                    entry_price="3620",
                    stop_loss="3600",
                    take_profit="3670",
                    liquidation_price="3500",
                    notional_usd="3.62",
                    notional_inr="307.70",
                    margin_used_inr="12.31",
                    available_margin_after_inr="8987.69",
                    stop_loss_distance_pct="0.55",
                    liquidation_distance_pct="3.31",
                    opened_at_utc=now,
                    last_funding_at_utc=now,
                )
            )
            session.commit()

        r_st2 = await client.get("/api/v1/paper/status")
        assert r_st2.json()["consecutive_losses"] == 3
        assert r_st2.json()["paused_by_loss_streak"] is True

        r_pos = await client.get("/api/v1/paper/positions")
        assert r_pos.status_code == 200
        assert r_pos.json()["count"] == 1

        r_close = await client.post(
            "/api/v1/paper/control", json={"action": "close_position", "position_id": "POS-OPEN-1"}
        )
        assert r_close.status_code == 200
        assert r_close.json()["closed"] is True

        r_tr = await client.get("/api/v1/paper/trades")
        assert r_tr.status_code == 200
        assert r_tr.json()["count"] == 4

        r_ord = await client.get("/api/v1/paper/orders")
        assert r_ord.status_code == 200
