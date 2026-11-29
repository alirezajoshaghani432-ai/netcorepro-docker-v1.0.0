"""Unit tests: reporting (CSV/Excel export, summary) and portfolio analytics."""
from __future__ import annotations

import pytest

from app.broker.base import BrokerError
from app.reporting.reports import ReportService


class TestReports:
    def _seed(self, db):
        oid = db.insert_order({
            "symbol": "فولاد", "side": "buy", "price": 13500, "quantity": 100,
            "filled_quantity": 100, "avg_fill_price": 13480, "status": "filled",
            "api_response_ms": 120, "mode": "simulation", "broker_order_id": "SIM-1",
        })
        db.add_trade(oid, "فولاد", "buy", 13480, 100, 20_000)
        db.insert_order({
            "symbol": "فملی", "side": "buy", "price": 8200, "quantity": 200,
            "filled_quantity": 80, "avg_fill_price": 8210, "status": "partial",
            "api_response_ms": 90, "mode": "simulation",
        })
        db.add_audit("admin", "login.success", ip="127.0.0.1")

    def test_orders_rows(self, db):
        self._seed(db)
        svc = ReportService(db, __import__("pathlib").Path("/tmp/tteb-reports"))
        rows = svc.orders_report_rows()
        assert len(rows) == 2
        # list_orders is DESC by id -> row[0] is the second order (فملی)
        assert rows[0][1] == "فملی"
        assert rows[1][1] == "فولاد"
        assert rows[1][6] == 100          # filled qty
        assert rows[1][12] == 120         # api response ms

    def test_csv_export(self, db, tmp_path):
        self._seed(db)
        svc = ReportService(db, tmp_path)
        path = svc.export_csv("orders")
        assert path.exists()
        content = path.read_text(encoding="utf-8-sig")
        assert "فولاد" in content
        assert path.name == "orders_report.csv"

    def test_xlsx_export(self, db, tmp_path):
        self._seed(db)
        svc = ReportService(db, tmp_path)
        path = svc.export_xlsx("orders")
        assert path.exists()
        assert path.stat().st_size > 1000

    def test_trades_and_audit_export(self, db, tmp_path):
        self._seed(db)
        svc = ReportService(db, tmp_path)
        assert svc.export_csv("trades").exists()
        assert svc.export_csv("audit").exists()
        assert svc.export_xlsx("trades").exists()

    def test_summary(self, db):
        self._seed(db)
        svc = ReportService(db, __import__("pathlib").Path("/tmp/tteb-reports"))
        s = svc.summary()
        assert s["total_orders"] == 2
        assert s["filled"] == 1
        assert s["partial"] == 1
        assert s["avg_api_response_ms"] == 105


class TestPortfolio:
    async def test_snapshot_with_positions(self, db, broker):
        from app.portfolio.portfolio import PortfolioService
        broker._connected = True
        broker._authenticated = True
        broker._positions["فولاد"] = {"quantity": 100, "avg_price": 13000.0}
        broker._prices["فولاد"] = 13500.0
        svc = PortfolioService(db, broker)
        view = await svc.snapshot()
        assert len(view.positions) == 1
        pos = view.positions[0]
        assert pos.market_value == 1_350_000
        assert pos.unrealized_pnl == 50_000
        assert pos.unrealized_pnl_pct == pytest.approx(50_000 / 1_300_000 * 100, rel=1e-3)

    async def test_snapshot_broker_down_degrades(self, db, broker):
        from app.portfolio.portfolio import PortfolioService
        broker._connected = False

        async def fail():
            raise BrokerError("down")
        broker.get_portfolio = fail
        svc = PortfolioService(db, broker)
        view = await svc.snapshot()
        assert view.positions == []
