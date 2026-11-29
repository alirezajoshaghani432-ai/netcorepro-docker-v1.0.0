"""SQLAlchemy v2 layer: URL validation, notifications, normalization,
auto-column migration, placeholder translation."""
from __future__ import annotations

import sqlite3

import pytest

from app.database.db import Database, iso_now


def test_invalid_database_url_falls_back_to_sqlite(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "file:/tmp/not-a-sqlalchemy-url.db")
    db = Database(tmp_path / "fallback.db")  # explicit path beats the env var
    assert db._is_sqlite
    db.close()

    db2 = Database(url=None, db_path=None)
    # env var ignored (invalid scheme) -> default sqlite location
    assert db2._is_sqlite
    db2.close()


def test_valid_postgres_url_is_accepted(monkeypatch, tmp_path):
    from app.database.db import Database as D
    url = "postgresql+psycopg2://user:pass@localhost:5432/tsebot"
    assert D._is_valid_sa_url(url)
    assert not D._is_valid_sa_url("file:/tmp/x.db")
    assert not D._is_valid_sa_url("ftp://nope")
    assert D._is_valid_sa_url("postgresql://")  # parses (default host)


def test_query_placeholder_translation(tmp_path):
    db = Database(tmp_path / "t.db")
    db.add_stock({"symbol": "فولاد", "target_quantity": 10, "order_price": 100.0,
                  "allocated_amount": 1000.0, "execution_time": "08:45:00"})
    rows = db.query("SELECT * FROM stocks WHERE symbol=?", ("فولاد",))
    assert len(rows) == 1
    row = db.query_one("SELECT * FROM stocks WHERE symbol=?", ("فولاد",))
    assert row["target_quantity"] == 10
    # SQLite NUMERIC affinity may store exact values as INTEGER; business code
    # normalises through float() - assert value equality here
    assert float(row["order_price"]) == 100.0
    db.close()


def test_notification_center(tmp_path):
    db = Database(tmp_path / "t.db")
    nid = db.add_notification("warning", "تست", "پیام", source="unit")
    items = db.list_notifications()
    assert items[0]["title"] == "تست" and items[0]["read"] == 0
    assert db.unread_notification_count() == 1
    db.mark_notifications_read()
    assert db.unread_notification_count() == 0
    assert db.list_notifications(unread_only=True) == []
    assert nid >= 1


def test_auto_column_migration_on_legacy_schema(tmp_path):
    """A pre-v2 database (no strategy column) keeps working after upgrade."""
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE stocks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL UNIQUE,
        enabled INTEGER NOT NULL DEFAULT 1,
        target_quantity INTEGER NOT NULL,
        order_price REAL NOT NULL,
        allocated_amount REAL NOT NULL,
        execution_time TEXT NOT NULL DEFAULT '08:45:00',
        max_modifications INTEGER NOT NULL DEFAULT 3,
        min_price REAL, max_price REAL,
        priority INTEGER NOT NULL DEFAULT 5,
        status TEXT NOT NULL DEFAULT 'idle',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.commit()
    conn.close()

    db = Database(path)
    cols = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(stocks)")}
    assert "strategy" in cols
    sid = db.add_stock({"symbol": "فولاد", "target_quantity": 5,
                        "order_price": 10.0, "allocated_amount": 100.0,
                        "execution_time": "08:45:00"})
    stock = db.get_stock(sid)
    assert stock["strategy"] == "scheduled"
    db.close()


def test_per_symbol_strategy_field_roundtrip(tmp_path):
    db = Database(tmp_path / "t.db")
    sid = db.add_stock({"symbol": "فملی", "target_quantity": 3, "order_price": 9.0,
                        "allocated_amount": 50.0, "execution_time": "08:45:10",
                        "strategy": "price_condition"})
    assert db.get_stock(sid)["strategy"] == "price_condition"
    db.update_stock(sid, {"strategy": "manual"})
    assert db.get_stock(sid)["strategy"] == "manual"
    db.close()


def test_iso_now_format():
    value = iso_now()
    assert "T" in value and value.endswith(("Z",) ) is False  # ISO-8601 with offset
