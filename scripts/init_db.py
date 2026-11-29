#!/usr/bin/env python3
"""
Database initialization script.

* SQLite (default): creates data/trading_bot.db with the full schema and
  seeds the admin user.
* PostgreSQL: run `alembic upgrade head` (executed automatically when
  DATABASE_URL points at PostgreSQL and alembic is importable).

Usage:
    python scripts/init_db.py                 # initialize + seed admin
    python scripts/init_db.py --init-demo     # also seed 3 demo symbols
    python scripts/init_db.py --drop-sqlite   # DANGER: delete local sqlite file first
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, setup_logging  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize the trading bot database")
    parser.add_argument("--init-demo", action="store_true",
                        help="seed three demo stock configurations")
    parser.add_argument("--drop-sqlite", action="store_true",
                        help="DANGER: remove the local SQLite file before initializing")
    args = parser.parse_args()

    settings = Settings.from_env()
    logger = setup_logging(settings)

    if args.drop_sqlite and settings.db_path.exists() and settings.db_path.is_file():
        settings.db_path.unlink()
        logger.warning("removed existing sqlite database %s", settings.db_path)

    if settings.database_url:
        logger.info("DATABASE_URL detected - applying alembic migrations")
        from alembic import command
        from alembic.config import Config
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        command.upgrade(alembic_cfg, "head")
        logger.info("alembic upgrade head complete")
        url = settings.database_url
    else:
        url = f"sqlite:///{settings.db_path}"
        logger.info("initializing sqlite database at %s", settings.db_path)

    from app.database.db import Database

    db = Database(url=url)
    logger.info("schema ready (tables: %s)", ", ".join(sorted({
        "users", "sessions", "credentials", "stocks", "orders", "trades",
        "capital_events", "audit_log", "network_metrics", "notifications", "meta"})))

    # seed admin user
    from app.security.auth import AuthService

    auth = AuthService(db, settings.session_ttl_minutes)
    auth.ensure_admin_user(settings.admin_username, settings.admin_initial_password)
    logger.info("admin account ready: '%s' (change the default password after first login)",
                settings.admin_username)

    if args.init_demo:
        if not db.list_stocks():
            demo = [
                ("فولاد", 1000, 13500, 15_000_000, "08:45:00", 3),
                ("فملی", 2000, 8200, 18_000_000, "08:45:10", 2),
                ("شپنا", 500, 9600, 5_000_000, "08:45:20", 3),
            ]
            for symbol, qty, price, alloc, exec_time, prio in demo:
                db.add_stock({
                    "symbol": symbol, "enabled": 1, "target_quantity": qty,
                    "order_price": price, "allocated_amount": alloc,
                    "execution_time": exec_time, "max_modifications": 3,
                    "min_price": price * 0.9, "max_price": price * 1.05,
                    "priority": prio, "status": "idle",
                })
            logger.info("seeded 3 demo stocks: فولاد / فملی / شپنا")
        else:
            logger.info("stocks already configured - demo seeding skipped")

    db.close()
    logger.info("database initialization complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
