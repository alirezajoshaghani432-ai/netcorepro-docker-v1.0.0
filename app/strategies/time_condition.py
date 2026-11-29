"""
app.strategies.time_condition
=============================
Time-window execution strategy.

Fires only inside a configured daily window (``HH:MM:SS-HH:MM:SS``), which
defaults to the official TSE continuous-trading session (08:45:00-12:30:00).
The window can be overridden per symbol via ``execution_window`` in the stock
configuration, or narrowed with ``execution_time ± tolerance_sec``.

The engine calls ``next_submission_delay`` repeatedly; the strategy returns
0.0 the first time the window is open (after which the engine marks the
symbol fired for the day), None while the window is closed, and None outside
trading days awareness (the operator schedules weekends via the window
itself).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from app.strategies.base import Strategy, parse_hhmmss
from app.strategies.scheduled import ScheduledStrategy

logger = logging.getLogger(__name__)

TSE_SESSION = ("08:45:00", "12:30:00")


class TimeConditionStrategy(Strategy):
    name = "time_condition"

    def __init__(self, default_window: Optional[tuple[str, str]] = None):
        self.default_window = default_window or TSE_SESSION
        self._scheduled = ScheduledStrategy()

    def mark_fired(self, symbol: str) -> None:
        self._scheduled.mark_fired(symbol)

    def reset_day_marks(self) -> None:
        self._scheduled.reset_day_marks()

    def seconds_until_next_day_fire(self, execution_time: str) -> float:
        return self._scheduled.seconds_until_next_day_fire(execution_time)

    def _window_for(self, stock_cfg: dict) -> tuple[datetime, datetime]:
        raw = stock_cfg.get("execution_window") or ",".join(self.default_window)
        if "-" in raw:
            start_raw, end_raw = raw.split("-", 1)
        else:
            start_raw, end_raw = raw.split(",", 1)
        now = datetime.now()
        h, m, s = parse_hhmmss(start_raw.strip())
        start = now.replace(hour=h, minute=m, second=s, microsecond=0)
        h, m, s = parse_hhmmss(end_raw.strip())
        end = now.replace(hour=h, minute=m, second=s, microsecond=0)
        if end <= start:
            end += timedelta(days=1)
        return start, end

    async def next_submission_delay(self, stock_cfg: dict,
                                    now_epoch: float) -> Optional[float]:
        # respect the per-day single-fire protection of the scheduled core
        symbol = stock_cfg["symbol"]
        today = datetime.now().strftime("%Y-%m-%d")
        if self._scheduled._last_fired.get(symbol) == today:
            return None

        start, end = self._window_for(stock_cfg)
        now = datetime.now()
        if start <= now < end:
            return 0.0
        if now < start:
            return (start - now).total_seconds()
        return None  # window closed for today
