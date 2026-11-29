"""
app.strategies.manual
=====================
Manual strategy: the engine never auto-submits for symbols configured with
this strategy; orders are placed exclusively through dashboard manual buy /
sell actions. Useful for symbols the operator wants full control over while
still enjoying duplicate prevention, capital checks and audit logging.
"""
from __future__ import annotations

from typing import Optional

from app.strategies.base import Strategy


class ManualStrategy(Strategy):
    name = "manual"

    async def next_submission_delay(self, stock_cfg: dict,
                                    now_epoch: float) -> Optional[float]:
        # never auto-fires; manual orders go through engine.manual_buy/sell
        return None

    def seconds_until_next_day_fire(self, execution_time: str) -> float:
        return float("inf")  # no scheduled firing at all
