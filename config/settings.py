"""
config.settings
===============
Central application configuration.

Loads settings from environment variables (via a `.env` file when present)
with safe production defaults. Every module reads configuration through this
single object so behavior is consistent between desktop and server builds.
"""
from __future__ import annotations

import os
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:  # python-dotenv is a hard dependency but keep import local for clarity
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _get_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _validate_database_url(raw: str) -> str:
    """Accept DATABASE_URL only when it is a valid SQLAlchemy URL.

    Guards against unrelated environment variables that happen to share the
    name (the app then falls back to SQLite instead of failing at boot).
    """
    url = (raw or "").strip()
    if not url:
        return ""
    if not url.lower().startswith((
            "sqlite", "postgresql", "postgres", "mysql", "mariadb", "mssql", "oracle")):
        return ""
    try:
        from sqlalchemy.engine import make_url
        make_url(url)
        return url
    except Exception:
        return ""


@dataclass
class Settings:
    """Immutable-ish snapshot of all runtime configuration."""

    # --- application ---
    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 5000
    log_level: str = "INFO"
    log_dir: Path = PROJECT_ROOT / "logs"
    backup_dir: Path = PROJECT_ROOT / "backups"
    data_dir: Path = PROJECT_ROOT / "data"
    db_path: Path = PROJECT_ROOT / "data" / "trading_bot.db"
    # PostgreSQL support for production: a valid SQLAlchemy URL, e.g.
    # postgresql+psycopg2://user:pass@host:5432/tsebot. Invalid values are
    # rejected and SQLite is used instead.
    database_url: str = ""

    # --- security ---
    security_master_key: str = ""
    admin_username: str = "admin"
    admin_initial_password: str = "ChangeMe!123"
    session_ttl_minutes: int = 120

    # --- broker ---
    broker_provider: str = "simulator"  # simulator | mofid | generic
    mofid_api_base_url: str = "https://api-mts.orbis.easytrader.ir"
    mofid_web_origin: str = "https://d.easytrader.ir"
    mofid_jwt: str = ""                 # Bearer JWT from an EasyTrader session
    mofid_jwt_file: str = ""            # or a file that holds it (data/mofid.jwt)
    mofid_api_key: str = ""             # legacy fields (unused by the MTS protocol)
    mofid_api_secret: str = ""
    mofid_username: str = ""            # used by the Playwright login helper
    mofid_password: str = ""
    mofid_allow_outside_window: bool = False   # 08:45-12:30 Tehran order window
    mofid_enforce_min_notional: bool = True    # 5,000,000 Rial TSE minimum
    mofid_market_data_enabled: bool = True     # live quotes via bv.emofid.com
    market_rate_limit_per_sec: float = 2.0
    broker_rate_limit_per_sec: float = 2.0  # conservative official-limit respecting value
    broker_timeout_sec: float = 10.0

    # --- network / fixed IP ---
    fixed_public_ip: str = ""
    network_check_url: str = "https://api.ipify.org"
    network_check_interval_sec: int = 60
    network_timeout_sec: float = 10.0
    api_response_warn_ms: int = 1500

    # --- trading safety limits ---
    max_total_investment: float = 500_000_000.0
    max_loss_limit: float = 10_000_000.0
    max_daily_orders: int = 100
    commission_buy_rate: float = 0.0015
    commission_sell_rate: float = 0.0015

    # --- engine ---
    order_poll_interval_sec: float = 2.0
    submit_retry_attempts: int = 3
    submit_retry_backoff_sec: float = 2.0

    # --- dashboard ---
    dashboard_poll_ms: int = 2000

    @classmethod
    def from_env(cls, env_file: Optional[Path] = None) -> "Settings":
        """Build a Settings instance from environment / .env file."""
        if load_dotenv is not None:
            # explicit path only if provided; otherwise default search upwards
            load_dotenv(env_file) if env_file else load_dotenv()

        def s(key: str, default: str = "") -> str:
            return os.environ.get(key, default)

        def i(key: str, default: int) -> int:
            try:
                return int(os.environ.get(key, default))
            except (TypeError, ValueError):
                return default

        def f(key: str, default: float) -> float:
            try:
                return float(os.environ.get(key, default))
            except (TypeError, ValueError):
                return default

        data_dir = PROJECT_ROOT / "data"
        database_url = _validate_database_url(s("DATABASE_URL"))
        settings = cls(
            app_env=s("APP_ENV", "development"),
            app_host=s("APP_HOST", "127.0.0.1"),
            app_port=i("APP_PORT", 5000),
            log_level=s("LOG_LEVEL", "INFO").upper(),
            log_dir=PROJECT_ROOT / s("LOG_DIR", "logs"),
            backup_dir=PROJECT_ROOT / s("BACKUP_DIR", "backups"),
            data_dir=data_dir,
            db_path=PROJECT_ROOT / s("DB_PATH", "data/trading_bot.db"),
            database_url=database_url,
            security_master_key=s("SECURITY_MASTER_KEY"),
            admin_username=s("ADMIN_USERNAME", "admin"),
            admin_initial_password=s("ADMIN_INITIAL_PASSWORD", "ChangeMe!123"),
            session_ttl_minutes=i("SESSION_TTL_MINUTES", 120),
            broker_provider=s("BROKER_PROVIDER", "simulator").lower(),
            mofid_api_base_url=s("MOFID_API_BASE_URL", "https://api-mts.orbis.easytrader.ir"),
            mofid_web_origin=s("MOFID_WEB_ORIGIN", "https://d.easytrader.ir"),
            mofid_jwt=s("MOFID_JWT"),
            mofid_jwt_file=s("MOFID_JWT_FILE"),
            mofid_api_key=s("MOFID_API_KEY"),
            mofid_api_secret=s("MOFID_API_SECRET"),
            mofid_username=s("MOFID_USERNAME"),
            mofid_password=s("MOFID_PASSWORD"),
            mofid_allow_outside_window=_get_bool(os.environ.get("MOFID_ALLOW_OUTSIDE_WINDOW"), False),
            mofid_enforce_min_notional=_get_bool(os.environ.get("MOFID_ENFORCE_MIN_NOTIONAL"), True),
            mofid_market_data_enabled=_get_bool(os.environ.get("MOFID_MARKET_DATA"), True),
            market_rate_limit_per_sec=f("MARKET_RATE_LIMIT_PER_SEC", 2.0),
            broker_rate_limit_per_sec=f("BROKER_RATE_LIMIT_PER_SEC", 2.0),
            broker_timeout_sec=f("BROKER_TIMEOUT_SEC", 10.0),
            fixed_public_ip=s("FIXED_PUBLIC_IP"),
            network_check_url=s("NETWORK_CHECK_URL", "https://api.ipify.org"),
            network_check_interval_sec=i("NETWORK_CHECK_INTERVAL_SEC", 60),
            network_timeout_sec=f("NETWORK_TIMEOUT_SEC", 10.0),
            api_response_warn_ms=i("API_RESPONSE_WARN_MS", 1500),
            max_total_investment=f("MAX_TOTAL_INVESTMENT", 500_000_000.0),
            max_loss_limit=f("MAX_LOSS_LIMIT", 10_000_000.0),
            max_daily_orders=i("MAX_DAILY_ORDERS", 100),
            commission_buy_rate=f("COMMISSION_BUY_RATE", 0.0015),
            commission_sell_rate=f("COMMISSION_SELL_RATE", 0.0015),
            order_poll_interval_sec=f("ORDER_POLL_INTERVAL_SEC", 2.0),
            submit_retry_attempts=i("SUBMIT_RETRY_ATTEMPTS", 3),
            submit_retry_backoff_sec=f("SUBMIT_RETRY_BACKOFF_SEC", 2.0),
            dashboard_poll_ms=i("DASHBOARD_POLL_MS", 2000),
        )
        return settings

    def ensure_directories(self) -> None:
        """Create runtime directories if missing."""
        for d in (self.log_dir, self.backup_dir, self.data_dir, self.db_path.parent):
            d.mkdir(parents=True, exist_ok=True)

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


def setup_logging(settings: Settings) -> logging.Logger:
    """Configure root logging: console + rotating file handler."""
    settings.ensure_directories()
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    root = logging.getLogger()
    root.setLevel(getattr(logging, settings.log_level, logging.INFO))
    root.handlers.clear()

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)

    from logging.handlers import RotatingFileHandler

    file_handler = RotatingFileHandler(
        settings.log_dir / "bot.log", maxBytes=5 * 1024 * 1024, backupCount=10, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    return logging.getLogger("main")
