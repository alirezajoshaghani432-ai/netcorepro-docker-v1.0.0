"""
tests/unit/test_broker_mofid.py
===============================
Protocol-level tests for the real MofidAdapter against a faithful fake of
the EasyTrader MTS API. Covers:

  * JWT auth (missing / short / expired token -> 401 mapping)
  * server clock sync
  * submit payload shape (exact fields the captured traffic sends)
  * createDateTime format "MM/DD/YYYY, H:MM:SS AM/PM" (Tehran)
  * totalValue with commission (buy adds, sell subtracts)
  * commission picked from marketdata buyRatio/sellRatio
  * OMS error mapping (13021 interval, 8702 window, 8006 min value)
  * order window enforcement (08:45-12:30 Tehran)
  * min notional enforcement (5M Rial)
  * submit rate floor (>= 0.32 s between submits)
  * state mapping: OnBoard -> PartiallyExecution -> OrderExecuted, Cancel
  * modify (parentId payload) and cancel (orderId payload)
  * get_order_status fill accounting (executedQuantity + trades)
  * WAF/HTML response detection
  * 401 -> BrokerAuthError with token-expired message
"""
from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from fake_mts_server import FakeMTSState, FakeMTSServer, make_test_jwt  # noqa: E402

from app.broker.base import (  # noqa: E402
    BrokerAuthError, BrokerError, BrokerNetworkError, BrokerOrderRequest,
    BrokerOrderState, OrderSide,
)
from app.broker.mofid import (  # noqa: E402
    MofidAdapter, MofidAdapterConfig, MofidMTSClient,
    format_create_datetime, order_total_value, buying_power, map_mts_state,
    ORDER_WINDOW_OPEN, ORDER_WINDOW_CLOSE, MIN_NOTIONAL_RIAL,
    SUBMIT_INTERVAL_FLOOR_S,
)
from app.broker.mofid_market import accept_info, MofidMarketData  # noqa: E402

TOKEN = make_test_jwt()


# --------------------------------------------------------------------------- #
# pure helpers
# --------------------------------------------------------------------------- #
def test_format_create_datetime_matches_easytrader_style():
    # 13:05:09 Tehran -> PM with hour 1 (no leading zero)
    n = datetime(2026, 11, 25, 13, 5, 9)
    assert format_create_datetime(n) == "11/25/2026, 1:05:09 PM"
    n2 = datetime(2026, 3, 1, 8, 45, 0)
    assert format_create_datetime(n2) == "03/01/2026, 8:45:00 AM"
    # midnight rolls to 12 AM
    n3 = datetime(2026, 1, 2, 0, 15, 30)
    assert format_create_datetime(n3) == "01/02/2026, 12:15:30 AM"


def test_total_value_buy_adds_commission_sell_subtracts():
    buy = order_total_value(side=OrderSide.BUY, price=10_000, quantity=1_000, commission=0.003712)
    assert buy == round(10_000 * 1_000 * 1.003712)
    sell = order_total_value(side=OrderSide.SELL, price=10_000, quantity=1_000, commission=0.0088)
    assert sell == round(10_000 * 1_000 * 0.9912)


def test_buying_power_prefers_t2():
    assert buying_power({"t2": 5, "t0": 9}) == 5
    assert buying_power({"buyPowerT1": 7}) == 7
    assert buying_power({}) == 0
    assert buying_power("nope") is None


def test_map_mts_state_lifecycle():
    assert map_mts_state(6, 0, 100) == BrokerOrderState.SUBMITTED
    assert map_mts_state(8, 40, 100) == BrokerOrderState.PARTIAL
    assert map_mts_state(20, 100, 100) == BrokerOrderState.FILLED
    assert map_mts_state(3, 0, 100) == BrokerOrderState.CANCELLED
    assert map_mts_state(2, 0, 100) == BrokerOrderState.REJECTED
    assert map_mts_state(1, 0, 100) == BrokerOrderState.MODIFYING
    assert map_mts_state(28, 0, 100) == BrokerOrderState.SUBMITTED
    # fill-complete inferred even if state lags
    assert map_mts_state(6, 100, 100) == BrokerOrderState.FILLED


def test_accept_info_formula():
    ms = 1_700_000_000_000
    value = accept_info(ms)
    assert value == f"{ms * 4564567}.3094776426"
    assert accept_info().endswith(".3094776426")


