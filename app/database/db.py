"""
app.database.db
===============
Persistence facade built on SQLAlchemy 2.x.

Backend selection
-----------------
* SQLite (default, WAL mode) - desktop / single-server use, zero setup.
* PostgreSQL  - production deployments; pass ``DATABASE_URL`` (env var or
  constructor argument), e.g. ``postgresql+psycopg2://user:pass@host:5432/tsebot``.

Design notes
------------
* Every public method opens a short-lived session and commits immediately
  (autocommit style). The workload is low-volume (orders / trades / audit
  rows), so per-call sessions beat a long-lived transaction orchestrator and
  are inherently thread-safe across the asyncio engine thread, Flask threads
  and WebSocket workers.
* All timestamps are stored ISO-8601 UTC to keep ordering unambiguous.
* ``query`` / ``query_one`` / ``execute`` accept plain SQL with ``?``
  placeholders; placeholders are translated to named binds so the same SQL
  runs on SQLite and PostgreSQL.
* Schema ownership lives in ``app.models`` (ORM models) with Alembic
  migrations in ``migrations/``. Table creation is idempotent so the app
  self-initializes on first run (spec: automatic database initialization).
"""
from __future__ import annotations

import json
import logging
import re as _re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import (
    AuditLog, Base, CapitalEvent, Credential, Meta, NetworkMetric, Notification,
    Order, SessionRecord, Stock, Trade, User,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2  # version tracked in the meta table; alembic manages DDL


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utcnow().isoformat(timespec="seconds")


def _row_to_dict(obj: Any) -> Dict[str, Any]:
    """ORM object -> plain dict with Decimal -> float normalisation."""
    d: Dict[str, Any] = {}
    for key in obj.__table__.columns.keys():
        val = getattr(obj, key)
        if isinstance(val, Decimal):
            val = float(val)
        d[key] = val
    return d


def _normalize_params(params: Iterable[Any]) -> List[Any]:
    out: List[Any] = []
    for p in tuple(params):
        if isinstance(p, Decimal):
            p = float(p)
        out.append(p)
    return out


class Database:
    """Persistence facade shared by every module (same API as v1)."""

    def __init__(self, db_path: str | Path | None = None, url: str | None = None):
        self._url = self._resolve_url(db_path, url)
        self._is_sqlite = self._url.startswith("sqlite")
        if self._is_sqlite:
            self.db_path: Path | None = Path(self._url.split("///")[-1])
            if self.db_path:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._engine: Engine = create_engine(
                self._url,
                future=True,
                pool_pre_ping=True,
                connect_args={"check_same_thread": False, "timeout": 30},
            )
            self._setup_sqlite_pragmas()
        else:
            self.db_path = None
            self._engine = create_engine(self._url, future=True, pool_pre_ping=True)

        self.Session = sessionmaker(bind=self._engine, expire_on_commit=False, future=True)
        self._lock = threading.RLock()  # serialises cross-statement operations (backup)
        self._init_schema()

    # ------------------------------------------------------------------ #
    # engine / schema setup
    # ------------------------------------------------------------------ #
    VALID_URL_PREFIXES = (
        "sqlite", "postgresql", "postgres", "mysql", "mariadb", "mssql", "oracle",
    )

    @classmethod
    def _resolve_url(cls, db_path: str | Path | None, url: str | None) -> str:
        import os
        if url:
            return url
        env_url = os.environ.get("DATABASE_URL", "").strip()
        if env_url and db_path is None:
            if cls._is_valid_sa_url(env_url):
                return env_url
            logger.warning("Ignoring DATABASE_URL - not a valid SQLAlchemy URL "
                           "(%s...); falling back to SQLite", env_url.split(":")[0])
        if db_path is None:
            db_path = Path(__file__).resolve().parents[2] / "data" / "trading_bot.db"
        return f"sqlite:///{Path(db_path)}"

    @staticmethod
    def _is_valid_sa_url(url: str) -> bool:
        if not url.lower().startswith(Database.VALID_URL_PREFIXES):
            return False
        try:
            from sqlalchemy.engine import make_url
            make_url(url)
            return True
        except Exception:
            return False

    def _setup_sqlite_pragmas(self) -> None:
        @event.listens_for(self._engine, "connect")
        def _on_connect(dbapi_conn, _record):  # pragma: no cover - driver hook
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.close()

    def _init_schema(self) -> None:
        """Idempotent initialization; production DDL is alembic-managed."""
        Base.metadata.create_all(self._engine)
        if self._is_sqlite:
            self._sqlite_autocolumns()
        version = self.get_meta("schema_version")
        if version is None:
            self.set_meta("schema_version", str(SCHEMA_VERSION))
        elif int(version) < SCHEMA_VERSION:
            logger.warning("DB schema migration from %s to %s "
                           "(run `alembic upgrade head` for production upgrades)",
                           version, SCHEMA_VERSION)
            self.set_meta("schema_version", str(SCHEMA_VERSION))

    def _sqlite_autocolumns(self) -> None:
        """Add recently-added columns to pre-existing SQLite databases so a
        desktop installation keeps working without manual migrations."""
        from sqlalchemy import text as _text
        expected = {"stocks": {"strategy": "VARCHAR(30) NOT NULL DEFAULT 'scheduled'"}}
        with self._engine.connect() as conn:
            for table, columns in expected.items():
                present = {row[1] for row in conn.execute(
                    _text(f"PRAGMA table_info({table})"))}
                for col, ddl in columns.items():
                    if col not in present:
                        conn.execute(_text(
                            f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))
                        logger.info("auto-migration: added %s.%s", table, col)
            conn.commit()

    # ------------------------------------------------------------------ #
    # raw SQL helpers (?-placeholder style, cross-dialect)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _translate(sql: str) -> tuple[str, List[str]]:
        """Convert '?' placeholders to SQLAlchemy named binds."""
        names: List[str] = []

        def _sub(_m) -> str:
            names.append(f"p{len(names)}")
            return f":{names[-1]}"

        return _re.sub(r"\?", _sub, sql), names

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        """Run a write statement; returns last inserted row id when available."""
        translated, names = self._translate(sql)
        values = _normalize_params(params)
        with self.Session() as session:
            result = session.execute(text(translated), dict(zip(names, values)))
            session.commit()
            try:
                return int(result.lastrowid or 0)
            except Exception:
                return 0

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
        translated, names = self._translate(sql)
        values = _normalize_params(params)
        with self.Session() as session:
            result = session.execute(text(translated), dict(zip(names, values)))
            cols = list(result.keys())
            rows: List[Dict[str, Any]] = []
            for row in result.fetchall():
                d = {}
                for col, val in zip(cols, row):
                    if isinstance(val, Decimal):
                        val = float(val)
                    d[col] = val
                rows.append(d)
            return rows

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        self._engine.dispose()

    # ------------------------------------------------------------------ #
    # upsert helper (SQLite & PostgreSQL share ON CONFLICT syntax via SA)
    # ------------------------------------------------------------------ #
    def _upsert(self, model: type, conflict_cols: List[str], values: Dict[str, Any]) -> None:
        if self._is_sqlite:
            from sqlalchemy.dialects.sqlite import insert as upsert_insert
        else:
            from sqlalchemy.dialects.postgresql import insert as upsert_insert
        stmt = upsert_insert(model).values(**values)
        update_cols = {k: stmt.excluded[k] for k in values if k not in conflict_cols}
        stmt = stmt.on_conflict_do_update(index_elements=conflict_cols, set_=update_cols)
        with self.Session() as session:
            session.execute(stmt)
            session.commit()

    # ------------------------------------------------------------------ #
    # meta / settings
    # ------------------------------------------------------------------ #
    def get_meta(self, key: str) -> Optional[str]:
        with self.Session() as session:
            obj = session.get(Meta, key)
            return obj.value if obj else None

    _get_meta = get_meta  # internal alias

    def set_meta(self, key: str, value: str) -> None:
        self._upsert(Meta, ["key"], {"key": key, "value": value})

    _set_meta = set_meta

    # ------------------------------------------------------------------ #
    # users / sessions
    # ------------------------------------------------------------------ #
    def get_user(self, username: str) -> Optional[Dict[str, Any]]:
        with self.Session() as session:
            obj = session.query(User).filter(User.username == username).first()
            return _row_to_dict(obj) if obj else None

    def create_user(self, username: str, password_hash: str, role: str) -> int:
        with self.Session() as session:
            user = User(username=username, password_hash=password_hash,
                        role=role, created_at=iso_now())
            session.add(user)
            session.commit()
            return user.id

    def update_user_password(self, username: str, password_hash: str) -> None:
        with self.Session() as session:
            session.query(User).filter(User.username == username).update(
                {"password_hash": password_hash})
            session.commit()

    def touch_login(self, username: str) -> None:
        with self.Session() as session:
            session.query(User).filter(User.username == username).update(
                {"last_login": iso_now()})
            session.commit()

    def save_session(self, token: str, user_id: int, role: str,
                     ttl_minutes: int, ip: str = "") -> None:
        expires = (utcnow() + timedelta(minutes=ttl_minutes)).isoformat(timespec="seconds")
        self._upsert(
            SessionRecord, ["token"],
            {"token": token, "user_id": user_id, "role": role,
             "created_at": iso_now(), "expires_at": expires, "ip": ip},
        )

    def get_session(self, token: str) -> Optional[Dict[str, Any]]:
        with self.Session() as session:
            obj = session.get(SessionRecord, token)
            if not obj:
                return None
            if datetime.fromisoformat(obj.expires_at) < utcnow():
                session.delete(obj)
                session.commit()
                return None
            return _row_to_dict(obj)

    def delete_session(self, token: str) -> None:
        with self.Session() as session:
            obj = session.get(SessionRecord, token)
            if obj:
                session.delete(obj)
                session.commit()

    # ------------------------------------------------------------------ #
    # encrypted credentials
    # ------------------------------------------------------------------ #
    def save_credential(self, name: str, encrypted_value: str) -> None:
        self._upsert(Credential, ["name"],
                     {"name": name, "encrypted_value": encrypted_value,
                      "updated_at": iso_now()})

    def get_credential(self, name: str) -> Optional[str]:
        with self.Session() as session:
            obj = session.query(Credential).filter(Credential.name == name).first()
            return obj.encrypted_value if obj else None

    # ------------------------------------------------------------------ #
    # stocks configuration
    # ------------------------------------------------------------------ #
    STOCK_FIELDS = (
        "symbol", "enabled", "target_quantity", "order_price", "allocated_amount",
        "execution_time", "max_modifications", "min_price", "max_price",
        "priority", "status", "strategy",
    )

    def list_stocks(self) -> List[Dict[str, Any]]:
        with self.Session() as session:
            objs = (session.query(Stock)
                    .order_by(Stock.priority.desc(), Stock.symbol).all())
            return [_row_to_dict(o) for o in objs]

    def get_stock(self, stock_id: int) -> Optional[Dict[str, Any]]:
        with self.Session() as session:
            obj = session.get(Stock, stock_id)
            return _row_to_dict(obj) if obj else None

    def get_stock_by_symbol(self, symbol: str) -> Optional[Dict[str, Any]]:
        with self.Session() as session:
            obj = session.query(Stock).filter(Stock.symbol == symbol).first()
            return _row_to_dict(obj) if obj else None

    def add_stock(self, data: Dict[str, Any]) -> int:
        with self.Session() as session:
            fields = {k: data[k] for k in self.STOCK_FIELDS if k in data}
            stock = Stock(**fields, created_at=iso_now(), updated_at=iso_now())
            session.add(stock)
            session.commit()
            return stock.id

    def update_stock(self, stock_id: int, data: Dict[str, Any]) -> None:
        cols = {k: data[k] for k in self.STOCK_FIELDS if k in data}
        if not cols:
            return
        with self.Session() as session:
            session.query(Stock).filter(Stock.id == stock_id).update(
                {**cols, "updated_at": iso_now()})
            session.commit()

    def delete_stock(self, stock_id: int) -> None:
        with self.Session() as session:
            obj = session.get(Stock, stock_id)
            if obj:
                session.delete(obj)
                session.commit()

    def set_stock_status(self, stock_id: int, status: str) -> None:
        with self.Session() as session:
            session.query(Stock).filter(Stock.id == stock_id).update(
                {"status": status, "updated_at": iso_now()})
            session.commit()

    # ------------------------------------------------------------------ #
    # orders / trades
    # ------------------------------------------------------------------ #
    def insert_order(self, order: Dict[str, Any]) -> int:
        with self.Session() as session:
            obj = Order(
                stock_id=order.get("stock_id"), symbol=order["symbol"],
                side=order["side"], order_type=order.get("order_type", "limit"),
                price=order["price"], quantity=order["quantity"],
                filled_quantity=order.get("filled_quantity", 0),
                avg_fill_price=order.get("avg_fill_price"),
                status=order.get("status", "pending"),
                broker_order_id=order.get("broker_order_id"),
                error=order.get("error"), api_response_ms=order.get("api_response_ms"),
                mode=order.get("mode", "simulation"),
                created_at=iso_now(), updated_at=iso_now(),
            )
            session.add(obj)
            session.commit()
            return obj.id

    def update_order(self, order_id: int, data: Dict[str, Any]) -> None:
        allowed = (
            "filled_quantity", "avg_fill_price", "status", "broker_order_id",
            "error", "api_response_ms", "price", "quantity",
        )
        cols = {k: data[k] for k in allowed if k in data}
        if not cols:
            return
        with self.Session() as session:
            session.query(Order).filter(Order.id == order_id).update(
                {**cols, "updated_at": iso_now()})
            session.commit()

    def get_order(self, order_id: int) -> Optional[Dict[str, Any]]:
        with self.Session() as session:
            obj = session.get(Order, order_id)
            return _row_to_dict(obj) if obj else None

    def list_orders(self, status: Optional[str] = None, symbol: Optional[str] = None,
                    limit: int = 500) -> List[Dict[str, Any]]:
        with self.Session() as session:
            q = session.query(Order)
            if status:
                q = q.filter(Order.status == status)
            if symbol:
                q = q.filter(Order.symbol == symbol)
            objs = q.order_by(Order.id.desc()).limit(limit).all()
            return [_row_to_dict(o) for o in objs]

    def open_orders(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        """Orders in any active (non-terminal) state."""
        active = ("pending", "submitted", "partial", "modifying")
        with self.Session() as session:
            q = session.query(Order).filter(Order.status.in_(active))
            if symbol:
                q = q.filter(Order.symbol == symbol)
            objs = q.order_by(Order.id.desc()).all()
            return [_row_to_dict(o) for o in objs]

    def add_trade(self, order_id: int, symbol: str, side: str, price: float,
                  quantity: int, fee: float) -> int:
        with self.Session() as session:
            obj = Trade(order_id=order_id, symbol=symbol, side=side, price=price,
                        quantity=quantity, fee=fee, executed_at=iso_now())
            session.add(obj)
            session.commit()
            return obj.id

    def list_trades(self, limit: int = 1000) -> List[Dict[str, Any]]:
        with self.Session() as session:
            objs = session.query(Trade).order_by(Trade.id.desc()).limit(limit).all()
            return [_row_to_dict(o) for o in objs]

    # ------------------------------------------------------------------ #
    # capital events
    # ------------------------------------------------------------------ #
    def add_capital_event(self, event_type: str, amount: float, description: str = "") -> None:
        with self.Session() as session:
            session.add(CapitalEvent(type=event_type, amount=amount,
                                     description=description, created_at=iso_now()))
            session.commit()

    def list_capital_events(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self.Session() as session:
            objs = (session.query(CapitalEvent)
                    .order_by(CapitalEvent.id.desc()).limit(limit).all())
            return [_row_to_dict(o) for o in objs]

    # ------------------------------------------------------------------ #
    # audit
    # ------------------------------------------------------------------ #
    def add_audit(self, username: str, action: str, details: str = "", ip: str = "") -> None:
        payload = (json.dumps(details, ensure_ascii=False)
                   if not isinstance(details, str) else details)
        with self.Session() as session:
            session.add(AuditLog(username=username, action=action, details=payload,
                                 ip=ip, created_at=iso_now()))
            session.commit()

    def list_audit(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self.Session() as session:
            objs = session.query(AuditLog).order_by(AuditLog.id.desc()).limit(limit).all()
            return [_row_to_dict(o) for o in objs]

    # ------------------------------------------------------------------ #
    # notifications (dashboard notification center)
    # ------------------------------------------------------------------ #
    def add_notification(self, level: str, title: str, message: str = "",
                         source: str = "system") -> int:
        with self.Session() as session:
            obj = Notification(level=level, title=title, message=message,
                               source=source, read=0, created_at=iso_now())
            session.add(obj)
            session.commit()
            return obj.id

    def list_notifications(self, limit: int = 50, unread_only: bool = False) -> List[Dict[str, Any]]:
        with self.Session() as session:
            q = session.query(Notification)
            if unread_only:
                q = q.filter(Notification.read == 0)
            objs = q.order_by(Notification.id.desc()).limit(limit).all()
            return [_row_to_dict(o) for o in objs]

    def unread_notification_count(self) -> int:
        with self.Session() as session:
            return int(session.query(Notification)
                       .filter(Notification.read == 0).count())

    def mark_notifications_read(self, ids: List[int] | None = None) -> None:
        with self.Session() as session:
            q = session.query(Notification).filter(Notification.read == 0)
            if ids:
                q = q.filter(Notification.id.in_(ids))
            q.update({"read": 1}, synchronize_session=False)
            session.commit()

    # ------------------------------------------------------------------ #
    # network metrics
    # ------------------------------------------------------------------ #
    def add_network_metric(self, metric: str, value: str, ok: bool = True) -> None:
        with self.Session() as session:
            session.add(NetworkMetric(metric=metric, value=value,
                                      ok=1 if ok else 0, recorded_at=iso_now()))
            session.commit()

    def latest_network_metric(self, metric: str) -> Optional[Dict[str, Any]]:
        with self.Session() as session:
            obj = (session.query(NetworkMetric)
                   .filter(NetworkMetric.metric == metric)
                   .order_by(NetworkMetric.id.desc()).first())
            return _row_to_dict(obj) if obj else None

    # ------------------------------------------------------------------ #
    # maintenance
    # ------------------------------------------------------------------ #
    def backup_to(self, dest_path: str | Path) -> Path:
        """Consistent online backup. SQLite uses the backup API; PostgreSQL
        deployments should schedule ``pg_dump`` (see INSTALL.md)."""
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not self._is_sqlite:
            raise NotImplementedError(
                "database backup_to() is SQLite-only; use pg_dump for PostgreSQL: "
                "pg_dump \"$DATABASE_URL\" > backup.sql")
        with self._lock:
            src = sqlite3.connect(str(self.db_path))
            dst = sqlite3.connect(str(dest))
            with dst:
                src.backup(dst)
            dst.close()
            src.close()
        logger.info("Database backed up to %s", dest)
        return dest

    def purge_old_sessions(self) -> None:
        with self.Session() as session:
            session.query(SessionRecord).filter(
                SessionRecord.expires_at < iso_now()).delete()
            session.commit()
