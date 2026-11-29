"""
tests/conftest.py
=================
Shared pytest fixtures: temp database, simulator broker, managers, engine.
Also runs an asyncio loop in a background thread for API-level tests.
"""
from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path

import pytest

# make the project root importable regardless of pytest cwd
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.broker.simulator import SimulatorBroker  # noqa: E402
from app.capital.capital import CapitalManager  # noqa: E402
from app.database.db import Database  # noqa: E402
from app.engine.engine import ExecutionEngine  # noqa: E402
from app.engine.order_manager import OrderManager  # noqa: E402
from app.portfolio.portfolio import PortfolioService  # noqa: E402
from app.security.auth import AuthService, hash_password  # noqa: E402
from app.security.crypto import CredentialVault  # noqa: E402
from app.strategies.scheduled import ScheduledStrategy  # noqa: E402


class MiniSettings:
    """Settings stub with fast test-friendly timings."""
    order_poll_interval_sec = 0.1
    submit_retry_attempts = 2
    submit_retry_backoff_sec = 0.05
    broker_provider = "simulator"
    app_host = "127.0.0.1"
    app_port = 5199
    session_ttl_minutes = 30
    fixed_public_ip = ""
    network_check_url = "https://api.ipify.org"
    network_check_interval_sec = 3600
    api_response_warn_ms = 1500
    max_total_investment = 500_000_000.0
    log_dir = Path("/tmp/tteb-test-logs")
    backup_dir = Path("/tmp/tteb-test-backups")
    data_dir = Path("/tmp/tteb-test-data")


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    yield database
    database.close()


@pytest.fixture()
def broker():
    sim = SimulatorBroker(
        initial_cash=500_000_000.0,
        fill_probability=0.9, partial_fill_ratio=0.3,
        reject_probability=0.0, timeout_probability=0.0,
        disconnect_probability=0.0,
        latency_ms_range=(1, 5),
    )
    yield sim
    # price walk task is only started after connect(); nothing to clean in most tests


@pytest.fixture()
def order_manager(db, broker):
    return OrderManager(db, broker)


@pytest.fixture()
def capital(db):
    return CapitalManager(
        db, total_capital=500_000_000.0,
        max_total_investment=500_000_000.0,
    )


@pytest.fixture()
def engine(db, broker, order_manager, capital):
    eng = ExecutionEngine(
        db, broker, order_manager, capital,
        PortfolioService(db, broker),
        ScheduledStrategy(), MiniSettings(),
    )
    yield eng


@pytest.fixture()
def vault():
    return CredentialVault("test-master-key-for-pytest")


@pytest.fixture()
def auth(db):
    svc = AuthService(db, session_ttl_minutes=30)
    svc.ensure_admin_user("admin", "Secret!123")
    return svc


@pytest.fixture()
def add_stock(db):
    def _add(symbol="فولاد", qty=1000, price=13500, allocated=50_000_000.0,
             execution_time="08:45:00", enabled=1):
        return db.add_stock({
            "symbol": symbol, "enabled": enabled, "target_quantity": qty,
            "order_price": price, "allocated_amount": allocated,
            "execution_time": execution_time, "max_modifications": 3,
            "min_price": price * 0.9, "max_price": price * 1.1,
            "priority": 5, "status": "idle",
        })
    return _add


@pytest.fixture()
def app_ctx(db, broker, order_manager, capital):
    """Full application context like main.py's build_application."""
    from app.portfolio.portfolio import PortfolioService as _PS
    from app.reporting.reports import ReportService
    from app.security.auth import AuthService
    from app.security.audit import AuditLogger
    from app.security.crypto import CredentialVault as _CV
    from app.engine.engine import ExecutionEngine
    from app.network.monitor import NetworkMonitor
    from app.services.event_bus import EventBus

    class Ctx:
        pass

    ctx = Ctx()
    ctx.settings = MiniSettings()
    ctx.db = db
    ctx.vault = _CV("test-key")
    ctx.auth = AuthService(db, 30)
    ctx.auth.ensure_admin_user("admin", "Secret!123")
    ctx.audit = AuditLogger(db)
    ctx.broker = broker
    ctx.orders = order_manager
    ctx.capital = capital
    ctx.portfolio = _PS(db, broker)
    ctx.engine = ExecutionEngine(db, broker, order_manager, capital,
                                 ctx.portfolio, ScheduledStrategy(), ctx.settings)
    ctx.network = NetworkMonitor(db, broker, ctx.settings)
    ctx.reports = ReportService(db, __import__("pathlib").Path("/tmp/tteb-api-tests"))
    ctx.events = EventBus()
    return ctx