def test_window_state_boundaries():
    from app.broker.mofid import MofidAdapter
    open_ = datetime(2026, 11, 25, 9, 0, 0)
    assert MofidAdapter.window_state(open_)[0] is True
    edge_open = datetime(2026, 11, 25, ORDER_WINDOW_OPEN[0], ORDER_WINDOW_OPEN[1])
    assert MofidAdapter.window_state(edge_open)[0] is True
    before = datetime(2026, 11, 25, 8, 44)
    assert MofidAdapter.window_state(before)[0] is False
    after = datetime(2026, 11, 25, 12, 31)
    assert MofidAdapter.window_state(after)[0] is False


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
async def fake_server():
    state = FakeMTSState(valid_token=TOKEN)
    state.window_override = (9, 30)   # deterministic "market open" for most tests
    server = FakeMTSServer(state)
    base = await server.start()
    yield server, state, base
    await server.stop()


@pytest.fixture()
async def adapter(fake_server):
    server, state, base = fake_server
    cfg = MofidAdapterConfig(
        jwt=TOKEN, api_base_url=base, web_origin="http://127.0.0.1:1/",
        allow_outside_window=True, marketdata_commission=True,
        min_submit_interval=0.0,   # tests assert the floor separately
        rate_limit_per_sec=1000.0,
    )
    ad = MofidAdapter(cfg)
    yield ad, state
    await ad.disconnect()


def make_adapter(base: str, **overrides) -> MofidAdapter:
    cfg = MofidAdapterConfig(
        jwt=overrides.pop("jwt", TOKEN),
        jwt_file=overrides.pop("jwt_file", ""),
        api_base_url=base,
        web_origin="http://127.0.0.1:1/",
        allow_outside_window=overrides.pop("allow_outside_window", True),
        min_submit_interval=overrides.pop("min_submit_interval", 0.0),
        rate_limit_per_sec=overrides.pop("rate_limit_per_sec", 1000.0),
        **overrides,
    )
    return MofidAdapter(cfg)


def tehran(h: int, m: int = 0) -> datetime:
    """Deterministic Tehran-time factory shared by adapter + fake server."""
    return datetime(2026, 11, 25, h, m, 0)


async def _buy_foolad(adapter: MofidAdapter, price=5420, qty=1000):
    return await adapter.submit_order(BrokerOrderRequest(
        symbol="فولاد", side=OrderSide.BUY, price=price, quantity=qty))


# --------------------------------------------------------------------------- #
# auth
# --------------------------------------------------------------------------- #
async def test_connect_rejects_missing_token(fake_server):
    server, state, base = fake_server
    cfg = MofidAdapterConfig(jwt="", jwt_file="", api_base_url=base)
    ad = MofidAdapter(cfg)
    health = await ad.connect()
    assert health.connected is False
    assert "توکن" in health.message or "token" in health.message.lower()
    await ad.disconnect()


async def test_connect_rejects_short_token(fake_server):
    server, state, base = fake_server
    cfg = MofidAdapterConfig(jwt="abc123", api_base_url=base)
    ad = MofidAdapter(cfg)
    health = await ad.connect()
    assert health.connected is False


async def test_connect_with_expired_token_maps_401(fake_server):
    server, state, base = fake_server
    expired = make_test_jwt(exp_offset_s=-60)
    cfg = MofidAdapterConfig(jwt=expired, api_base_url=base,
                             allow_outside_window=True)
    ad = MofidAdapter(cfg)
    health = await ad.connect()
    assert health.connected is False
    assert "401" in health.message or "منقضی" in health.message
    await ad.disconnect()


async def test_jwt_file_loading(tmp_path, fake_server):
    server, state, base = fake_server
    token_file = tmp_path / "mofid.jwt"
    token_file.write_text(TOKEN, encoding="utf-8")
    ad = make_adapter(base, jwt="", jwt_file=str(token_file))
    health = await ad.connect()
    assert health.connected is True
    assert health.authenticated is True
    await ad.disconnect()


# --------------------------------------------------------------------------- #
# connect / clock / balance
# --------------------------------------------------------------------------- #
async def test_connect_success_and_clock_sync(adapter):
    ad, state = adapter
    health = await ad.connect()
    assert health.connected is True and health.authenticated is True
    assert health.latency_ms >= 0
    assert "معتبر" in health.message or "موفق" in health.message
    assert ad._clock_offset_ms != 0 or ad._clock_synced_at > 0


async def test_health_check_ok(adapter):
    ad, state = adapter
    await ad.connect()
    h = await ad.health_check()
    assert h.connected is True


async def test_get_balance_reads_t2(adapter):
    ad, state = adapter
    await ad.connect()
    bal = await ad.get_balance()
    assert bal.available == state.cash_t2
    assert bal.blocked == 0


