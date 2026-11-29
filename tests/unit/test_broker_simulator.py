"""Unit tests: broker simulator (fills, failures, balance, portfolio)."""
from __future__ import annotations

import asyncio

import pytest

from app.broker.base import (BrokerAuthError, BrokerError, BrokerOrderRequest,
                         BrokerOrderState, OrderSide)
from app.broker.mofid import MofidAdapter
from app.broker.rate_limiter import AsyncRateLimiter
from app.broker.simulator import SimulatorBroker


def make_request(symbol="فولاد", price=13500, qty=100, side=OrderSide.BUY):
    return BrokerOrderRequest(symbol=symbol, side=side, price=price, quantity=qty)


@pytest.fixture()
async def sim():
    s = SimulatorBroker(initial_cash=100_000_000, latency_ms_range=(1, 3),
                        reject_probability=0, timeout_probability=0,
                        disconnect_probability=0, fill_probability=0.9)
    yield s
    # clean up background price-walk task if it was started
    if s._tick_task and not s._tick_task.done():
        s._tick_task.cancel()
        try:
            await s._tick_task
        except asyncio.CancelledError:
            pass


class TestSimulatorBasics:
    async def test_connect_disconnect(self, sim):
        health = await sim.connect()
        assert health.connected and health.authenticated
        await sim.disconnect()
        assert not sim.is_connected

    async def test_submit_returns_id(self, sim):
        await sim.connect()
        result = await sim.submit_order(make_request())
        assert result.ok
        assert result.broker_order_id.startswith("SIM-")
        assert result.api_response_ms >= 0

    async def test_invalid_request_rejected(self, sim):
        with pytest.raises(BrokerError):
            await sim.submit_order(make_request(qty=0))
        with pytest.raises(BrokerError):
            await sim.submit_order(make_request(price=-5))

    async def test_balance_after_buy(self, sim):
        await sim.connect()
        sim.set_price("فولاد", 1000)
        r = await sim.submit_order(make_request(price=1000, qty=10))
        sim.force_fill(r.broker_order_id, price=1000)
        balance = await sim.get_balance()
        # 10 * 1000 deducted from initial 100M
        assert balance.available == pytest.approx(100_000_000 - 10_000)

    async def test_portfolio_after_fill(self, sim):
        await sim.connect()
        sim.set_price("فملی", 8200)
        r = await sim.submit_order(make_request(symbol="فملی", price=8200, qty=5))
        sim.force_fill(r.broker_order_id, price=8200)
        positions = await sim.get_portfolio()
        assert any(p.symbol == "فملی" and p.quantity == 5 for p in positions)

    async def test_modify_then_cancel(self, sim):
        await sim.connect()
        sim.fill_probability = 0  # deterministic: keep order open
        r = await sim.submit_order(make_request(qty=50))
        m = await sim.modify_order(r.broker_order_id, price=13600, quantity=60)
        assert m.ok
        c = await sim.cancel_order(r.broker_order_id)
        assert c.ok
        status = await sim.get_order_status(r.broker_order_id)
        assert status.state == BrokerOrderState.CANCELLED

    async def test_cancel_unknown_id_fails_gracefully(self, sim):
        r = await sim.cancel_order("NOPE-123")
        assert not r.ok

    async def test_fill_on_sell_increases_cash(self, sim):
        await sim.connect()
        sim.set_price("شپنا", 9600)
        r = await sim.submit_order(make_request(symbol="شپنا", price=9600, qty=10,
                                                side=OrderSide.SELL))
        sim.force_fill(r.broker_order_id, price=9600)
        assert sim.cash == pytest.approx(100_000_000 + 96_000)


class TestSimulatorFaults:
    async def test_injected_disconnection_raises(self, sim):
        await sim.connect()
        loop = asyncio.get_running_loop()
        sim._disconnect_until = loop.time() + 1.0
        with pytest.raises(BrokerError, match="disconnection"):
            await sim.get_balance()

    async def test_timeout_fault(self, sim):
        await sim.connect()
        sim.timeout_probability = 1.0
        with pytest.raises(asyncio.TimeoutError):
            await sim.get_balance()


class TestRateLimiter:
    async def test_rate_limiter_spacing(self):
        limiter = AsyncRateLimiter(rate_per_sec=20, burst=1)
        import time
        await limiter.acquire()
        start = time.monotonic()
        await limiter.acquire()
        elapsed = time.monotonic() - start
        assert elapsed >= 0.04  # 1/20 sec minimum spacing

    def test_invalid_rate(self):
        with pytest.raises(ValueError):
            AsyncRateLimiter(0)


class TestMofidAdapterSafety:
    """The adapter is complete (EasyTrader MTS protocol) - safety = refuse without JWT."""

    def test_refuses_without_token(self):
        from app.broker.mofid import MofidAdapterConfig
        adapter = MofidAdapter(MofidAdapterConfig(jwt="", jwt_file=""))
        # connect must not crash and must report the missing token honestly
        result = asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
            _safe_connect(adapter))
        assert result.connected is False
        assert result.authenticated is False

    async def test_client_rejects_short_token(self):
        from app.broker.mofid import MofidMTSClient
        from app.broker.base import BrokerAuthError
        with pytest.raises(BrokerAuthError):
            MofidMTSClient(token="short")


async def _safe_connect(adapter):
    return await adapter.connect()
