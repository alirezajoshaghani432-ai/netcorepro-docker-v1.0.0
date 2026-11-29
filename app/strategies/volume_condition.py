"""
app.strategies.volume_condition
===============================
Volume-conditioned scheduled execution.

The symbol fires at its scheduled time only when a ``volume_provider``
callable reports at least ``min_volume`` shares of traded/reference volume
for the symbol. The provider is injected by the application bootstrap when
the active broker adapter can supply volume data; otherwise the strategy
degrades to plain scheduled behavior with a single warning - it never
fabricates volume numbers, and it never promises queue priority (per the
requirements: no guaranteed execution claims).
"""
from __future__ import annotations

import logging
from typing import Awaitable, Callable, Optional

from app.strategies.base import Strategy
from app.strategies.scheduled import ScheduledStrategy

logger = logging.getLogger(__name__)


class VolumeConditionStrategy(Strategy):
    name = "volume_condition"

    def __init__(self, volume_provider: Optional[Callable[[str], Awaitable[int]]] = None,
                 default_min_volume: int = 0):
        self.volume_provider = volume_provider
        self.default_min_volume = int(default_min_volume)
        self._scheduled = ScheduledStrategy()
        self._warned_no_provider = False

    def mark_fired(self, symbol: str) -> None:
        self._scheduled.mark_fired(symbol)

    def reset_day_marks(self) -> None:
        self._scheduled.reset_day_marks()

    def seconds_until_next_day_fire(self, execution_time: str) -> float:
        return self._scheduled.seconds_until_next_day_fire(execution_time)

    async def _current_volume(self, symbol: str) -> Optional[int]:
        if self.volume_provider is None:
            if not self._warned_no_provider:
                logger.warning(
                    "volume_condition strategy has no volume provider for %s - "
                    "falling back to plain scheduled execution", symbol)
                self._warned_no_provider = True
            return None
        try:
            volume = await self.volume_provider(symbol)
            return int(volume) if volume is not None else None
        except Exception as exc:
            logger.warning("volume provider failed for %s: %s", symbol, exc)
            return None

    async def next_submission_delay(self, stock_cfg: dict,
                                    now_epoch: float) -> Optional[float]:
        base_delay = await self._scheduled.next_submission_delay(stock_cfg, now_epoch)
        if base_delay is None or base_delay > 0:
            return base_delay

        volume = await self._current_volume(stock_cfg["symbol"])
        if volume is None:
            return 0.0  # no reference data: behave like scheduled

        threshold = int(stock_cfg.get("min_volume", 0)) or self.default_min_volume
        if volume < threshold:
            logger.info("volume condition blocked %s: %d < %d (waiting)",
                        stock_cfg["symbol"], volume, threshold)
            return None
        return 0.0