# --------------------------------------------------------------------------- #
# submit: payload shape + OMS errors
# --------------------------------------------------------------------------- #
async def test_submit_payload_shape(adapter):
    ad, state = adapter
    await ad.connect()
    result = await _buy_foolad(ad)
    assert result.ok is True
    assert result.state == BrokerOrderState.SUBMITTED
    assert result.broker_order_id

    rows = list(state.orders)
    assert len(rows) == 1
    row = rows[0]
    # exact field set captured from the EasyTrader buy ticket
    assert row["symbolIsin"] == "IRO1FOLD0001"
    assert row["symbolName"] == "فولاد"
    assert row["side"] == 0
    assert row["price"] == 5420
    assert row["quantity"] == 1000
    assert row["orderModelType"] == 1
    assert row["orderFrom"] == 34
    assert row["validityType"] == 0
    assert 0 < row["commission"] < 0.05          # from marketdata buyRatio
    assert row["totalValue"] == round(5420 * 1000 * (1 + row["commission"]))
    # createDateTime format: "MM/DD/YYYY, H:MM:SS AM|PM"
    parts = row["createDateTime"].split(", ")
    assert len(parts) == 2
    date_part, time_part = parts
    month, day, year = date_part.split("/")
    assert len(month) == 2 and len(day) == 2 and len(year) == 4
    hm = time_part.rsplit(" ", 1)
    assert hm[1] in ("AM", "PM")
    hour, minute, second = hm[0].split(":")
    assert len(hour) <= 2 and len(minute) == 2 and len(second) == 2


async def test_submit_sell_side_commission_subtracted(adapter):
    ad, state = adapter
    await ad.connect()
    result = await ad.submit_order(BrokerOrderRequest(
        symbol="فملی", side=OrderSide.SELL, price=25850, quantity=200))
    assert result.ok is True
    row = list(state.orders)[-1]
    assert row["side"] == 1
    assert row["symbolIsin"] == "IRO1MSMI0001"
    assert row["totalValue"] == round(25850 * 200 * (1 - row["commission"]))


async def test_submit_below_min_notional_rejected_locally(adapter):
    ad, state = adapter
    await ad.connect()
    result = await ad.submit_order(BrokerOrderRequest(
        symbol="فولاد", side=OrderSide.BUY, price=1000, quantity=4))  # 4k < 5M
    assert result.ok is False
    assert "5,000,000" in result.message or str(MIN_NOTIONAL_RIAL) in result.message
    assert state.orders == []


async def test_submit_outside_window_blocked(adapter, fake_server):
    server, state, base = fake_server
    state.window_override = (13, 0)   # after 12:30 Tehran
    ad = make_adapter(base, allow_outside_window=False,
                      now_fn=lambda: tehran(13, 0))
    await ad.connect()
    result = await ad.submit_order(BrokerOrderRequest(
        symbol="فولاد", side=OrderSide.BUY, price=5420, quantity=1000))
    assert result.ok is False
    assert "پنجره" in result.message
    assert state.orders == []


async def test_submit_window_open_ok(adapter, fake_server):
    server, state, base = fake_server
    state.window_override = (9, 30)
    ad = make_adapter(base, allow_outside_window=False,
                      now_fn=lambda: tehran(9, 30))
    await ad.connect()
    result = await _buy_foolad(ad)
    assert result.ok is True


async def test_oms_min_value_error_from_server(adapter, fake_server):
    server, state, base = fake_server
    state.window_override = (9, 30)
    ad = make_adapter(base, allow_outside_window=False, enforce_min_notional=False,
                      now_fn=lambda: tehran(9, 30))
    await ad.connect()
    result = await ad.submit_order(BrokerOrderRequest(
        symbol="فولاد", side=OrderSide.BUY, price=1000, quantity=4))
    assert result.ok is False
    assert "۵٬۰۰۰٬۰۰۰" in result.message  # OMS 8006 mapped to Persian


async def test_oms_window_error_from_server(adapter, fake_server):
    server, state, base = fake_server
    state.window_override = (13, 0)
    ad = make_adapter(base, allow_outside_window=True, enforce_min_notional=False,
                      now_fn=lambda: tehran(13, 0))
    await ad.connect()
    result = await _buy_foolad(ad)
    assert result.ok is False
    assert "پنجره" in result.message or "ساعت" in result.message  # OMS 8702


async def test_submit_rate_floor_enforced(fake_server):
    server, state, base = fake_server
    ad = make_adapter(base, min_submit_interval=SUBMIT_INTERVAL_FLOOR_S)
    await ad.connect()
    t0 = time.monotonic()
    r1 = await _buy_foolad(ad)
    r2 = await _buy_foolad(ad)
    elapsed = time.monotonic() - t0
    assert r1.ok and r2.ok
    assert elapsed >= SUBMIT_INTERVAL_FLOOR_S * 0.9
    assert len(state.orders) == 2


