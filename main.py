#!/usr/bin/env python3
"""
main.py - Tehran Trading Bot entry point.

Wires all modules together and starts:
  * the asyncio execution engine (main thread)
  * the Flask dashboard (daemon thread) - http://127.0.0.1:5000

Usage:
    python main.py                 # start with settings from .env
    python main.py --init-demo     # seed three demo stocks for first run
"""
from __future__ import annotations

import argparse
import asyncio
import signal
import sys
import threading

from app.broker import build_broker
from app.capital.capital import CapitalManager
from config.settings import Settings, setup_logging, PROJECT_ROOT
from app.services.app_factory import create_dashboard
from app.services.event_bus import EventBus
from app.database.db import Database
from app.engine.engine import ExecutionEngine
from app.network.monitor import NetworkMonitor
from app.engine.order_manager import OrderManager
from app.portfolio.portfolio import PortfolioService
from app.reporting.reports import ReportService
from app.security.auth import AuthService
from app.security.audit import AuditLogger
from app.security.crypto import CredentialVault, load_or_create_master_key
from app.strategies import build_strategy


def build_application(settings: Settings):
    """Construct the full dependency graph. Returns (app_ctx, loop_runner)."""
    settings.ensure_directories()
    db = Database(settings.db_path, url=settings.database_url or None)

    master_key = load_or_create_master_key(settings.security_master_key, PROJECT_ROOT)
    vault = CredentialVault(master_key)

    auth = AuthService(db, settings.session_ttl_minutes)
    auth.ensure_admin_user(settings.admin_username, settings.admin_initial_password)
    audit = AuditLogger(db)

    broker = build_broker(settings)
    orders = OrderManager(db, broker)
    capital = CapitalManager(
        db,
        total_capital=100_000_000.0 if settings.broker_provider == "simulator" else settings.max_total_investment,
        commission_buy_rate=settings.commission_buy_rate,
        commission_sell_rate=settings.commission_sell_rate,
        max_total_investment=settings.max_total_investment,
        max_loss_limit=settings.max_loss_limit,
        max_daily_orders=settings.max_daily_orders,
    )
    portfolio = PortfolioService(db, broker)
    strategy = build_strategy("scheduled")
    events = EventBus()
    orders.events = events
    engine = ExecutionEngine(db, broker, orders, capital, portfolio, strategy, settings,
                             events=events)
    network = NetworkMonitor(db, broker, settings)
    reports = ReportService(db, settings.data_dir / "exports")

    class AppContext:
        pass

    ctx = AppContext()
    ctx.settings = settings
    ctx.db = db
    ctx.vault = vault
    ctx.auth = auth
    ctx.audit = audit
    ctx.broker = broker
    ctx.orders = orders
    ctx.capital = capital
    ctx.portfolio = portfolio
    ctx.engine = engine
    ctx.network = network
    ctx.reports = reports
    ctx.events = events
    return ctx


def seed_demo_stocks(db: Database) -> None:
    """Create three default configured symbols (requirement: >=3 symbols)."""
    if db.list_stocks():
        return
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
    print("seeded 3 demo stocks: فولاد / فملی / شپنا")


def main() -> int:
    parser = argparse.ArgumentParser(description="Tehran Stock Exchange Trading Bot")
    parser.add_argument("--init-demo", action="store_true",
                        help="seed three demo stock configurations on first run")
    args = parser.parse_args()

    settings = Settings.from_env()
    logger = setup_logging(settings)
    logger.info("Starting Tehran Trading Bot (%s env, broker=%s)",
                settings.app_env, settings.broker_provider)

    ctx = build_application(settings)

    if args.init_demo:
        seed_demo_stocks(ctx.db)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    ctx.loop = loop  # dashboard API submits engine coroutines to this loop

    dashboard_server = create_dashboard(ctx)

    def run_dashboard() -> None:
        dashboard_server.serve_forever()

    dashboard_thread = threading.Thread(target=run_dashboard, daemon=True,
                                        name="dashboard")
    dashboard_thread.start()
    logger.info("Dashboard available at http://%s:%s (login: %s)",
                settings.app_host, settings.app_port, settings.admin_username)

    async def run_engine() -> None:
        ctx.network.start()

        # restart recovery (spec #17): resume simulation automatically,
        # live mode requires explicit re-confirmation after restart
        recovery = ctx.engine.resume_from_restart()
        if recovery.get("resumed"):
            from app.engine.models import ExecutionMode
            result = await ctx.engine.start(ExecutionMode.SIMULATION)
            logger.info("restart recovery: engine resumed (%s)", result.get("message"))

        stop_event = asyncio.Event()

        def request_shutdown(sig, frame):
            logger.info("signal %s received - shutting down", sig)
            stop_event.set()

        signal.signal(signal.SIGINT, request_shutdown)
        signal.signal(signal.SIGTERM, request_shutdown)

        await stop_event.wait()
        # graceful shutdown
        if ctx.engine.state.value != "stopped":
            await ctx.engine.stop()
        await ctx.network.stop()
        await ctx.broker.disconnect()

    try:
        loop.run_until_complete(run_engine())
    except KeyboardInterrupt:
        pass
    finally:
        loop.close()
        ctx.db.close()
        logger.info("shutdown complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
