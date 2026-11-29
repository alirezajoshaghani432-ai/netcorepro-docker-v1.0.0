"""Reporting v2: period reports, per-symbol performance, FIFO realized P&L."""
from __future__ import annotations

import pytest

from app.database.db import Database
from app.reporting.reports import ReportService


def _seed(db):
    # order 1: buy 100 @ 1000 filled
    o1 = db.insert_order({"symbol": "فولاد", "side": "buy", "price": 1000.0,
                          "quantity": 100, "status": "filled",
                          "filled_quantity": 100, "avg_fill_price": 1000.0})
    db.add_trade(o1, "فولاد", "buy", 1000.0, 100, 1500.0)
    # order 2: buy 100 @ 1200 filled (higher lot)
    o2 = db.insert_order({"symbol": "فولاد", "side": "buy", "price": 1200.0,
                          "quantity": 100, "status": "filled",
                          "filled_quantity": 100, "avg_fill_price": 1200.0})
    db.add_trade(o2, "فولاد", "buy", 1200.0, 100, 1800.0)
    # order 3: sell 150 @ 1300 -> FIFO matches 100@1000 + 50@1200
    o3 = db.insert_order({"symbol": "فولاد", "side": "sell", "price": 1300.0,
                          "quantity": 150, "status": "filled",
                          "filled_quantity": 150, "avg_fill_price": 1300.0})
    db.add_trade(o3, "فولاد", "sell", 1300.0, 150, 2000.0)
    # order 4: another symbol, rejected
    db.insert_order({"symbol": "فملی", "side": "buy", "price": 500.0,
                     "quantity": 10, "status": "rejected"})


@pytest.fixture()
def service(tmp_path):
    db = Database(tmp_path / "t.db")
    _seed(db)
    svc = ReportService(db, tmp_path / "exports")
    yield svc
    db.close()


def test_period_report_buckets(service):
    report = service.period_report("daily")
    assert report["kind"] == "daily"
    assert len(report["rows"]) == 1  # everything happens "today"
    row = report["rows"][0]
    assert row["orders"] == 4
    assert row["filled"] == 3
    assert row["failed"] == 1  # rejected maps to failed
    assert row["buy_value"] == pytest.approx(100 * 1000 + 100 * 1200)
    assert row["sell_value"] == pytest.approx(150 * 1300)


def test_period_report_monthly_key(service):
    report = service.period_report("monthly")
    assert all(len(r["period"]) == 7 for r in report["rows"])


def test_period_report_invalid_kind(service):
    with pytest.raises(ValueError):
        service.period_report("hourly")


def test_per_symbol_performance(service):
    rows = {r["symbol"]: r for r in service.per_symbol_performance()["rows"]}
    assert rows["فولاد"]["orders"] == 3
    assert rows["فولاد"]["filled"] == 3
    assert rows["فملی"]["failed"] == 1
    assert rows["فولاد"]["buy_qty"] == 200
    assert rows["فولاد"]["sell_qty"] == 150


def test_fifo_realized_pnl(service):
    report = service.pnl_report()
    # realized: 100*(1300-1000) + 50*(1300-1200) - fee 2000 = 30000 + 5000 - 2000
    assert report["realized_total"] == pytest.approx(33_000)
    assert report["fees_total"] == pytest.approx(1500 + 1800 + 2000)
    # open lot: 50 remaining @1200
    assert len(report["open_lots"]) == 1
    lot = report["open_lots"][0]
    assert lot["quantity"] == 50
    assert lot["avg_price"] == pytest.approx(1200.0)
    assert report["realized_by_symbol"]["فولاد"] == pytest.approx(33_000)
