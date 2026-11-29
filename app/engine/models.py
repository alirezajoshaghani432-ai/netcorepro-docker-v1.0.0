"""
order_manager.models
====================
Order domain model & lifecycle states.

Lifecycle (buy side):
    pending -> submitted -> partial -> filled
                 |            |
                 +-> failed   +-> cancelled / modifying -> submitted ...
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from app.strategies import STRATEGY_NAMES

logger = logging.getLogger(__name__)


class OrderStatus(str, Enum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    PARTIAL = "partial"
    FILLED = "filled"
    FAILED = "failed"
    CANCELLED = "cancelled"
    MODIFYING = "modifying"
    REJECTED = "rejected"

    @property
    def is_terminal(self) -> bool:
        return self in (OrderStatus.FILLED, OrderStatus.FAILED,
                        OrderStatus.CANCELLED, OrderStatus.REJECTED)

    @property
    def is_open(self) -> bool:
        return self in (OrderStatus.PENDING, OrderStatus.SUBMITTED,
                        OrderStatus.PARTIAL, OrderStatus.MODIFYING)


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class ExecutionMode(str, Enum):
    SIMULATION = "simulation"
    LIVE = "live"


@dataclass
class Order:
    """Domain order mirrored in the DB `orders` table."""
    symbol: str
    side: OrderSide
    price: float
    quantity: int
    order_type: str = "limit"
    stock_id: Optional[int] = None
    id: Optional[int] = None
    filled_quantity: int = 0
    avg_fill_price: Optional[float] = None
    status: OrderStatus = OrderStatus.PENDING
    broker_order_id: Optional[str] = None
    error: Optional[str] = None
    api_response_ms: Optional[int] = None
    mode: ExecutionMode = ExecutionMode.SIMULATION
    modification_count: int = field(default=0, repr=False)

    @property
    def remaining_quantity(self) -> int:
        return max(self.quantity - self.filled_quantity, 0)

    @property
    def notional(self) -> float:
        return self.price * self.quantity

    @property
    def executed_notional(self) -> float:
        return (self.avg_fill_price or 0.0) * self.filled_quantity

    @property
    def progress_pct(self) -> float:
        return (self.filled_quantity / self.quantity * 100.0) if self.quantity else 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "stock_id": self.stock_id,
            "symbol": self.symbol,
            "side": self.side.value,
            "order_type": self.order_type,
            "price": self.price,
            "quantity": self.quantity,
            "filled_quantity": self.filled_quantity,
            "remaining_quantity": self.remaining_quantity,
            "avg_fill_price": self.avg_fill_price,
            "status": self.status.value,
            "broker_order_id": self.broker_order_id,
            "error": self.error,
            "api_response_ms": self.api_response_ms,
            "mode": self.mode.value,
            "progress_pct": round(self.progress_pct, 1),
        }

    @classmethod
    def from_db_row(cls, row: dict) -> "Order":
        return cls(
            id=row["id"],
            stock_id=row.get("stock_id"),
            symbol=row["symbol"],
            side=OrderSide(row["side"]),
            price=row["price"],
            quantity=int(row["quantity"]),
            order_type=row.get("order_type", "limit"),
            filled_quantity=int(row.get("filled_quantity") or 0),
            avg_fill_price=row.get("avg_fill_price"),
            status=OrderStatus(row["status"]),
            broker_order_id=row.get("broker_order_id"),
            error=row.get("error"),
            api_response_ms=row.get("api_response_ms"),
            mode=ExecutionMode(row.get("mode", "simulation")),
        )


def validate_stock_config(cfg: dict) -> list[str]:
    """Validate a stock configuration dict; returns list of problems."""
    problems: list[str] = []
    symbol = (cfg.get("symbol") or "").strip()
    if not symbol:
        problems.append("نماد نمی‌تواند خالی باشد (symbol required)")
    qty = cfg.get("target_quantity")
    try:
        if int(qty) <= 0:
            problems.append("تعداد هدف باید مثبت باشد (target_quantity > 0)")
    except (TypeError, ValueError):
        problems.append("تعداد هدف نامعتبر است (invalid target_quantity)")
    price = cfg.get("order_price")
    try:
        if float(price) <= 0:
            problems.append("قیمت سفارش باید مثبت باشد (order_price > 0)")
    except (TypeError, ValueError):
        problems.append("قیمت سفارش نامعتبر است (invalid order_price)")
    allocated = cfg.get("allocated_amount")
    try:
        if float(allocated) <= 0:
            problems.append("سرمایه تخصیص‌یافته باید مثبت باشد (allocated_amount > 0)")
    except (TypeError, ValueError):
        problems.append("سرمایه تخصیص‌یافته نامعتبر است (invalid allocated_amount)")
    t = cfg.get("execution_time") or ""
    parts = t.split(":")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        problems.append("زمان اجرا باید HH:MM:SS باشد (execution_time format)")
    else:
        h, m, s = (int(p) for p in parts)
        if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 60):
            problems.append("زمان اجرا خارج از محدوده است (execution_time out of range)")
    min_p, max_p = cfg.get("min_price"), cfg.get("max_price")
    if min_p is not None and max_p is not None and min_p and max_p and float(min_p) > float(max_p):
        problems.append("حداقل قیمت بزرگ‌تر از حداکثر است (min_price > max_price)")
    strategy = (cfg.get("strategy") or "scheduled").strip().lower()
    if strategy not in STRATEGY_NAMES:
        problems.append(f"استراتژی نامعتبر است (valid: {', '.join(STRATEGY_NAMES)})")
    return problems
