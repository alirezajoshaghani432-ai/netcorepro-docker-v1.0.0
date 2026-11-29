"""Unit tests: capital_manager (allocation, commissions, buying power, limits)."""
from __future__ import annotations

import pytest

from app.capital.capital import CapitalError, CapitalManager


class TestCommissions:
    def test_buy_commission(self):
        cm = CapitalManager(db=None, total_capital=1_000_000, commission_buy_rate=0.0015)
        assert cm.buy_commission(10_000_000) == 15_000

    def test_sell_commission(self):
        cm = CapitalManager(db=None, total_capital=1_000_000, commission_sell_rate=0.0015)
        assert cm.sell_commission(10_000_000) == 15_000

    def test_total_cost_includes_commission(self):
        cm = CapitalManager(db=None, total_capital=1_000_000)
        cost = cm.total_cost(price=1000, quantity=100)
        assert cost == 100_000 + 150


class TestQuantityMath:
    def test_max_affordable_quantity(self):
        cm = CapitalManager(db=None, total_capital=1_000_000, commission_buy_rate=0.0015)
        # budget 215,000 @ 1000 => q*(1000*1.0015) <= 215000 -> q=214
        q = cm.max_affordable_quantity(1000, 215_000)
        assert q == 214
        assert cm.total_cost(1000, q) <= 215_000
        assert cm.total_cost(1000, q + 1) > 215_000

    def test_zero_budget(self):
        cm = CapitalManager(db=None, total_capital=1_000_000)
        assert cm.max_affordable_quantity(1000, 0) == 0


class TestReservation:
    def test_reserve_and_release(self, db):
        cm = CapitalManager(db, total_capital=10_000_000)
        cm.reserve(stock_id=1, amount=2_000_000)
        cm.reserve(stock_id=2, amount=1_000_000)
        assert cm.reserved_total == 3_000_000
        cm.release(stock_id=1)
        assert cm.reserved_total == 1_000_000
        # releasing more than reserved is clamped
        cm.release(stock_id=2, amount=9_999_999)
        assert cm.reserved_total == 0
        events = db.list_capital_events()
        assert any(e["type"] == "reserve" for e in events)
        assert any(e["type"] == "release" for e in events)


class TestAllocationLimits:
    def test_allocation_within_ceiling(self, db, add_stock):
        cm = CapitalManager(db, total_capital=100_000_000)
        add_stock("فولاد", allocated=40_000_000)
        cm.validate_allocation(stock_id=None, allocated_amount=50_000_000)  # 40+50<=100 OK

    def test_allocation_exceeds_ceiling(self, db, add_stock):
        cm = CapitalManager(db, total_capital=100_000_000)
        add_stock("فولاد", allocated=60_000_000)
        with pytest.raises(CapitalError):
            cm.validate_allocation(stock_id=None, allocated_amount=50_000_000)

    def test_negative_allocation_rejected(self, db):
        cm = CapitalManager(db, total_capital=100_000_000)
        with pytest.raises(CapitalError):
            cm.validate_allocation(None, -1)

    def test_allocation_excludes_current_stock(self, db, add_stock):
        cm = CapitalManager(db, total_capital=100_000_000)
        sid = add_stock("فملی", allocated=80_000_000)
        # updating stock 1 to 90M: total excluding itself = 0 + 90 = 90 <= 100 -> OK
        cm.validate_allocation(stock_id=sid, allocated_amount=90_000_000)


class TestPreflight:
    def test_preflight_passes(self, db):
        cm = CapitalManager(db, total_capital=100_000_000)
        cm.preflight_buy_check(price=1000, quantity=100, budget=500_000, allocated_amount=200_000)

    def test_preflight_blocks_over_budget(self, db):
        cm = CapitalManager(db, total_capital=100_000_000)
        with pytest.raises(CapitalError, match="insufficient budget"):
            cm.preflight_buy_check(price=1000, quantity=1000, budget=500_000,
                                   allocated_amount=10_000_000)

    def test_preflight_blocks_over_allocation(self, db):
        cm = CapitalManager(db, total_capital=100_000_000)
        with pytest.raises(CapitalError, match="exceeds stock allocation"):
            cm.preflight_buy_check(price=1000, quantity=500, budget=5_000_000,
                                   allocated_amount=200_000)

    def test_preflight_blocks_overcommit(self, db):
        cm = CapitalManager(db, total_capital=100_000_000)
        cm.reserve(1, 99_900_000)
        with pytest.raises(CapitalError, match="overcommit"):
            cm.preflight_buy_check(price=1000, quantity=500, budget=5_000_000,
                                   allocated_amount=5_000_000)

    def test_daily_order_limit(self, db):
        cm = CapitalManager(db, total_capital=100_000_000, max_daily_orders=2)
        cm.note_order_submitted()
        cm.note_order_submitted()
        with pytest.raises(CapitalError, match="daily order limit"):
            cm.preflight_buy_check(price=1000, quantity=10, budget=1_000_000,
                                   allocated_amount=1_000_000)


class TestLossLimit:
    def test_loss_limit_breach(self, db):
        cm = CapitalManager(db, total_capital=100_000_000, max_loss_limit=1_000_000)
        assert not cm.loss_limit_breached()
        # big losing round-trip: buy 10,000 @ 5,000 -> sell @ 1,000 => -40M loss
        oid = db.insert_order({"symbol": "فولاد", "side": "buy", "price": 5000, "quantity": 10000,
                               "filled_quantity": 10000, "avg_fill_price": 5000,
                               "status": "filled", "mode": "simulation"})
        db.add_trade(oid, "فولاد", "buy", 5000, 10000, 0)
        db.add_trade(oid, "فولاد", "sell", 1000, 10000, 0)
        assert cm.realized_pnl() < 0
        assert cm.loss_limit_breached()
