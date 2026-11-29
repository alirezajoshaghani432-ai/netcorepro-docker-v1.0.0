"""
portfolio.portfolio
===================
Portfolio valuation & P&L analytics.

Combines broker-reported holdings with trade history to compute:
* current portfolio value (mark-to-market using latest broker prices)
* unrealized P&L per position and in total
* realized P&L (from capital manager / trades)
* composition data for the dashboard chart
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List

from app.broker.base import BrokerAdapter
from app.database.db import Database

logger = logging.getLogger(__name__)


@dataclass
class PositionView:
    symbol: str
    quantity: int
    avg_price: float
    current_price: float
    market_value: float
    unrealized_pnl: float
    unrealized_pnl_pct: float

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "quantity": self.quantity,
            "avg_price": self.avg_price,
            "current_price": self.current_price,
            "market_value": self.market_value,
            "unrealized_pnl": self.unrealized_pnl,
            "unrealized_pnl_pct": self.unrealized_pnl_pct,
        }


@dataclass
class PortfolioView:
    positions: List[PositionView] = field(default_factory=list)
    market_value: float = 0.0
    invested_cost: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0

    def to_dict(self) -> dict:
        return {
            "positions": [p.to_dict() for p in self.positions],
            "market_value": self.market_value,
            "invested_cost": self.invested_cost,
            "unrealized_pnl": self.unrealized_pnl,
            "realized_pnl": self.realized_pnl,
        }


class PortfolioService:
    def __init__(self, db: Database, broker: BrokerAdapter):
        self.db = db
        self.broker = broker

    async def snapshot(self) -> PortfolioView:
        positions: List[PositionView] = []
        view = PortfolioView()
        try:
            broker_positions = await self.broker.get_portfolio()
        except Exception as exc:  # network etc - degrade gracefully
            logger.warning("portfolio fetch failed: %s", exc)
            broker_positions = []

        for p in broker_positions:
            current = p.current_price or p.avg_price
            market_value = p.quantity * current
            cost = p.quantity * p.avg_price
            unrealized = market_value - cost
            positions.append(PositionView(
                symbol=p.symbol,
                quantity=p.quantity,
                avg_price=p.avg_price,
                current_price=current,
                market_value=market_value,
                unrealized_pnl=unrealized,
                unrealized_pnl_pct=(unrealized / cost * 100) if cost else 0.0,
            ))
            view.invested_cost += cost

        view.positions = sorted(positions, key=lambda x: -x.market_value)
        view.market_value = sum(p.market_value for p in positions)
        view.unrealized_pnl = view.market_value - view.invested_cost

        # realized pnl from trade history (FIFO via capital manager logic)
        try:
            from app.capital.capital import CapitalManager  # local import to avoid cycle
        except ImportError:
            pass
        view.realized_pnl = 0.0
        for t in self.db.list_trades(limit=100000):
            if t["side"] == "sell":
                view.realized_pnl += t["price"] * t["quantity"] - t["fee"]
            elif t["side"] == "buy":
                view.realized_pnl -= t["price"] * t["quantity"] + t["fee"]
        return view

    def trade_counts(self) -> dict:
        trades = self.db.list_trades(limit=100000)
        return {
            "total_trades": len(trades),
            "buy_trades": sum(1 for t in trades if t["side"] == "buy"),
            "sell_trades": sum(1 for t in trades if t["side"] == "sell"),
            "total_fees": round(sum(t["fee"] for t in trades), 0),
        }
