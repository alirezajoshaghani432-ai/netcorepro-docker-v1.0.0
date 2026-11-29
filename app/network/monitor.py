"""
network.monitor
===============
Network & fixed-IP management.

Features (all legitimate - no IP spoofing, no broker security bypass):
* Public IP verification against the configured static IP (the IP the broker
  whitelisted, provided by the hosting provider).
* Broker connection health monitoring & automatic reconnection.
* Latency / API response-time tracking with persistence to network_metrics.
* DNS & connectivity diagnostics.
* Connection failure alerts (returned via status; surfaced in dashboard).
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from dataclasses import dataclass
from typing import Optional

import aiohttp

from app.broker.base import BrokerAdapter, BrokerError
from config.settings import Settings
from app.database.db import Database

logger = logging.getLogger(__name__)


@dataclass
class NetworkStatus:
    public_ip: Optional[str]
    ip_matches_configured: bool
    dns_ok: bool
    internet_ok: bool
    latency_ms: Optional[int]
    broker_ok: bool
    message: str = ""

    def to_dict(self) -> dict:
        return {
            "public_ip": self.public_ip,
            "ip_matches_configured": self.ip_matches_configured,
            "dns_ok": self.dns_ok,
            "internet_ok": self.internet_ok,
            "latency_ms": self.latency_ms,
            "broker_ok": self.broker_ok,
            "message": self.message,
        }


class NetworkMonitor:
    """Periodic network diagnostics + broker watchdog."""

    def __init__(self, db: Database, broker: BrokerAdapter, settings: Settings):
        self.db = db
        self.broker = broker
        self.settings = settings
        self.last_status: Optional[NetworkStatus] = None
        self.consecutive_failures = 0
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    # ------------------------------------------------------------------ #
    # individual checks
    # ------------------------------------------------------------------ #
    async def check_public_ip(self, session: aiohttp.ClientSession) -> tuple[Optional[str], bool]:
        """Fetch current public IP; compare with configured static IP."""
        configured = self.settings.fixed_public_ip
        try:
            async with session.get(self.settings.network_check_url,
                                   timeout=aiohttp.ClientTimeout(total=8)) as resp:
                ip = (await resp.text()).strip()
            ok = (not configured) or ip == configured
            self.db.add_network_metric("public_ip", ip, ok=ok)
            return ip, ok
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.warning("public IP check failed: %s", exc)
            self.db.add_network_metric("public_ip", f"error:{type(exc).__name__}", ok=False)
            return None, False

    async def check_dns(self) -> bool:
        try:
            host = self.settings.network_check_url.split("//")[-1].split("/")[0]
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, socket.gethostbyname, host)
            return True
        except (socket.gaierror, IndexError, OSError):
            return False

    async def check_latency(self, session: aiohttp.ClientSession) -> Optional[int]:
        started = time.monotonic()
        try:
            async with session.get(self.settings.network_check_url,
                                   timeout=aiohttp.ClientTimeout(total=8)) as resp:
                await resp.read()
            latency = int((time.monotonic() - started) * 1000)
            self.db.add_network_metric("latency_ms", str(latency), ok=latency < 1000)
            return latency
        except (aiohttp.ClientError, asyncio.TimeoutError):
            self.db.add_network_metric("latency_ms", "timeout", ok=False)
            return None

    async def full_diagnosis(self) -> NetworkStatus:
        """One-shot diagnostics used by the dashboard 'network status' card."""
        async with aiohttp.ClientSession() as session:
            ip, ip_ok = await self.check_public_ip(session)
            latency = await self.check_latency(session)
        dns_ok = await self.check_dns()
        broker_ok = False
        broker_msg = ""
        try:
            health = await self.broker.health_check()
            broker_ok = health.connected
            broker_msg = health.message
            self.db.add_network_metric("api_response_ms", str(health.latency_ms),
                                       ok=health.latency_ms < self.settings.api_response_warn_ms)
        except BrokerError as exc:
            broker_msg = str(exc)

        status = NetworkStatus(
            public_ip=ip,
            ip_matches_configured=ip_ok,
            dns_ok=dns_ok,
            internet_ok=latency is not None,
            latency_ms=latency,
            broker_ok=broker_ok,
            message=broker_msg or ("all checks passed" if (ip_ok and dns_ok and broker_ok)
                                   else "attention required"),
        )
        self.last_status = status
        self.db.add_network_metric("connectivity", "up" if (dns_ok and broker_ok) else "down",
                                   ok=dns_ok and broker_ok)
        return status

    # ------------------------------------------------------------------ #
    # watchdog loop with auto-reconnect
    # ------------------------------------------------------------------ #
    async def watchdog_loop(self) -> None:
        """Periodic checks + automatic broker reconnection on failure."""
        interval = max(self.settings.network_check_interval_sec, 10)
        try:
            while not self._stop.is_set():
                await asyncio.sleep(interval)
                status = await self.full_diagnosis()
                if status.broker_ok:
                    self.consecutive_failures = 0
                else:
                    self.consecutive_failures += 1
                    logger.warning("network watchdog: broker unhealthy (%d consecutive)",
                                   self.consecutive_failures)
                    if self.consecutive_failures >= 2:
                        logger.info("attempting automatic broker reconnection...")
                        try:
                            health = await self.broker.connect()
                            if health.connected:
                                logger.info("broker reconnected successfully")
                                self.consecutive_failures = 0
                        except BrokerError as exc:
                            logger.error("reconnection failed: %s", exc)
        except asyncio.CancelledError:
            pass

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.get_running_loop().create_task(self.watchdog_loop())

    async def stop(self) -> None:
        self._stop.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    # ------------------------------------------------------------------ #
    # static diagnostics (no server round trip needed)
    # ------------------------------------------------------------------ #
    @staticmethod
    def validate_static_ip_format(ip: str) -> bool:
        parts = ip.strip().split(".")
        if len(parts) != 4:
            return False
        try:
            return all(0 <= int(p) <= 255 for p in parts)
        except ValueError:
            return False
