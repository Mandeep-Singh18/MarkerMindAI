from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.storage.models import Base

logger = logging.getLogger(__name__)


def create_db_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite:///"):
        raw_path = database_url.replace("sqlite:///", "", 1)
        if raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(
            database_url,
            connect_args={"check_same_thread": False},
            future=True,
        )
    return create_engine(database_url, pool_pre_ping=True, future=True)


def init_db(engine: Engine) -> None:
    """Create tables and enable TimescaleDB hypertables when running on PostgreSQL."""
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            try:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS timescaledb;"))
                conn.execute(
                    text(
                        "SELECT create_hypertable('ohlcv_candles', 'timestamp_utc', "
                        "if_not_exists => TRUE, migrate_data => TRUE);"
                    )
                )
                conn.execute(
                    text(
                        "SELECT create_hypertable('ticker_snapshots', 'exchange_timestamp_utc', "
                        "if_not_exists => TRUE, migrate_data => TRUE);"
                    )
                )
                logger.info("TimescaleDB hypertables verified.")
            except Exception as exc:  # pragma: no cover - depends on PG extension
                logger.warning("TimescaleDB extension setup skipped: %s", exc)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
