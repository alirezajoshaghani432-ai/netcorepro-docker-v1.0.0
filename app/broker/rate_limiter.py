"""
broker.rate_limiter
===================
Async token-bucket rate limiter.

Official broker APIs enforce request limits per second. This limiter ensures
the bot never exceeds the configured ceiling (default: conservative 2 req/s)
and queues rather than hammers the endpoint - respecting broker restrictions
instead of bypassing them.
"""
from __future__ import annotations

import asyncio
import time


class AsyncRateLimiter:
    """Token bucket: allows `rate` events per second with small burst capacity."""

    def __init__(self, rate_per_sec: float = 2.0, burst: int = 3):
        if rate_per_sec <= 0:
            raise ValueError("rate_per_sec must be positive")
        self.rate = rate_per_sec
        self.capacity = max(burst, 1)
        self._tokens = float(self.capacity)
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._last_refill = now

    async def acquire(self) -> None:
        """Wait until one token is available."""
        while True:
            async with self._lock:
                self._refill()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                # time needed for next token
                deficit = 1.0 - self._tokens
            await asyncio.sleep(deficit / self.rate)

    async def run(self, coro_factory):
        """Acquire a token then run the coroutine factory."""
        await self.acquire()
        return await coro_factory()