async def test_oms_interval_error_mapped(fake_server):
    server, state, base = fake_server
    # adapter with NO floor -> server must reject the 2nd submit with 13021
    ad = make_adapter(base, min_submit_interval=0.0)
    await ad.connect()
    r1 = await _buy_foolad(ad)
    r2 = await _buy_foolad(ad)
    assert r1.ok is True
    assert r2.ok is False
    assert "۰٫۳۲" in r2.message or "فاصله" in r2.message


# --------------------------------------------------------------------------- #
# status / fills / modify / cancel
# --------------------------------------------------------------------------- #
async def test_order_lifecycle_fill_and_status(adapter):
    ad, state = adapter
    await ad.connect()
    result = await _buy_foolad(ad, qty=1000)
    oid = result.broker_order_id
    st = await ad.get_order_status(oid)
    assert st.state == BrokerOrderState.SUBMITTED
    assert st.filled_quantity == 0

    state.advance_fills()          # 28 -> 6, then scripted fill
    # script empty: stays OnBoard
    st = await ad.get_order_status(oid)
    assert st.state == BrokerOrderState.SUBMITTED

    state.fill_script = [400]      # partial fill
    state.advance_fills()
    st = await ad.get_order_status(oid)
    assert st.state == BrokerOrderState.PARTIAL
    assert st.filled_quantity == 400
    assert st.remaining_quantity == 600

    state.fill_script = [600]      # complete
    state.advance_fills()
    st = await ad.get_order_status(oid)
    assert st.state == BrokerOrderState.FILLED
    assert st.filled_quantity == 1000
    assert st.remaining_quantity == 0


async def test_cancel_order(adapter):
    ad, state = adapter
    await ad.connect()
    result = await _buy_foolad(ad)
    oid = result.broker_order_id
    cancel = await ad.cancel_order(oid)
    assert cancel.ok is True
    assert cancel.state == BrokerOrderState.CANCELLED
    st = await ad.get_order_status(oid)
    assert st.state == BrokerOrderState.CANCELLED
    # blocked cash released
    assert state.block == 0


async def test_cancel_unknown_order_fails(adapter):
    ad, state = adapter
    await ad.connect()
    result = await ad.cancel_order("999999")
    assert result.ok is False
    assert result.state == BrokerOrderState.FAILED


async def test_modify_order_replaces_remainder(adapter):
    ad, state = adapter
    await ad.connect()
    result = await _buy_foolad(ad, qty=1000)
    oid = result.broker_order_id
    mod = await ad.modify_order(oid, price=5500, quantity=1000)
    assert mod.ok is True
    # parent marked Modify(1), child added
    parent = next(o for o in state.orders if str(o["id"]) == oid)
    assert parent["orderState"] == 1
    children = [o for o in state.orders if o.get("parentId") == oid]
    assert len(children) == 1
    assert children[0]["price"] == 5500
    assert children[0]["quantity"] == 1000
    assert children[0]["symbolIsin"] == "IRO1FOLD0001"
    assert children[0]["parentId"] == oid
    assert children[0]["id"] != oid


async def test_modify_missing_order_fails(adapter):
    ad, state = adapter
    await ad.connect()
    mod = await ad.modify_order("424242", price=100, quantity=1)
    assert mod.ok is False


# --------------------------------------------------------------------------- #
# transport edge cases
# --------------------------------------------------------------------------- #
async def test_waf_html_response_detected(fake_server):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    server, state, base = fake_server

    async def html_endpoint(request):
        return web.Response(text="<html>waf challenge</html>", status=200,
                            content_type="text/html")

    waf_app = web.Application()
    waf_app.router.add_get("/waf", html_endpoint)
    waf_server = TestServer(waf_app)
    await waf_server.start_server()
    try:
        ad = MofidAdapter(MofidAdapterConfig(
            jwt=TOKEN, api_base_url=f"http://127.0.0.1:{waf_server.port}",
            allow_outside_window=True, rate_limit_per_sec=1000.0))
        await ad.connect()
        with pytest.raises(BrokerNetworkError):
            await ad._client.request("GET", "/waf")
        await ad.disconnect()
    finally:
        await waf_server.close()


async def test_401_mid_session_raises_auth_error(fake_server):
    server, state, base = fake_server
    ad = make_adapter(base)
    await ad.connect()
    # expire the token server-side
    state.valid_token = "revoked-token-value-0000000000000000000000"
    with pytest.raises(BrokerAuthError):
        await ad._client.money()
    await ad.disconnect()


async def test_balance_blocked_after_buy_submit(adapter):
    ad, state = adapter
    await ad.connect()
    result = await _buy_foolad(ad, price=5420, qty=1000)
    assert result.ok
    row = list(state.orders)[0]
    assert state.block == row["totalValue"]
    bal = await ad.get_balance()
    assert bal.blocked == row["totalValue"]
    assert bal.available == state.cash_t2  # t2 unchanged (blocked tracked separately)
