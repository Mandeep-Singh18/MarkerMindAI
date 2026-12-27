from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven configuration for MarketMind AI.

    Safety invariants:
    - paper_trading_only defaults to True.
    - real_order_placement_enabled defaults to False and is enforced at runtime.
    - No production trading credentials are accepted.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "MarketMind AI"
    app_version: str = "0.1.0"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    log_level: str = "INFO"

    # Safety guards
    paper_trading_only: bool = True
    real_order_placement_enabled: bool = False

    # Server
    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Storage
    database_url: str = "sqlite:///./data/marketmind.db"
    parquet_data_dir: str = "./data"

    # Delta Exchange India configuration
    delta_environment: Literal["live_public", "demo"] = "live_public"
    delta_live_rest_url: str = "https://api.india.delta.exchange"
    delta_live_ws_url: str = "wss://public-socket.india.delta.exchange"
    delta_demo_rest_url: str = "https://cdn-ind.testnet.deltaex.org"
    delta_demo_ws_url: str = "wss://socket-ind-pub.testnet.deltaex.org"
    delta_http_timeout_seconds: float = 15.0
    delta_rate_limit_rps: float = 5.0
    delta_stale_feed_seconds: int = 120
    delta_max_candles_per_request: int = 2000

    # Demo API credentials only (never production trading credentials)
    delta_demo_api_key: str = ""
    delta_demo_api_secret: str = ""

    # Binance USD-M secondary data provider (PUBLIC READ-ONLY, no API keys)
    binance_usdm_rest_url: str = "https://fapi.binance.com"
    binance_http_timeout_seconds: float = 15.0
    binance_rate_limit_rps: float = 5.0
    binance_tracked_symbols: str = "BTCUSDT,XAUTUSDT,PAXGUSDT"
    binance_max_klines_per_request: int = 1000
    benchmark_max_skew_seconds: float = 5.0
    benchmark_stale_seconds: float = 120.0

    # Instruments & Timeframes
    tracked_symbols: str = "BTCUSD,XAUTUSD"
    supported_timeframes: str = "1m,15m,1h,4h,1d"
    active_timeframes: str = "15m,1h,4h,1d"

    # Virtual account & risk defaults (enforced in Phase 7+)
    virtual_account_balance_inr: float = Field(default=9000.0, gt=0)
    risk_per_trade_pct: float = Field(default=0.25, gt=0, le=5.0)
    max_daily_loss_pct: float = Field(default=1.0, gt=0, le=10.0)
    max_combined_open_risk_pct: float = Field(default=0.50, gt=0, le=10.0)
    max_concurrent_positions: int = Field(default=2, ge=1)
    max_positions_per_instrument: int = Field(default=1, ge=1)
    max_effective_gross_exposure_multiple: float = Field(default=1.0, gt=0)
    consecutive_loss_pause_count: int = Field(default=3, ge=1)

    # Leverage research configuration (paper trading starts at 25x)
    default_paper_leverage: int = Field(default=25, ge=1, le=200)
    leverage_research_scenarios: str = "25,50,75,100,125,150,175,200"

    # Delta India settlement FX & India GST (conservative defaults)
    usd_to_inr_delta: float = Field(default=85.0, gt=0)
    gst_rate: float = Field(default=0.18, ge=0, le=0.50)
    fee_includes_gst: bool = False
    default_slippage_bps: float = Field(default=2.0, ge=0)
    liquidation_safety_buffer_pct: float = Field(default=0.10, ge=0)

    # Phase 10 research promotion criteria; promotion never enables real orders.
    ml_minimum_trades: int = Field(default=100, ge=1)
    ml_max_drawdown_pct: float = Field(default=20.0, gt=0, le=100)
    ml_drawdown_tolerance_pct: float = Field(default=1.0, ge=0, le=100)
    advanced_strategy_minimum_trades: int = Field(default=100, ge=1)

    @field_validator("paper_trading_only")
    @classmethod
    def require_paper_only(cls, value: bool) -> bool:
        if not value:
            raise ValueError("PAPER_TRADING_ONLY is a mandatory safety invariant.")
        return value

    @field_validator("real_order_placement_enabled")
    @classmethod
    def forbid_real_orders_in_phase_1(cls, v: bool) -> bool:
        if v:
            raise ValueError(
                "Real order placement is permanently disabled during development. "
                "Set REAL_ORDER_PLACEMENT_ENABLED=false."
            )
        return v

    @property
    def delta_rest_url(self) -> str:
        url = (
            self.delta_live_rest_url
            if self.delta_environment == "live_public"
            else self.delta_demo_rest_url
        )
        return url.rstrip("/")

    @property
    def delta_ws_url(self) -> str:
        return (
            self.delta_live_ws_url
            if self.delta_environment == "live_public"
            else self.delta_demo_ws_url
        )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def tracked_symbol_list(self) -> list[str]:
        return [s.strip().upper() for s in self.tracked_symbols.split(",") if s.strip()]

    @property
    def binance_tracked_symbol_list(self) -> list[str]:
        return [s.strip().upper() for s in self.binance_tracked_symbols.split(",") if s.strip()]

    @property
    def supported_timeframe_list(self) -> list[str]:
        return [t.strip() for t in self.supported_timeframes.split(",") if t.strip()]

    @property
    def active_timeframe_list(self) -> list[str]:
        return [t.strip() for t in self.active_timeframes.split(",") if t.strip()]

    @property
    def leverage_scenario_list(self) -> list[int]:
        return [
            int(x.strip())
            for x in self.leverage_research_scenarios.split(",")
            if x.strip()
        ]

    @property
    def parquet_root(self) -> Path:
        return Path(self.parquet_data_dir)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
