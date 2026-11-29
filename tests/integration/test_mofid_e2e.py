"""
tests/integration/test_mofid_e2e.py
===================================
End-to-end trading flow over the REAL MofidAdapter + REAL engine wiring
against the fake EasyTrader MTS server:

  connect (JWT + clock sync + money probe)
    -> balance check
    -> submit buy  فولاد (payload validated server-side)
    -> poll status (queue -> board -> partial -> executed)
    -> modify remaining order (parentId flow)
    -> cancel
    -> second submit while window closed -> clean rejection
    -> disconnect

Everything runs on localhost; no credentials, no real money.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from fake_mts_server import FakeMTSState, FakeMTSServer, make_test_jwt  # noqa: E402

from app.broker.base import (  # noqa: E402
    BrokerOrderRequest, BrokerOrderState, OrderSide,
)
from app.broker.mofid import MofidAdapter, MofidAdapterConfig  # noqa: E402

TOKEN = make_test_jwt()


def tehran(h: int, m: int = 0) -> datetime:
    return datetime(2026, 11, 25, h, m, 0)


@pytest.fixture()
async def env():
    state = FakeMTSState(valid_token=TOKEN)
    state.window_override = (9, 30)
    server = FakeMTSServer(state)
    base = await server.start()
    adapter = MofidAdapter(MofidAdapterConfig(
        jwt=TOKEN,
        api_base_url=base,
        web_origin="http://127.0.0.1:1/",
        allow_outside_window=False,
        now_fn=lambda: tehran(9, 30),
        min_submit_interval=0.35,   # real client floor keeps the OMS happy
        rate_limit_per_sec=1000.0,
    ))
    yield server, state, adapter
    await adapter.disconnect()
    await server.stop()


async def test_full_trading_flow(env):
    server, state, adapter = env

    # 1. connect: JWT accepted, clock synced, money probed
    health = await adapter.connect()
    assert health.connected and health.authenticated

    # 2. balance
    bal = await adapter.get_balance()
    assert bal.available == state.cash_t2
    assert bal.blocked == 0

    # 3. submit buy فولاد 5420 × 1000
    result = await adapter.submit_order(BrokerOrderRequest(
        symbol="فولاد", side=OrderSide.BUY, price=5420, quantity=1000))
    assert result.ok, result.message
    oid = result.broker_order_id
    assert state.orders[0]["symbolIsin"] == "IRO1FOLD0001"

    # 4. status polling: queue -> board
    st = await adapter.get_order_status(oid)
    assert st.state == BrokerOrderState.SUBMITTED
    state.advance_fills()                       # 28 -> 6
    st = await adapter.get_order_status(oid)
    assert st.state == BrokerOrderState.SUBMITTED

    # 5. partial fill 600
    state.fill_script = [600]
    state.advance_fills()
    st = await adapter.get_order_status(oid)
    assert st.state == BrokerOrderState.PARTIAL
    assert st.filled_quantity == 600
    assert st.remaining_quantity == 400
    assert st.avg_fill_price == 5420.0

    # 6. modify: reprice remainder to 5500 (child ticket 5.5M > min)
    mod = await adapter.modify_order(oid, price=5500, quantity=1000)
    assert mod.ok, mod.message
    child = [o for o in state.orders if o.get("parentId") == oid]
    assert child and child[0]["price"] == 5500

    # 7. fill the child fully
    child_id = child[0]["id"]
    state.fill_script = [1000]
    state.advance_fills(child_id)
    st = await adapter.get_order_status(child_id)
    assert st.state == BrokerOrderState.FILLED

    # 8. cancel flow on a fresh order
    r2 = await adapter.submit_order(BrokerOrderRequest(
        symbol="شپنا", side=OrderSide.BUY, price=12790, quantity=500))
    assert r2.ok, r2.message
    cancel = await adapter.cancel_order(r2.broker_order_id)
    assert cancel.ok
    st = await adapter.get_order_status(r2.broker_order_id)
    assert st.state == BrokerOrderState.CANCELLED

    # 9. window closed -> clean rejection (server-side 8702)
    state.window_override = (13, 0)
    r3 = await adapter.submit_order(BrokerOrderRequest(
        symbol="فملی", side=OrderSide.BUY, price=25850, quantity=200))
    assert r3.ok is False
    assert "پنجره" in r3.message or "ساعت" in r3.message

    # 10. account snapshot for the dashboard
    state.window_override = (9, 30)
    snap = await adapter.account_snapshot()
    assert snap["healthy"] is True
    assert snap["window_open"] is True
    assert snap["balance_available"] == state.cash_t2
    assert snap["token_minutes_left"] is None or snap["token_minutes_left"] > 0


async def test_engine_level_rejects_out_of_range_price(env):
    """Adapter + request validation: zero/negative fields never reach the wire."""
    server, state, adapter = env
    await adapter.connect()
    for bad in [(0, 100), (5420, 0), (-1, 100)]:
        r = await adapter.submit_order(BrokerOrderRequest(
            symbol="فولاد", side=OrderSide.BUY, price=bad[0], quantity=bad[1]))
        assert r.ok is False
    assert state.orders == []
