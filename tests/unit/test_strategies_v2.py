"""Strategy framework v2: factory, manual, price/volume/time conditions."""
from __future__ import annotations

import asyncio
import time

import pytest

from app.strategies import build_strategy
from app.strategies.manual import ManualStrategy
from app.strategies.price_condition import PriceConditionStrategy
from app.strategies.time_condition import TimeConditionStrategy
from app.strategies.volume_condition import VolumeConditionStrategy


def _stock(**overrides):
    base = {"symbol": "فولاد", "enabled": 1, "status": "idle",
            "execution_time": "08:45:00", "target_quantity": 10,
            "order_price": 13500.0, "allocated_amount": 1_000_000.0}
    base.update(overrides)
    return base


def test_build_strategy_factory_names():
    assert build_strategy("scheduled").name == "scheduled"
    assert build_strategy("manual").name == "manual"
    assert build_strategy("price_condition").name == "price_condition"
    assert build_strategy("volume_condition").name == "volume_condition"
    assert build_strategy("time_condition").name == "time_condition"
    with pytest.raises(ValueError):
        build_strategy("nonexistent")


def test_manual_strategy_never_fires():
    strategy = ManualStrategy()
    delay = asyncio.run(strategy.next_submission_delay(_stock(), time.time()))
    assert delay is None


def test_price_condition_blocked_above_max():
    async def provider(symbol):
        return 15000.0  # above max_price band

    strategy = PriceConditionStrategy(price_provider=provider)
    stock = _stock(min_price=12000.0, max_price=14000.0)
    delay = asyncio.run(strategy.next_submission_delay(stock, time.time()))
    assert delay is None  # fire is blocked, waiting for band


def test_price_condition_fires_inside_band():
    async def provider(symbol):
        return 13500.0

    strategy = PriceConditionStrategy(price_provider=provider)
    stock = _stock(min_price=12000.0, max_price=14000.0)
    delay = asyncio.run(strategy.next_submission_delay(stock, time.time()))
    assert delay == 0.0


def test_price_condition_falls_back_without_provider():
    strategy = PriceConditionStrategy(price_provider=None)
    delay = asyncio.run(strategy.next_submission_delay(_stock(), time.time()))
    assert delay == 0.0  # degrades to scheduled behavior


def test_price_condition_provider_error_does_not_crash():
    async def provider(symbol):
        raise RuntimeError("feed down")

    strategy = PriceConditionStrategy(price_provider=provider)
    delay = asyncio.run(strategy.next_submission_delay(_stock(), time.time()))
    assert delay == 0.0


def test_volume_condition_blocked_below_threshold():
    async def provider(symbol):
        return 100

    strategy = VolumeConditionStrategy(volume_provider=provider)
    stock = _stock(min_volume=500)
    assert asyncio.run(strategy.next_submission_delay(stock, time.time())) is None


def test_volume_condition_fires_above_threshold():
    async def provider(symbol):
        return 900

    strategy = VolumeConditionStrategy(volume_provider=provider)
    stock = _stock(min_volume=500)
    assert asyncio.run(strategy.next_submission_delay(stock, time.time())) == 0.0


def test_time_condition_inside_window():
    from datetime import datetime, timedelta
    now = datetime.now()
    start = (now - timedelta(minutes=5)).strftime("%H:%M:%S")
    end = (now + timedelta(minutes=5)).strftime("%H:%M:%S")
    strategy = TimeConditionStrategy()
    stock = _stock(execution_window=f"{start}-{end}")
    assert asyncio.run(strategy.next_submission_delay(stock, time.time())) == 0.0


def test_time_condition_before_window_returns_delay():
    from datetime import datetime, timedelta
    start = (datetime.now() + timedelta(hours=1)).strftime("%H:%M:%S")
    end = (datetime.now() + timedelta(hours=2)).strftime("%H:%M:%S")
    strategy = TimeConditionStrategy()
    stock = _stock(execution_window=f"{start}-{end}")
    delay = asyncio.run(strategy.next_submission_delay(stock, time.time()))
    assert delay and delay > 3500  # ~1h in seconds


def test_time_condition_after_window_closed():
    from datetime import datetime, timedelta
    start = (datetime.now() - timedelta(hours=2)).strftime("%H:%M:%S")
    end = (datetime.now() - timedelta(hours=1)).strftime("%H:%M:%S")
    strategy = TimeConditionStrategy()
    stock = _stock(execution_window=f"{start}-{end}")
    assert asyncio.run(strategy.next_submission_delay(stock, time.time())) is None
