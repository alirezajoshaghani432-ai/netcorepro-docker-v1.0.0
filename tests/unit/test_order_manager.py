"""Unit tests: order_manager (lifecycle, duplicate prevention, modify/cancel)."""
from __future__ import annotations

import pytest

from app.broker.base import BrokerOrderRequest, OrderSide
from app.engine.order_manager import DuplicateOrderError, OrderManager
from app.engine.models import ExecutionMode, Order, OrderStatus, validate_stock_config


class TestModels:
    def test_order_properties(self):
        order = Order(symbol="فولاد", side=OrderSide.BUY, price=1000, quantity=10,
                      filled_quantity=4, avg_fill_price=1005)
        assert order.remaining_quantity == 6
        assert order.progress_pct == pytest.approx(40.0)
        assert not order.status.is_terminal

    def test_status_flags(self):
        assert OrderStatus.FILLED.is_terminal
        assert OrderStatus.CANCELLED.is_terminal
        assert OrderStatus.PARTIAL.is_open
        assert OrderStatus.SUBMITTED.is_open

    def test_validate_stock_config(self):
        good = {"symbol": "فولاد", "target_quantity": 10, "order_price": 100,
                "allocated_amount": 1000, "execution_time": "08:45:00"}
        assert validate_stock_config(good) == []
        bad = {"symbol": "", "target_quantity": 0, "order_price": -1,
               "allocated_amount": 0, "execution_time": "25:99:xx",
               "min_price": 100, "max_price": 50}
        problems = validate_stock_config(bad)
        assert len(problems) >= 6


class TestDuplicatePrevention:
    async def test_same_symbol_same_side_blocked(self, order_manager):
        o1 = await order_manager.create_order("فولاد", OrderSide.BUY, 1000, 10,
                                              ExecutionMode.SIMULATION)
        assert o1.status == OrderStatus.PENDING
        with pytest.raises(DuplicateOrderError):
            await order_manager.create_order("فولاد", OrderSide.BUY, 1000, 10,
                                             ExecutionMode.SIMULATION)

    async def test_different_symbol_allowed(self, order_manager):
        await order_manager.create_order("فولاد", OrderSide.BUY, 1000, 10,
                                         ExecutionMode.SIMULATION)
        o2 = await order_manager.create_order("فملی", OrderSide.BUY, 800, 10,
                                              ExecutionMode.SIMULATION)
        assert o2.status == OrderStatus.PENDING

    async def test_after_terminal_state_allowed_again(self, order_manager):
        o1 = await order_manager.create_order("فولاد", OrderSide.BUY, 1000, 10,
                                              ExecutionMode.SIMULATION)
        from app.engine.models import OrderStatus as OS
        o1.status = OS.CANCELLED
        o1.id = 1
        order_manager._persist(o1)
        o2 = await order_manager.create_order("فولاد", OrderSide.BUY, 1000, 10,
                                              ExecutionMode.SIMULATION)
        assert o2.id != o1.id


class TestSubmissionAndFills:
    async def test_submit_flow(self, order_manager):
        order = await order_manager.create_order("فولاد", OrderSide.BUY, 13500, 100,
                                                 ExecutionMode.SIMULATION)
        await order_manager.submit(order)
        assert order.status in (OrderStatus.SUBMITTED, OrderStatus.PARTIAL, OrderStatus.FILLED)
        assert order.broker_order_id and order.broker_order_id.startswith("SIM-")
        assert order.api_response_ms is not None

    async def test_fill_updates_and_trades(self, order_manager, db):
        order = await order_manager.create_order("فولاد", OrderSide.BUY, 13500, 100,
                                                 ExecutionMode.SIMULATION)
        await order_manager.submit(order)
        broker_order_id = order.broker_order_id
        order_manager.broker.force_fill(broker_order_id)
        await order_manager.refresh_from_broker(order)
        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 100
        trades = db.list_trades()
        assert len(trades) >= 1

    async def test_partial_then_rest(self, order_manager):
        order_manager.broker.fill_probability = 0  # deterministic: no auto fills
        order = await order_manager.create_order("فولاد", OrderSide.BUY, 13500, 100,
                                                 ExecutionMode.SIMULATION)
        await order_manager.submit(order)
        order_manager.apply_fill(order, 40, 13500)
        assert order.status == OrderStatus.PARTIAL
        order_manager.apply_fill(order, 100, 13510)
        assert order.status == OrderStatus.FILLED
        # weighted average price
        expected_avg = (40 * 13500 + 60 * 13510) / 100
        assert order.avg_fill_price == pytest.approx(expected_avg)


class TestModifyCancel:
    async def test_modify_price(self, order_manager):
        order_manager.broker.fill_probability = 0  # keep order open (deterministic)
        order = await order_manager.create_order("فولاد", OrderSide.BUY, 13500, 100,
                                                 ExecutionMode.SIMULATION)
        await order_manager.submit(order)
        await order_manager.modify(order, price=13600)
        assert order.price == 13600
        assert order.modification_count == 1

    async def test_modification_budget(self, order_manager):
        order_manager.broker.fill_probability = 0
        order = await order_manager.create_order("فولاد", OrderSide.BUY, 13500, 100,
                                                 ExecutionMode.SIMULATION)
        await order_manager.submit(order)
        for _ in range(3):
            await order_manager.modify(order, price=order.price + 10, max_modifications=3)
        assert order.modification_count == 3
        await order_manager.modify(order, price=99999, max_modifications=3)
        assert order.price != 99999  # budget exhausted
        assert "budget" in (order.error or "")

    async def test_cancel(self, order_manager):
        order_manager.broker.fill_probability = 0
        order = await order_manager.create_order("فولاد", OrderSide.BUY, 13500, 100,
                                                 ExecutionMode.SIMULATION)
        await order_manager.submit(order)
        await order_manager.cancel(order)
        assert order.status == OrderStatus.CANCELLED


class TestEmergencyStop:
    async def test_emergency_blocks_new_orders(self, order_manager):
        order_manager.set_emergency_stop(True)
        with pytest.raises(Exception, match="Emergency stop"):
            await order_manager.create_order("فولاد", OrderSide.BUY, 1000, 10,
                                             ExecutionMode.SIMULATION)

    def test_emergency_rejects_pending(self, order_manager):
        order = Order(symbol="فولاد", side=OrderSide.BUY, price=1000, quantity=10,
                      id=5, status=OrderStatus.PENDING)
        order_manager.register_existing(order)
        order_manager.set_emergency_stop(True)
        assert order.status == OrderStatus.REJECTED
