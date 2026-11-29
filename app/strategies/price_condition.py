"""
app.strategies.price_condition
==============================
Price-conditioned scheduled execution.

The symbol fires at its scheduled time **only if** the live reference price
satisfies the configured band:

* ``min_price`` / ``max_price`` from the stock configuration; when neither is
  set the order fires unconditionally at the scheduled time.

The reference price comes from an async ``price_provider`` callable injected
at construction time (``build_strategy`` wires it to the broker adapter when
the adapter exposes prices - the simulator does). If no price source is
available the strategy degrades to plain scheduled behavior and logs one
warning; it never invents prices.
"""
from __future__ import annotations

import logging
from typing import Awaitable, Callable, Optional

from app.strategies.base import Strategy
from app.strategies.scheduled import ScheduledStrategy

logger = logging.getLogger(__name__)


class PriceConditionStrategy(Strategy):
    name = "price_condition"

    def __init__(self, price_provider: Optional[Callable[[str], Awaitable[float]]] = None):
        self.price_provider = price_provider
        self._scheduled = ScheduledStrategy()
        self._warned_no_provider = False

    def mark_fired(self, symbol: str) -> None:
        self._scheduled.mark_fired(symbol)

    def reset_day_marks(self) -> None:
        self._scheduled.reset_day_marks()

    def seconds_until_next_day_fire(self, execution_time: str) -> float:
        return self._scheduled.seconds_until_next_day_fire(execution_time)

    async def _current_price(self, symbol: str) -> Optional[float]:
        if self.price_provider is None:
            if not self._warned_no_provider:
                logger.warning(
                    "price_condition strategy has no price provider for %s - "
                    "falling back to plain scheduled execution", symbol)
                self._warned_no_provider = True
            return None
        try:
            price = await self.price_provider(symbol)
            return float(price) if price else None
        except Exception as exc:  # provider failure must never crash the engine
            logger.warning("price provider failed for %s: %s", symbol, exc)
            return None

    async def next_submission_delay(self, stock_cfg: dict,
                                    now_epoch: float) -> Optional[float]:
        base_delay = await self._scheduled.next_submission_delay(stock_cfg, now_epoch)
        if base_delay is None or base_delay > 0:
            return base_delay  # not yet time / not scheduled

        price = await self._current_price(stock_cfg["symbol"])
        if price is None:
            return 0.0  # no reference price: behave like scheduled

        min_price = stock_cfg.get("min_price")
        max_price = stock_cfg.get("max_price")
        if min_price and price < float(min_price):
            logger.info("price condition blocked %s: %.0f < %.0f (waiting)",
                        stock_cfg["symbol"], price, float(min_price))
            return None
        if max_price and price > float(max_price):
            logger.info("price condition blocked %s: %.0f > %.0f (waiting)",
                        stock_cfg["symbol"], price, float(max_price))
            return None
        return 0.0
