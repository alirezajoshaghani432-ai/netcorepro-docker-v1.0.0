"""Unit tests: scheduled strategy & network monitor helpers."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from app.strategies.scheduled import ScheduledStrategy
from app.network.monitor import NetworkMonitor


class TestScheduledStrategy:
    def _cfg(self, execution_time="08:45:00", enabled=True, status="idle", symbol="فولاد"):
        return {"symbol": symbol, "enabled": enabled, "execution_time": execution_time,
                "status": status}

    async def test_future_time_returns_delay(self):
        strat = ScheduledStrategy()
        future = (datetime.now() + timedelta(hours=1)).strftime("%H:%M:%S")
        delay = await strat.next_submission_delay(self._cfg(future), now_epoch=0)
        assert delay is not None
        assert 3500 < delay < 3700

    async def test_past_time_fires_immediately(self):
        strat = ScheduledStrategy()
        delay = await strat.next_submission_delay(self._cfg("00:00:01"), now_epoch=0)
        assert delay == 0.0

    async def test_disabled_never_fires(self):
        strat = ScheduledStrategy()
        assert await strat.next_submission_delay(self._cfg(enabled=False), now_epoch=0) is None

    async def test_day_mark_prevents_double_fire(self):
        strat = ScheduledStrategy()
        strat.mark_fired("فولاد")
        assert await strat.next_submission_delay(self._cfg("00:00:01"), now_epoch=0) is None

    async def test_non_idle_status_skipped(self):
        strat = ScheduledStrategy()
        assert await strat.next_submission_delay(
            self._cfg("00:00:01", status="monitoring"), now_epoch=0) is None

    def test_next_day_fire_delay(self):
        strat = ScheduledStrategy()
        delay = strat.seconds_until_next_day_fire("08:45:00")
        assert delay > 0
        # if 08:45 passed, next fire is within 24h
        assert delay <= 24 * 3600


class TestNetworkHelpers:
    def test_valid_ipv4(self):
        assert NetworkMonitor.validate_static_ip_format("185.12.34.56")
        assert NetworkMonitor.validate_static_ip_format("0.0.0.0")

    def test_invalid_ipv4(self):
        assert not NetworkMonitor.validate_static_ip_format("999.1.1.1")
        assert not NetworkMonitor.validate_static_ip_format("abc")
        assert not NetworkMonitor.validate_static_ip_format("1.2.3")
        assert not NetworkMonitor.validate_static_ip_format("")


class TestDNS:
    async def test_dns_check_local(self, db, broker):
        # use a resolvable host
        from config.settings import Settings
        s = Settings()
        s.network_check_url = "https://localhost/health"
        nm = NetworkMonitor(db, broker, s)
        ok = await nm.check_dns()
        assert ok is True  # localhost resolves
