"""Unit tests: database layer (CRUD, sessions, persistence, backup)."""
from __future__ import annotations

import pytest

from app.database.db import Database


class TestStockCRUD:
    def test_add_get_update_delete(self, db):
        sid = db.add_stock({
            "symbol": "فولاد", "enabled": 1, "target_quantity": 100,
            "order_price": 1000, "allocated_amount": 200_000,
            "execution_time": "08:45:00", "max_modifications": 3,
            "min_price": 900, "max_price": 1100, "priority": 5, "status": "idle",
        })
        stock = db.get_stock(sid)
        assert stock["symbol"] == "فولاد"
        assert stock["created_at"]  # timestamps recorded

        db.update_stock(sid, {"order_price": 1200, "enabled": 0})
        stock = db.get_stock(sid)
        assert stock["order_price"] == 1200
        assert stock["enabled"] == 0

        assert db.get_stock_by_symbol("فولاد")["id"] == sid
        db.delete_stock(sid)
        assert db.get_stock(sid) is None

    def test_set_stock_status(self, db):
        sid = db.add_stock({
            "symbol": "شپنا", "enabled": 1, "target_quantity": 10,
            "order_price": 100, "allocated_amount": 1000,
            "execution_time": "08:45:00", "max_modifications": 1,
            "priority": 1, "status": "idle",
        })
        db.set_stock_status(sid, "monitoring")
        assert db.get_stock(sid)["status"] == "monitoring"


class TestOrdersPersistence:
    def test_order_lifecycle_rows(self, db):
        oid = db.insert_order({
            "symbol": "فولاد", "side": "buy", "price": 1000, "quantity": 50,
            "status": "pending", "mode": "simulation", "stock_id": None,
        })
        db.update_order(oid, {"status": "submitted", "broker_order_id": "B-1"})
        order = db.get_order(oid)
        assert order["status"] == "submitted"
        assert order["broker_order_id"] == "B-1"

        db.update_order(oid, {"filled_quantity": 20, "status": "partial",
                              "avg_fill_price": 1005})
        order = db.get_order(oid)
        assert order["filled_quantity"] == 20

        open_rows = db.open_orders("فولاد")
        assert len(open_rows) == 1

        db.update_order(oid, {"status": "filled", "filled_quantity": 50})
        assert db.open_orders("فولاد") == []

    def test_list_orders_filters(self, db):
        db.insert_order({"symbol": "A", "side": "buy", "price": 1, "quantity": 1,
                         "status": "filled", "mode": "simulation"})
        db.insert_order({"symbol": "B", "side": "sell", "price": 1, "quantity": 1,
                         "status": "cancelled", "mode": "simulation"})
        assert len(db.list_orders(symbol="A")) == 1
        assert len(db.list_orders(status="cancelled")) == 1


class TestSessionsAndUsers:
    def test_session_expiry(self, db):
        db.create_user("u1", hash := "hash", "admin")
        user = db.get_user("u1")
        db.save_session("tok", user["id"], "admin", ttl_minutes=30)
        assert db.get_session("tok")
        db.delete_session("tok")
        assert db.get_session("tok") is None


class TestCredentialsAndMeta:
    def test_credential_upsert(self, db):
        db.save_credential("mofid", "encrypted-blob")
        assert db.get_credential("mofid") == "encrypted-blob"
        db.save_credential("mofid", "new-blob")
        assert db.get_credential("mofid") == "new-blob"

    def test_meta(self, db):
        assert db.get_meta("missing") is None
        db.set_meta("k", "v1")
        db.set_meta("k", "v2")
        assert db.get_meta("k") == "v2"


class TestMaintenance:
    def test_backup(self, db, tmp_path):
        db.set_meta("marker", "xyz")
        dest = db.backup_to(tmp_path / "backup.db")
        restored = Database(dest)
        assert restored.get_meta("marker") == "xyz"
        restored.close()

    def test_schema_version_recorded(self, db):
        assert int(db.get_meta("schema_version")) >= 1
