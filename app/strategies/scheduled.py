"""
strategies.scheduled
====================
Scheduled submission strategy.

Each stock carries its own `execution_time` (HH:MM:SS local server time).
The strategy returns the delay until that moment; after firing, the engine
marks the stock as submitted for today and will not re-fire until the next
day (duplicate submission prevention at schedule level).

TSE context: official opening auction starts at 08:45 Tehran time. The user
configures the exact submission second per symbol; no schedule guesswork.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Optional

from app.strategies.base import Strategy, parse_hhmmss

logger = logging.getLogger(__name__)


class ScheduledStrategy(Strategy):
    name = "scheduled"

    def __init__(self):
        # symbol -> last fired date (local) ; prevents double firing per day
        self._last_fired: dict[str, str] = {}

    def mark_fired(self, symbol: str) -> None:
        self._last_fired[symbol] = datetime.now().strftime("%Y-%m-%d")

    def reset_day_marks(self) -> None:
        self._last_fired.clear()

    async def next_submission_delay(self, stock_cfg: dict, now_epoch: float) -> Optional[float]:
        if not stock_cfg.get("enabled"):
            return None
        status = stock_cfg.get("status", "idle")
        if status not in ("idle", "scheduled"):
            # already running/done/failed today - engine decides on re-arm
            return None
        symbol = stock_cfg["symbol"]
        today = datetime.now().strftime("%Y-%m-%d")
        if self._last_fired.get(symbol) == today:
            return None

        h, m, s = parse_hhmmss(stock_cfg["execution_time"])
        target = datetime.now().replace(hour=h, minute=m, second=s, microsecond=0)
        now = datetime.now()
        if now >= target:
            # time already passed today -> fire immediately (order queue catch-up)
            return 0.0
        return (target - now).total_seconds()

    def seconds_until_next_day_fire(self, execution_time: str) -> float:
        """For re-arming: delay until next occurrence of execution_time."""
        h, m, s = parse_hhmmss(execution_time)
        now = datetime.now()
        target = now.replace(hour=h, minute=m, second=s, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return (target - now).total_seconds()
