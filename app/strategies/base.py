"""
strategies.base
===============
Strategy abstraction: a strategy decides WHEN (and optionally how) to submit
the configured order for each stock. The default production strategy is the
scheduled submission used in TSE pre-open / opening auctions.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional


class Strategy(ABC):
    name: str = "abstract"

    @abstractmethod
    async def next_submission_delay(self, stock_cfg: dict, now_epoch: float) -> Optional[float]:
        """
        Seconds until this stock's order should be submitted.
        Returns None when no submission is planned (disabled etc).
        """


def parse_hhmmss(value: str) -> tuple[int, int, int]:
    parts = value.strip().split(":")
    if len(parts) != 3:
        raise ValueError(f"bad execution_time: {value!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])
