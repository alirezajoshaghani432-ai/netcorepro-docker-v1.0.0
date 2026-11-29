"""
app.models
==========
SQLAlchemy 2.x ORM models - single source of truth for the database schema.

The same models power SQLite (desktop/default) and PostgreSQL (production
server). All timestamps are stored as ISO-8601 UTC strings so ordering and
export behaviour stay identical between both engines.

Tables
------
meta, users, sessions, credentials, stocks, orders, trades,
capital_events, audit_log, network_metrics, notifications
"""
from __future__ import annotations

from sqlalchemy import (
    Boolean, ForeignKey, Index, Integer, Numeric, String, Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base shared by every model."""


class Meta(Base):
    """Key/value store for runtime flags (schema version, bot state, ...)."""
    __tablename__ = "meta"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")


class User(Base):
    """Dashboard user with role-based access control."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    last_login: Mapped[str | None] = mapped_column(String(40))


class SessionRecord(Base):
    """Server-side session token (HttpOnly cookie holds the token only)."""
    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str] = mapped_column(String(40), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (Index("idx_sessions_expires", "expires_at"),)


class Credential(Base):
    """Fernet-encrypted broker credential blobs."""
    __tablename__ = "credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class Stock(Base):
    """Per-symbol trading configuration (independent per requirement #3)."""
    __tablename__ = "stocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    target_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    order_price: Mapped[float] = mapped_column(Numeric(20, 2), nullable=False)
    allocated_amount: Mapped[float] = mapped_column(Numeric(20, 2), nullable=False)
    execution_time: Mapped[str] = mapped_column(String(20), nullable=False, default="08:45:00")
    max_modifications: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    min_price: Mapped[float | None] = mapped_column(Numeric(20, 2))
    max_price: Mapped[float | None] = mapped_column(Numeric(20, 2))
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="idle")
    strategy: Mapped[str] = mapped_column(String(30), nullable=False, default="scheduled")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class Order(Base):
    """Order lifecycle record with complete audit fields."""
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("stocks.id", ondelete="SET NULL"))
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)
    order_type: Mapped[str] = mapped_column(String(10), nullable=False, default="limit")
    price: Mapped[float] = mapped_column(Numeric(20, 2), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    filled_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_fill_price: Mapped[float | None] = mapped_column(Numeric(20, 2))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    broker_order_id: Mapped[str | None] = mapped_column(String(128))
    error: Mapped[str | None] = mapped_column(Text)
    api_response_ms: Mapped[int | None] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="simulation")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        Index("idx_orders_symbol", "symbol"),
        Index("idx_orders_status", "status"),
    )


class Trade(Base):
    """Executed fill (partial or full) recorded from broker callbacks."""
    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)
    price: Mapped[float] = mapped_column(Numeric(20, 2), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    fee: Mapped[float] = mapped_column(Numeric(20, 2), nullable=False, default=0)
    executed_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (Index("idx_trades_symbol", "symbol"),)


class CapitalEvent(Base):
    """Reserve / release / fee / buy / sell ledger entries."""
    __tablename__ = "capital_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(20, 2), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class AuditLog(Base):
    """Security audit trail (who did what, when, from where)."""
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    details: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (Index("idx_audit_created", "created_at"),)


class NetworkMetric(Base):
    """Latency / IP / connectivity samples from the network monitor."""
    __tablename__ = "network_metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    metric: Mapped[str] = mapped_column(String(50), nullable=False)
    value: Mapped[str | None] = mapped_column(Text)
    ok: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    recorded_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (Index("idx_network_metric", "metric"),)


class Notification(Base):
    """Dashboard notification center entries (WebSocket broadcast + DB)."""
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    level: Mapped[str] = mapped_column(String(20), nullable=False, default="info")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(64))
    read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


__all__ = [
    "Base", "Meta", "User", "SessionRecord", "Credential", "Stock", "Order",
    "Trade", "CapitalEvent", "AuditLog", "NetworkMetric", "Notification",
]
