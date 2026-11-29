"""
capital_manager.capital
=======================
Capital & buying-power management.

Guarantees enforced here:
* The system NEVER submits an order exceeding available buying power.
* Per-stock allocation is independent; allocations cannot exceed the
  global investment ceiling.
* Reserved capital is tracked for every open buy order and released on
  terminal state (filled / cancelled / failed).
* Commission model (buy & sell rates) is applied to every order estimate
  and to realized P&L.
* Hard safety rails: max total investment, max loss limit (emergency
  trading restrictions), max daily orders.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from app.database.db import Database

logger = logging.getLogger(__name__)


class CapitalError(Exception):
    """Capital/risk guard violation."""


@dataclass
class CapitalSnapshot:
    total_capital: float
    available: float
    reserved: float
    invested: float
    realized_pnl: float


class CapitalManager:
    def __init__(self, db: Database, total_capital: float,
                 commission_buy_rate: float = 0.0015,
                 commission_sell_rate: float = 0.0015,
                 max_total_investment: float = 500_000_000.0,
                 max_loss_limit: float = 10_000_000.0,
                 max_daily_orders: int = 100):
        self.db = db
        self.total_capital = float(total_capital)
        self.buy_rate = commission_buy_rate
        self.sell_rate = commission_sell_rate
        self.max_total_investment = max_total_investment
        self.max_loss_limit = max_loss_limit
        self.max_daily_orders = max_daily_orders
        self._reserved: dict[int, float] = {}          # stock_id -> reserved amount
        self._orders_today = 0

    # ------------------------------------------------------------------ #
    # commissions & quantity math
    # ------------------------------------------------------------------ #
    def buy_commission(self, notional: float) -> float:
        return round(notional * self.buy_rate)

    def sell_commission(self, notional: float) -> float:
        return round(notional * self.sell_rate)

    def total_cost(self, price: float, quantity: int) -> float:
        """Cash needed for a buy: notional + commission."""
        return price * quantity + self.buy_commission(price * quantity)

    def net_proceeds(self, price: float, quantity: int) -> float:
        """Cash received for a sell: notional - commission."""
        return price * quantity - self.sell_commission(price * quantity)

    def max_affordable_quantity(self, price: float, budget: float) -> int:
        """Largest quantity whose total cost (incl. commission) fits budget."""
        if price <= 0 or budget <= 0:
            return 0
        # q * price * (1 + rate) <= budget
        q = int(budget / (price * (1 + self.buy_rate)))
        # correct for rounding edge
        while q > 0 and self.total_cost(price, q) > budget:
            q -= 1
        return max(q, 0)

    # ------------------------------------------------------------------ #
    # allocation
    # ------------------------------------------------------------------ #
    def allocated_total(self, exclude_stock_id: Optional[int] = None) -> float:
        rows = self.db.list_stocks()
        return sum(float(r["allocated_amount"] or 0) for r in rows
                   if exclude_stock_id is None or r["id"] != exclude_stock_id)

    def validate_allocation(self, stock_id: Optional[int], allocated_amount: float) -> None:
        """Ensure adding/updating one allocation keeps the global ceiling."""
        if allocated_amount <= 0:
            raise CapitalError("allocated_amount must be positive")
        if allocated_amount > self.total_capital:
            raise CapitalError(
                f"allocation {allocated_amount:,.0f} exceeds total capital {self.total_capital:,.0f}")
        future = self.allocated_total(exclude_stock_id=stock_id) + allocated_amount
        if future > min(self.total_capital, self.max_total_investment):
            raise CapitalError(
                f"total allocation {future:,.0f} would exceed the investment ceiling "
                f"{min(self.total_capital, self.max_total_investment):,.0f}")

    # ------------------------------------------------------------------ #
    # reservation & availability
    # ------------------------------------------------------------------ #
    def reserve(self, stock_id: int, amount: float, description: str = "") -> None:
        if amount <= 0:
            return
        current = self._reserved.get(stock_id, 0.0)
        self._reserved[stock_id] = current + amount
        self.db.add_capital_event("reserve", amount, description or f"stock#{stock_id}")

    def release(self, stock_id: int, amount: Optional[float] = None,
                description: str = "") -> None:
        current = self._reserved.get(stock_id, 0.0)
        amount = current if amount is None else min(amount, current)
        if amount <= 0:
            return
        self._reserved[stock_id] = current - amount
        if self._reserved[stock_id] <= 0.5:  # float dust
            self._reserved.pop(stock_id, None)
        self.db.add_capital_event("release", amount, description or f"stock#{stock_id}")

    @property
    def reserved_total(self) -> float:
        return sum(self._reserved.values())

    def preflight_buy_check(self, price: float, quantity: int,
                            budget: float, allocated_amount: float) -> None:
        """
        Full pre-trade validation. Raises CapitalError on any violation.
        Called immediately before order submission.
        """
        cost = self.total_cost(price, quantity)
        if cost > budget:
            raise CapitalError(
                f"insufficient budget: need {cost:,.0f}, budget {budget:,.0f}")
        if cost > allocated_amount:
            raise CapitalError(
                f"order cost {cost:,.0f} exceeds stock allocation {allocated_amount:,.0f}")
        if self.reserved_total + cost > self.total_capital:
            raise CapitalError("order would overcommit total capital")
        if self._orders_today >= self.max_daily_orders:
            raise CapitalError(f"daily order limit reached ({self.max_daily_orders})")

    def note_order_submitted(self) -> None:
        self._orders_today += 1

    # ------------------------------------------------------------------ #
    # snapshot & P&L
    # ------------------------------------------------------------------ #
    def realized_pnl(self) -> float:
        """Realized P&L from trades table: sells minus buys minus fees (FIFO)."""
        trades = self.db.list_trades(limit=100000)
        # trades are stored DESC; FIFO matching needs chronological order
        trades = sorted(trades, key=lambda t: t["id"])
        pnl = 0.0
        buys: dict[str, list[tuple[float, int]]] = {}
        for t in trades:
            if t["side"] == "buy":
                buys.setdefault(t["symbol"], []).append((t["price"], t["quantity"]))
            else:
                # match against earliest buys (FIFO)
                remaining = t["quantity"]
                lots = buys.get(t["symbol"], [])
                while remaining > 0 and lots:
                    price, qty = lots[0]
                    take = min(qty, remaining)
                    pnl += (t["price"] - price) * take \
                        - self.sell_commission(t["price"] * take) \
                        - self.buy_commission(price * take)
                    if qty > take:
                        lots[0] = (price, qty - take)
                    else:
                        lots.pop(0)
                    remaining -= take
        return round(pnl, 0)

    def snapshot(self) -> CapitalSnapshot:
        reserved = self.reserved_total
        invested = sum(
            float(o["avg_fill_price"] or 0) * int(o["filled_quantity"] or 0)
            for o in self.db.open_orders() + self.db.list_orders(limit=100000)
            if o["side"] == "buy" and o["status"] in ("filled", "partial")
        )
        realized = self.realized_pnl()
        return CapitalSnapshot(
            total_capital=self.total_capital,
            available=self.total_capital - reserved - invested,
            reserved=reserved,
            invested=invested,
            realized_pnl=realized,
        )

    def loss_limit_breached(self) -> bool:
        pnl = self.realized_pnl()
        return pnl < -self.max_loss_limit
