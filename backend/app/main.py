from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.adapters.binance import BinanceAdapter
from app.adapters.delta import DeltaAdapter
from app.api.routes.analysis import router as analysis_router
from app.api.routes.benchmark import router as benchmark_router
from app.api.routes.data_quality import router as data_quality_router
from app.api.routes.health import router as health_router
from app.api.routes.live import router as live_router
from app.api.routes.market import router as market_router
from app.api.routes.ml import router as ml_router
from app.api.routes.mentor import router as mentor_router
from app.api.routes.paper import router as paper_router
from app.api.routes.research import router as research_router
from app.api.routes.risk_backtest import router as risk_backtest_router
from app.api.routes.scalping import router as scalping_router
from app.api.routes.strategies import router as strategies_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.mentor.mentor_service import MentorService
from app.ml.service import MLResearchService
from app.paper.paper_engine import PaperTradingEngine
from app.services.analysis_service import AnalysisService
from app.services.benchmark_service import FeedBenchmarkService
from app.services.collector import HistoricalCollector
from app.services.data_quality_service import DataQualityService
from app.services.live_monitor import DeltaLiveMonitor
from app.services.market_service import MarketService
from app.services.research_service import ResearchReportService
from app.services.risk_backtest_service import RiskBacktestService
from app.services.strategy_service import StrategyService
from app.scalping.service import ScalpingService
from app.storage.database import create_db_engine, create_session_factory, init_db
from app.storage.parquet_store import ParquetStore


def create_app(
    settings: Settings | None = None,
    adapter: DeltaAdapter | None = None,
    binance_adapter: BinanceAdapter | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    engine = create_db_engine(cfg.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)
    parquet_store = ParquetStore(cfg.parquet_root)
    delta_adapter = adapter or DeltaAdapter(cfg)
    bin_adapter = binance_adapter or BinanceAdapter(cfg)
    collector = HistoricalCollector(cfg, delta_adapter, session_factory, parquet_store)
    market_service = MarketService(cfg, delta_adapter, session_factory)
    benchmark_service = FeedBenchmarkService(cfg, delta_adapter, bin_adapter, session_factory)
    data_quality_service = DataQualityService(cfg)
    live_monitor = DeltaLiveMonitor(cfg, delta_adapter)
    analysis_service = AnalysisService(cfg, live_monitor=live_monitor)
    ml_service = MLResearchService(cfg, session_factory, cfg.parquet_root)
    scalping_service = ScalpingService(cfg, session_factory, cfg.parquet_root)
    research_report_service = ResearchReportService(cfg.parquet_root / "reports")
    strategy_service = StrategyService(cfg, session_factory, ml_advisor=ml_service)
    risk_backtest_service = RiskBacktestService(cfg, session_factory)
    paper_engine = PaperTradingEngine(
        cfg, session_factory, live_monitor, strategy_service, risk_backtest_service
    )
    mentor_service = MentorService(
        cfg,
        session_factory,
        analysis_service,
        strategy_service,
        risk_backtest_service,
        live_monitor,
        paper_engine,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if cfg.app_env != "test":
            await live_monitor.start()
        yield
        await live_monitor.stop()
        await delta_adapter.aclose()
        await bin_adapter.aclose()
        engine.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "MarketMind AI — Algorithmic market-analysis and paper-trading platform "
            "for Delta Exchange India (BTCUSD & XAUTUSD perpetual futures). "
            "Binance USD-M is public benchmarking ONLY. PAPER TRADING ONLY."
        ),
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.parquet_store = parquet_store
    app.state.delta_adapter = delta_adapter
    app.state.binance_adapter = bin_adapter
    app.state.collector = collector
    app.state.market_service = market_service
    app.state.benchmark_service = benchmark_service
    app.state.data_quality_service = data_quality_service
    app.state.live_monitor = live_monitor
    app.state.analysis_service = analysis_service
    app.state.strategy_service = strategy_service
    app.state.ml_service = ml_service
    app.state.scalping_service = scalping_service
    app.state.research_report_service = research_report_service
    app.state.risk_backtest_service = risk_backtest_service
    app.state.paper_engine = paper_engine
    app.state.mentor_service = mentor_service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(market_router)
    app.include_router(benchmark_router)
    app.include_router(data_quality_router)
    app.include_router(live_router)
    app.include_router(analysis_router)
    app.include_router(strategies_router)
    app.include_router(risk_backtest_router)
    app.include_router(paper_router)
    app.include_router(mentor_router)
    app.include_router(ml_router)
    app.include_router(scalping_router)
    app.include_router(research_router)

    @app.get("/")
    async def root() -> dict:
        return {
            "name": cfg.app_name,
            "version": cfg.app_version,
            "phase": "Phase 8 — Internal Paper Trading Engine (live_paper)",
            "paper_trading_only": cfg.paper_trading_only,
            "real_order_placement_enabled": cfg.real_order_placement_enabled,
            "docs": "/docs",
        }

    return app


app = create_app()
