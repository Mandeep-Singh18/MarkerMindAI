from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_default_safety_settings() -> None:
    cfg = Settings()
    assert cfg.paper_trading_only is True
    assert cfg.real_order_placement_enabled is False
    assert cfg.default_paper_leverage == 25
    assert cfg.leverage_scenario_list == [25, 50, 75, 100, 125, 150, 175, 200]
    assert cfg.tracked_symbol_list == ["BTCUSD", "XAUTUSD"]


def test_real_order_placement_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(real_order_placement_enabled=True)


def test_paper_only_cannot_be_disabled() -> None:
    with pytest.raises(ValidationError):
        Settings(paper_trading_only=False)


def test_demo_url_selection() -> None:
    cfg = Settings(delta_environment="demo")
    assert "testnet.deltaex.org" in cfg.delta_rest_url
    assert "testnet.deltaex.org" in cfg.delta_ws_url
