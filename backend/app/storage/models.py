from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ProductRecord(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("exchange", "symbol", name="uq_products_exchange_symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    exchange_product_id: Mapped[int] = mapped_column(Integer, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    contract_type: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    underlying_asset: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quoting_asset: Mapped[str | None] = mapped_column(String(16), nullable=True)
    settling_asset: Mapped[str | None] = mapped_column(String(16), nullable=True)
    contract_value: Mapped[float] = mapped_column(Float, nullable=False)
    tick_size: Mapped[float] = mapped_column(Float, nullable=False)
    initial_margin_pct: Mapped[float] = mapped_column(Float, nullable=False)
    maintenance_margin_pct: Mapped[float] = mapped_column(Float, nullable=False)
    max_leverage: Mapped[float] = mapped_column(Float, nullable=False)
    max_leverage_notional: Mapped[float | None] = mapped_column(Float, nullable=True)
    taker_fee_rate: Mapped[float] = mapped_column(Float, nullable=False)
    maker_fee_rate: Mapped[float] = mapped_column(Float, nullable=False)
    funding_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    position_size_limit: Mapped[float | None] = mapped_column(Float, nullable=True)
    impact_size: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class CandleRecord(Base):
    __tablename__ = "ohlcv_candles"
    __table_args__ = (
        UniqueConstraint(
            "exchange",
            "symbol",
            "timeframe",
            "timestamp_utc",
            name="uq_candles_exchange_symbol_tf_ts",
        ),
        Index("ix_candles_lookup", "exchange", "symbol", "timeframe", "timestamp_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="delta_rest_history_candles")
    ingested_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TickerSnapshotRecord(Base):
    __tablename__ = "ticker_snapshots"
    __table_args__ = (
        Index("ix_ticker_lookup", "exchange", "symbol", "exchange_timestamp_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    last_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    mark_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    spot_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    best_bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    best_ask: Mapped[float | None] = mapped_column(Float, nullable=True)
    spread: Mapped[float | None] = mapped_column(Float, nullable=True)
    spread_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_24h: Mapped[float | None] = mapped_column(Float, nullable=True)
    turnover_usd_24h: Mapped[float | None] = mapped_column(Float, nullable=True)
    open_interest: Mapped[float | None] = mapped_column(Float, nullable=True)
    open_interest_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    funding_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    basis: Mapped[float | None] = mapped_column(Float, nullable=True)
    basis_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    exchange_timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ingested_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)


class DataQualityLogRecord(Base):
    __tablename__ = "data_quality_logs"
    __table_args__ = (
        Index("ix_dq_lookup", "exchange", "symbol", "timeframe", "checked_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    total_input: Mapped[int] = mapped_column(Integer, nullable=False)
    valid_count: Mapped[int] = mapped_column(Integer, nullable=False)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False)
    missing_candle_count: Mapped[int] = mapped_column(Integer, nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_stale: Mapped[bool] = mapped_column(Boolean, nullable=False)
    staleness_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    errors: Mapped[list | None] = mapped_column(JSON, nullable=True)
    first_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class SignalJournalRecord(Base):
    """Stores every generated strategy scan/signal BEFORE future outcomes are known."""

    __tablename__ = "signal_journal"
    __table_args__ = (
        Index("ix_signal_journal_lookup", "symbol", "timeframe", "generated_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    higher_timeframe: Mapped[str | None] = mapped_column(String(8), nullable=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(16), nullable=False)
    regime: Mapped[str] = mapped_column(String(32), nullable=False)
    entry_price: Mapped[str | None] = mapped_column(String(32), nullable=True)
    entry_zone: Mapped[list | None] = mapped_column(JSON, nullable=True)
    stop_loss: Mapped[str | None] = mapped_column(String(32), nullable=True)
    targets: Mapped[list | None] = mapped_column(JSON, nullable=True)
    reward_risk_ratio: Mapped[str | None] = mapped_column(String(16), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    opposing_evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    invalidation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejected_strategies: Mapped[list | None] = mapped_column(JSON, nullable=True)
    candle_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    generated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RiskRejectionJournalRecord(Base):
    """Records every RiskGate evaluation (approval and rejection) with full Decimal audit fields."""

    __tablename__ = "risk_rejection_journal"
    __table_args__ = (
        Index("ix_risk_journal_lookup", "symbol", "leverage", "decided_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    sizing_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    lots: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    entry_price: Mapped[str] = mapped_column(String(32), nullable=False)
    stop_loss: Mapped[str] = mapped_column(String(32), nullable=False)
    notional_usd: Mapped[str] = mapped_column(String(32), nullable=False)
    notional_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    margin_used_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    available_margin_after_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    stop_loss_distance_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    liquidation_price: Mapped[str | None] = mapped_column(String(32), nullable=True)
    liquidation_distance_pct: Mapped[str | None] = mapped_column(String(16), nullable=True)
    est_fees_gst_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    est_funding_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    est_slippage_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    est_risk_loss_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    rejection_reasons: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_context: Mapped[str] = mapped_column(String(32), nullable=False, default="dry_run")
    decided_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class BacktestRunRecord(Base):
    """Stores isolated `historical_backtest` runs (never mixed with `live_paper`)."""

    __tablename__ = "backtest_runs"
    __table_args__ = (
        Index("ix_backtest_runs_lookup", "symbol", "timeframe", "leverage", "created_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_type: Mapped[str] = mapped_column(String(32), nullable=False, default="historical_backtest")
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False, default="router")
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    sizing_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    supported_leverage: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    starting_equity_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    ending_equity_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    net_pnl_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    net_pnl_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    trades_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejections_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    liquidations_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_drawdown_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    win_rate_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    profit_factor: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sharpe_ratio: Mapped[str | None] = mapped_column(String(16), nullable=True)
    metrics_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ============================================================
# Phase 8: Isolated `live_paper` ledger tables
# NEVER mixed with `historical_backtest` or future `delta_demo`.
# ============================================================


class PaperOrderRecord(Base):
    __tablename__ = "paper_orders"
    __table_args__ = (
        Index("ix_paper_orders_lookup", "ledger", "symbol", "status", "created_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    ledger: Mapped[str] = mapped_column(String(32), nullable=False, default="live_paper")
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), nullable=False)  # MARKET or LIMIT
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    sizing_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="risk_sized")
    lots_requested: Mapped[int] = mapped_column(Integer, nullable=False)
    lots_filled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    limit_price: Mapped[str | None] = mapped_column(String(32), nullable=True)
    avg_fill_price: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stop_loss: Mapped[str] = mapped_column(String(32), nullable=False)
    take_profit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    notional_usd: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    notional_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    margin_used_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    fees_gst_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    slippage_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False, default="router")
    expires_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class PaperPositionRecord(Base):
    __tablename__ = "paper_positions"
    __table_args__ = (
        Index("ix_paper_positions_lookup", "ledger", "symbol", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    position_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    ledger: Mapped[str] = mapped_column(String(32), nullable=False, default="live_paper")
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    sizing_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="risk_sized")
    lots: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_asset: Mapped[str] = mapped_column(String(32), nullable=False)
    entry_price: Mapped[str] = mapped_column(String(32), nullable=False)
    stop_loss: Mapped[str] = mapped_column(String(32), nullable=False)
    take_profit: Mapped[str] = mapped_column(String(32), nullable=False)
    liquidation_price: Mapped[str] = mapped_column(String(32), nullable=False)
    notional_usd: Mapped[str] = mapped_column(String(32), nullable=False)
    notional_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    margin_used_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    available_margin_after_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    stop_loss_distance_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    liquidation_distance_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    entry_fees_gst_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    entry_slippage_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    funding_accrued_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    est_risk_loss_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    last_funding_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    opened_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    closed_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaperTradeRecord(Base):
    __tablename__ = "paper_trades"
    __table_args__ = (
        Index("ix_paper_trades_lookup", "ledger", "symbol", "closed_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    position_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ledger: Mapped[str] = mapped_column(String(32), nullable=False, default="live_paper")
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    sizing_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="risk_sized")
    lots: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_price: Mapped[str] = mapped_column(String(32), nullable=False)
    exit_price: Mapped[str] = mapped_column(String(32), nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(32), nullable=False)
    gross_pnl_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    fees_gst_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    funding_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    slippage_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    liquidation_penalty_inr: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    net_pnl_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    r_multiple: Mapped[str] = mapped_column(String(16), nullable=False, default="0")
    stop_loss_distance_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    liquidation_distance_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    opened_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PaperEquitySnapshotRecord(Base):
    __tablename__ = "paper_equity_snapshots"
    __table_args__ = (
        Index("ix_paper_equity_lookup", "ledger", "snapshot_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ledger: Mapped[str] = mapped_column(String(32), nullable=False, default="live_paper")
    equity_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    available_margin_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    margin_used_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    unrealized_pnl_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    daily_realized_pnl_inr: Mapped[str] = mapped_column(String(32), nullable=False)
    consecutive_losses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    snapshot_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ExecutionJournalRecord(Base):
    __tablename__ = "execution_journal"
    __table_args__ = (
        Index("ix_execution_journal_lookup", "ledger", "event_type", "created_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ledger: Mapped[str] = mapped_column(String(32), nullable=False, default="live_paper")
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str | None] = mapped_column(String(32), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ============================================================
# Phase 9: Trading Mentor Mode & Explainable Decision Reports
# Strictly isolated from `live_paper` and `historical_backtest` P&L.
# ============================================================


class MentorSessionRecord(Base):
    __tablename__ = "mentor_sessions"
    __table_args__ = (
        Index("ix_mentor_sessions_lookup", "mode", "symbol", "created_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)  # learn_mode | think_first | independent_trader
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    system_action: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    explanation_points: Mapped[list] = mapped_column(JSON, nullable=False)
    revealed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MentorPredictionRecord(Base):
    __tablename__ = "mentor_predictions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    user_guess: Mapped[str] = mapped_column(String(16), nullable=False)  # LONG | SHORT | NO_TRADE
    user_reasoning: Mapped[str] = mapped_column(Text, nullable=False, default="")
    system_action: Mapped[str] = mapped_column(String(16), nullable=False)
    aligned: Mapped[bool] = mapped_column(Boolean, nullable=False)
    feedback: Mapped[str] = mapped_column(Text, nullable=False)
    submitted_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class UserTradeIdeaRecord(Base):
    __tablename__ = "user_trade_ideas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idea_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    entry_price: Mapped[str] = mapped_column(String(32), nullable=False)
    stop_loss: Mapped[str] = mapped_column(String(32), nullable=False)
    target_price: Mapped[str | None] = mapped_column(String(32), nullable=True)
    leverage: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    reasoning: Mapped[str] = mapped_column(Text, nullable=False, default="")
    risk_approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    risk_decision_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    mistake_tags: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MentorMistakeRecord(Base):
    __tablename__ = "mentor_mistakes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    tag: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ModelRegistryRecord(Base):
    __tablename__ = "model_registry"
    __table_args__ = (
        Index("ix_model_registry_lookup", "symbol", "timeframe", "is_champion", "created_at_utc"),
    )

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(48), nullable=False)
    version: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    artifact_path: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    is_champion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ModelEvaluationRecord(Base):
    __tablename__ = "model_evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    evaluation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    evaluated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PredictionJournalRecord(Base):
    __tablename__ = "prediction_journal"
    __table_args__ = (
        UniqueConstraint("model_id", "symbol", "timeframe", "timestamp_utc", name="uq_prediction_event"),
        Index("ix_prediction_journal_lookup", "symbol", "timeframe", "timestamp_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(String(96), nullable=False)
    model_version: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    probabilities_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    predicted_label: Mapped[int] = mapped_column(Integer, nullable=False)
    feature_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome_label: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome_resolved_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class DriftAlertRecord(Base):
    __tablename__ = "drift_alerts"
    __table_args__ = (Index("ix_drift_alerts_lookup", "model_id", "created_at_utc"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(String(96), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(24), nullable=False)
    details_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ============================================================
# Phase 11: isolated 1m scalping research sandbox.
# These records never enter paper, backtest, or ML registries.
# ============================================================


class ScalpRunRecord(Base):
    __tablename__ = "scalp_runs"
    __table_args__ = (Index("ix_scalp_runs_lookup", "symbol", "started_at_utc"),)

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False, default="1m")
    fidelity: Mapped[str] = mapped_column(String(40), nullable=False)
    small_sample_warning: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    configuration_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    evaluation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    completed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ScalpOrderRecord(Base):
    __tablename__ = "scalp_orders"
    __table_args__ = (Index("ix_scalp_orders_run", "run_id", "scenario_key", "created_at_utc"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("scalp_runs.run_id"), nullable=False)
    scenario_key: Mapped[str] = mapped_column(String(160), nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_lots: Mapped[int] = mapped_column(Integer, nullable=False)
    filled_lots: Mapped[int] = mapped_column(Integer, nullable=False)
    fill_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    maker_lots: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    taker_lots: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    limit_price: Mapped[str | None] = mapped_column(String(48), nullable=True)
    average_fill_price: Mapped[str | None] = mapped_column(String(48), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    fidelity: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ScalpTradeRecord(Base):
    __tablename__ = "scalp_trades"
    __table_args__ = (Index("ix_scalp_trades_run", "run_id", "scenario_key", "exit_time_utc"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("scalp_runs.run_id"), nullable=False)
    scenario_key: Mapped[str] = mapped_column(String(160), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(24), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    sizing_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    fill_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    lots: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_price: Mapped[str] = mapped_column(String(48), nullable=False)
    exit_price: Mapped[str] = mapped_column(String(48), nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(32), nullable=False)
    gross_pnl_inr: Mapped[str] = mapped_column(String(48), nullable=False)
    net_pnl_inr: Mapped[str] = mapped_column(String(48), nullable=False)
    fees_gst_inr: Mapped[str] = mapped_column(String(48), nullable=False)
    maker_fee_gst_inr: Mapped[str] = mapped_column(String(48), nullable=False)
    taker_fee_gst_inr: Mapped[str] = mapped_column(String(48), nullable=False)
    funding_inr: Mapped[str] = mapped_column(String(48), nullable=False)
    slippage_inr: Mapped[str] = mapped_column(String(48), nullable=False)
    hold_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    hold_bars: Mapped[int] = mapped_column(Integer, nullable=False)
    fidelity: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    exit_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScalpEvaluationRecord(Base):
    __tablename__ = "scalp_evaluations"
    __table_args__ = (
        Index("ix_scalp_evaluations_symbol", "symbol", "leverage", "created_at_utc"),
        Index("ix_scalp_evaluations_run", "run_id", "strategy_id", "sizing_mode", "fill_mode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("scalp_runs.run_id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(24), nullable=False)
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    sizing_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    fill_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    supported_leverage: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    fidelity: Mapped[str] = mapped_column(String(40), nullable=False)
    verdict: Mapped[str] = mapped_column(String(40), nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
