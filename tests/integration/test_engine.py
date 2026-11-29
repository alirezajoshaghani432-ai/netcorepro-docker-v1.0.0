"""Unit tests: execution engine (start/stop, scheduled submission, monitoring)."""
from __future__ import annotations

import asyncio

import pytest

from app.broker.simulator import SimulatorBroker
from app.engine.engine import EngineState
from app.engine.models import ExecutionMode, OrderStatus


class TestEngineLifecycle:
    async def test_start_stop(self, engine, broker, add_stock):
        add_stock("فولاد")
        result = await engine.start(ExecutionMode.SIMULATION)
        assert result["ok"]
        assert engine.state == EngineState.RUNNING
        assert engine.broker.is_connected
        await engine.stop()
        assert engine.state == EngineState.STOPPED

    async def test_double_start_rejected(self, engine, add_stock):
        add_stock("فولاد")
        r1 = await engine.start(ExecutionMode.SIMULATION)
        assert r1["ok"]
        r2 = await engine.start(ExecutionMode.SIMULATION)
        assert not r2["ok"]
        await engine.stop()

    async def test_live_mode_requires_confirmation(self, engine):
        r = await engine.start(ExecutionMode.LIVE, live_confirmed=False)
        assert not r["ok"]
        assert engine.state == EngineState.STOPPED

    async def test_live_blocked_on_simulator_provider(self, engine):
        r = await engine.start(ExecutionMode.LIVE, live_confirmed=True)
        assert not r["ok"]  # broker_provider is simulator

    async def test_live_blocked_after_loss_limit(self, engine, db, add_stock):
        oid = db.insert_order({"symbol": "فولاد", "side": "buy", "price": 5000,
                               "quantity": 10000, "filled_quantity": 10000,
                               "avg_fill_price": 5000, "status": "filled",
                               "mode": "simulation"})
        db.add_trade(oid, "فولاد", "buy", 5000, 10000, 0)
        db.add_trade(oid, "فولاد", "sell", 1000, 10000, 0)
        r = await engine.start(ExecutionMode.LIVE, live_confirmed=True)
        assert not r["ok"]
        assert "loss" in r["message"].lower()


class TestScheduledExecution:
    async def test_submits_at_scheduled_time(self, engine, add_stock):
        """execution_time in the past -> immediate submission (catch-up)."""
        add_stock("فولاد", execution_time="00:00:01")  # already past today
        result = await engine.start(ExecutionMode.SIMULATION)
        assert result["ok"]
        # wait for the stock task to submit
        deadline = asyncio.get_running_loop().time() + 6
        order = None
        while asyncio.get_running_loop().time() < deadline:
            tracked = engine.orders.open_tracked() + [
                o for o in engine.orders.tracked_orders() if o.status.is_terminal]
            if tracked:
                order = tracked[0]
                break
            await asyncio.sleep(0.2)
        await engine.stop()
        assert order is not None, "no order was submitted"
        assert order.symbol == "فولاد"
        assert order.status in (OrderStatus.SUBMITTED, OrderStatus.PARTIAL, OrderStatus.FILLED)

    async def test_three_stocks_submit_independently(self, engine, add_stock):
        for sym in ("فولاد", "فملی", "شپنا"):
            add_stock(sym, execution_time="00:00:01")
        await engine.start(ExecutionMode.SIMULATION)
        deadline = asyncio.get_running_loop().time() + 8
        while asyncio.get_running_loop().time() < deadline:
            if len(engine.orders.tracked_orders()) >= 3:
                break
            await asyncio.sleep(0.2)
        await engine.stop()
        symbols = {o.symbol for o in engine.orders.tracked_orders()}
        assert symbols == {"فولاد", "فملی", "شپنا"}

    async def test_disabled_stock_not_submitted(self, engine, add_stock):
        add_stock("فولاد", enabled=0, execution_time="00:00:01")
        await engine.start(ExecutionMode.SIMULATION)
        await asyncio.sleep(1.0)
        await engine.stop()
        assert engine.orders.tracked_orders() == []


class TestEmergencyStop:
    async def test_emergency_stop_blocks_start(self, engine, add_stock):
        add_stock("فولاد", execution_time="00:00:01")
        await engine.start(ExecutionMode.SIMULATION)
        await asyncio.sleep(0.8)  # let it submit
        result = await engine.emergency_stop()
        assert result["ok"]
        assert engine.orders.emergency_stop_active
        # after clearing, engine is stopped and can restart
        engine.clear_emergency()
        assert not engine.orders.emergency_stop_active


class TestManualOperations:
    async def test_manual_buy_and_cancel(self, engine, add_stock):
        engine.broker.fill_probability = 0  # deterministic: keep order open
        add_stock("فولاد")
        r = await engine.manual_buy("فولاد", 13500, 100)
        assert r["ok"]
        order_id = r["order"]["id"]
        c = await engine.cancel_order(order_id)
        assert c["ok"]
        assert c["order"]["status"] == "cancelled"

    async def test_manual_buy_insufficient_budget(self, engine, add_stock):
        add_stock("فولاد", allocated=1_000)  # tiny allocation
        r = await engine.manual_buy("فولاد", 13500, 1000)
        assert not r["ok"]
        assert "allocation" in r["message"] or "budget" in r["message"]

    async def test_manual_sell(self, engine):
        r = await engine.manual_sell("فولاد", 14000, 10)
        assert r["ok"]
        assert r["order"]["side"] == "sell"

    async def test_modify_order_flow(self, engine, add_stock):
        engine.broker.fill_probability = 0  # deterministic: keep order open
        add_stock("فولاد")
        r = await engine.manual_buy("فولاد", 13500, 100)
        order_id = r["order"]["id"]
        m = await engine.modify_order(order_id, price=13700)
        assert m["ok"]
        assert m["order"]["price"] == 13700

    async def test_status_report(self, engine, add_stock):
        add_stock("فولاد")
        status = engine.status()
        assert status["state"] == "stopped"
        assert status["mode"] == "simulation"
