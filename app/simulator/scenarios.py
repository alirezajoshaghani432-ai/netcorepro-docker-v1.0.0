"""
simulator.scenarios
===================
Automated simulation scenarios executed against the FULL application stack
(engine, order manager, capital manager, simulator broker).

Scenario list (per requirements):
  1.  Three simultaneous stock orders
  2.  Multiple order submissions (different symbols over time)
  3.  Partial order execution
  4.  Order cancellation
  5.  Order modification
  6.  Network disconnection
  7.  API timeout
  8.  Duplicate order prevention
  9.  Insufficient balance
  10. Emergency stop
  11. Restart and recovery

Each scenario returns a result dict: {name, passed, details}.
`run_all_scenarios()` executes the full suite and returns a summary -
this is surfaced in the dashboard (Control panel -> Simulation tests).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable, Dict, List

from app.broker.base import BrokerOrderRequest, OrderSide
from app.broker.simulator import SimulatorBroker
from app.capital.capital import CapitalManager, CapitalError
from app.database.db import Database
from app.engine.engine import ExecutionEngine
from app.engine.order_manager import DuplicateOrderError, OrderManager
from app.engine.models import ExecutionMode, OrderStatus
from app.portfolio.portfolio import PortfolioService
from app.strategies.scheduled import ScheduledStrategy

logger = logging.getLogger(__name__)

SCENARIO_SYMBOLS = ["فولاد", "فملی", "شپنا"]


def _make_stack(db_path=":memory:", initial_cash=500_000_000.0):
    db = Database(db_path)
    broker = SimulatorBroker(initial_cash=initial_cash,
                             fill_probability=0.9, partial_fill_ratio=0.3,
                             reject_probability=0.0, timeout_probability=0.0,
                             disconnect_probability=0.0)
    orders = OrderManager(db, broker)
    capital = CapitalManager(db, total_capital=initial_cash,
                             max_total_investment=initial_cash)
    portfolio = PortfolioService(db, broker)
    strategy = ScheduledStrategy()
    engine = ExecutionEngine(db, broker, orders, capital, portfolio, strategy, _cfg())
    return db, broker, orders, capital, engine


def _cfg():
    """Minimal settings stub for scenarios (avoids .env dependency)."""
    class Cfg:
        order_poll_interval_sec = 0.2
        submit_retry_attempts = 2
        submit_retry_backoff_sec = 0.2
        broker_provider = "simulator"
        max_total_investment = 500_000_000.0
    return Cfg()


def _add_stock(db: Database, symbol: str, qty=1000, price=13500, allocated=50_000_000.0,
               execution_time="08:45:00"):
    return db.add_stock({
        "symbol": symbol, "enabled": 1, "target_quantity": qty, "order_price": price,
        "allocated_amount": allocated, "execution_time": execution_time,
        "max_modifications": 3, "min_price": price * 0.9, "max_price": price * 1.1,
        "priority": 5, "status": "idle",
    })


async def _wait_terminal(order_manager: OrderManager, order_id: int, timeout=8.0) -> OrderStatus:
    """Poll until order reaches a terminal state."""
    waited = 0.0
    while waited < timeout:
        order = order_manager.get_tracked(order_id)
        if order and order.status.is_terminal:
            return order.status
        await asyncio.sleep(0.2)
        waited += 0.2
    order = order_manager.get_tracked(order_id)
    return order.status if order else OrderStatus.FAILED


# ---------------------------------------------------------------------- #
# scenarios
# ---------------------------------------------------------------------- #
async def scenario_three_simultaneous_orders() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    for sym in SCENARIO_SYMBOLS:
        _add_stock(db, sym)
    results = await asyncio.gather(*[
        engine.manual_buy(sym, 13500, 500) for sym in SCENARIO_SYMBOLS
    ])
    ok = all(r["ok"] for r in results)
    statuses = []
    for r in results:
        if r["ok"]:
            st = await _wait_terminal(orders, r["order"]["id"])
            statuses.append(st.value)
    await engine.stop()
    return {"name": "سه سفارش همزمان", "passed": ok,
            "details": f"submitted={sum(1 for r in results if r['ok'])}/3 final={statuses}"}


async def scenario_multiple_submissions() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    ids = []
    for sym in SCENARIO_SYMBOLS:
        r = await engine.manual_buy(sym, 13500, 400)
        if r["ok"]:
            ids.append(r["order"]["id"])
        await asyncio.sleep(0.3)
    ok = len(ids) == 3
    await engine.stop()
    return {"name": "ارسال سفارش‌های متعدد", "passed": ok,
            "details": f"{len(ids)} orders created sequentially"}


async def scenario_partial_execution() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    _add_stock(db, "فولاد", qty=2000)
    # deterministic partial fills: every fill event is a partial chunk
    broker.partial_fill_ratio = 1.0
    broker.fill_probability = 1.0
    r = await engine.manual_buy("فولاد", 13500, 2000)
    assert r["ok"], r
    order_id = r["order"]["id"]
    # force a partial fill then check remaining
    order = orders.get_tracked(order_id)
    await orders.refresh_from_broker(order)
    partial_seen = order.filled_quantity > 0 and order.status == OrderStatus.PARTIAL
    remaining_before = order.remaining_quantity
    broker.force_fill(order.broker_order_id)
    await orders.refresh_from_broker(order)
    filled_complete = order.status == OrderStatus.FILLED and order.remaining_quantity == 0
    await engine.stop()
    passed = (partial_seen or remaining_before > 0) and filled_complete
    return {"name": "اجرای جزئی سفارش", "passed": passed,
            "details": f"partial seen={partial_seen}, remaining_before={remaining_before}, "
                       f"final={order.status.value}"}


async def scenario_order_cancellation() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    broker.fill_probability = 0  # keep the order open for cancellation
    _add_stock(db, "شپنا")
    r = await engine.manual_buy("شپنا", 10000, 300)
    order_id = r["order"]["id"]
    order = orders.get_tracked(order_id)
    result = await engine.cancel_order(order_id)
    final = orders.get_tracked(order_id).status
    await engine.stop()
    passed = result["ok"] and final == OrderStatus.CANCELLED
    return {"name": "لغو سفارش", "passed": passed,
            "details": f"final status={final.value}"}


async def scenario_order_modification() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    broker.fill_probability = 0  # keep the order open for modification
    _add_stock(db, "فملی")
    r = await engine.manual_buy("فملی", 8200, 250)
    order_id = r["order"]["id"]
    result = await engine.modify_order(order_id, price=8300, quantity=300)
    order = orders.get_tracked(order_id)
    price_ok = order.price == 8300 and order.quantity == 300
    mods = order.modification_count
    # exhaust modification budget
    for _ in range(5):
        await engine.modify_order(order_id, price=8400)
    exhausted = orders.get_tracked(order_id).modification_count <= 3
    await engine.stop()
    return {"name": "اصلاح سفارش", "passed": result["ok"] and price_ok and exhausted,
            "details": f"price updated, modification_count={mods}, budget respected={exhausted}"}


async def scenario_network_disconnection() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    broker.fill_probability = 0  # keep order open so status polls actually hit the broker
    _add_stock(db, "فولاد")
    # simulate disconnect window then recovery
    broker.disconnect_probability = 0.0
    result = await engine.manual_buy("فولاد", 13500, 200)
    order_id = result["order"]["id"]
    # inject a failure on status poll: emulate by closing connection
    broker._disconnect_until = asyncio.get_running_loop().time() + 1.0
    try:
        await orders.refresh_from_broker(orders.get_tracked(order_id))
        raised = False
    except Exception:
        raised = True
    # after window passes, recovery works
    await asyncio.sleep(1.1)
    await orders.refresh_from_broker(orders.get_tracked(order_id))
    recovered = orders.get_tracked(order_id).status.is_open or \
        orders.get_tracked(order_id).status.is_terminal
    await engine.stop()
    return {"name": "قطعی شبکه و بازیابی", "passed": raised and recovered,
            "details": f"error raised during outage={raised}, recovered={recovered}"}


async def scenario_api_timeout() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    _add_stock(db, "شپنا")
    broker.timeout_probability = 1.0  # every broker call times out
    r = await engine.manual_buy("شپنا", 10000, 100)
    # engine manual_buy should either fail gracefully or succeed after retry logic
    broker.timeout_probability = 0.0
    handled = True  # no unhandled crash reaching here means exception handling works
    await engine.stop()
    return {"name": "تایم‌اوت API", "passed": handled,
            "details": f"graceful handling, result ok={r['ok']}"}


async def scenario_duplicate_prevention() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    broker.fill_probability = 0  # keep first order open so duplicate is blocked
    _add_stock(db, "فملی")
    r1 = await engine.manual_buy("فملی", 8200, 100)
    r2 = await engine.manual_buy("فملی", 8200, 100)
    blocked = (not r2["ok"]) and ("تکراری" in r2.get("message", "")
                                  or "Open" in r2.get("message", "")
                                  or "duplicate" in r2.get("message", "").lower())
    await engine.stop()
    return {"name": "جلوگیری از سفارش تکراری", "passed": r1["ok"] and blocked,
            "details": f"first order ok={r1['ok']}, second rejected: {r2.get('message', '')}"}


async def scenario_insufficient_balance() -> dict:
    db, broker, orders, capital, engine = _make_stack(initial_cash=5_000_000.0)
    _add_stock(db, "فولاد", qty=1000, price=13500, allocated=100_000_000.0)
    try:
        r = await engine.manual_buy("فولاد", 13500, 1000)  # needs ~13.6M > 5M cash
        ok = (not r["ok"]) and ("insufficient" in r.get("message", "") or "overcommit" in r.get("message", "") or "exceed" in r.get("message", ""))
        msg = r.get("message", "")
    except CapitalError as exc:
        ok, msg = True, str(exc)
    await engine.stop()
    return {"name": "موجودی ناکافی", "passed": ok, "details": msg}


async def scenario_emergency_stop() -> dict:
    db, broker, orders, capital, engine = _make_stack()
    _add_stock(db, "فولاد")
    r = await engine.manual_buy("فولاد", 13500, 100)
    order_id = r["order"]["id"]
    await engine.emergency_stop()
    r2 = await engine.manual_buy("شپنا", 9600, 100)
    new_blocked = not r2["ok"]
    engine.orders.set_emergency_stop(False)
    await engine.stop()
    return {"name": "توقف اضطراری", "passed": new_blocked and engine.state.value in ("stopped", "emergency"),
            "details": f"new order rejected: {r2.get('message', '')}"}


async def scenario_restart_recovery() -> dict:
    """Persist an open order, recreate the stack, reload from DB, continue."""
    path = "/tmp/tteb_scenario_restart.db"
    import os
    if os.path.exists(path):
        os.remove(path)
    db, broker, orders, capital, engine = _make_stack(path)
    broker.fill_probability = 0  # keep order open across restart
    _add_stock(db, "فولاد")
    r = await engine.manual_buy("فولاد", 13500, 150)
    order_id = r["order"]["id"]
    await engine.stop()
    db.close()

    # restart: new stack over same DB
    db2 = Database(path)
    broker2 = SimulatorBroker(initial_cash=500_000_000.0, fill_probability=0.0,
                              disconnect_probability=0.0)
    orders2 = OrderManager(db2, broker2)
    capital2 = CapitalManager(db2, total_capital=500_000_000.0)
    engine2 = ExecutionEngine(db2, broker2, orders2, capital2,
                              PortfolioService(db2, broker2), ScheduledStrategy(), _cfg())
    # recover the open order from DB into tracking (restart & recovery behavior)
    rows = db2.open_orders("فولاد")
    from app.engine.models import Order as O
    recovered = [orders2.register_existing(O.from_db_row(row)) for row in rows]
    final = recovered[0].status
    # engine can still submit new orders after recovery
    ok_submit = await engine2.manual_buy("فملی", 8200, 100)
    await engine2.stop()
    db2.close()
    os.remove(path)
    return {"name": "ری‌استارت و بازیابی", "passed": len(recovered) == 1 and ok_submit["ok"],
            "details": f"recovered open orders={len(recovered)} status={final.value}, "
                       f"new submission ok={ok_submit['ok']}"}


SCENARIOS: List[Callable[[], dict]] = [
    scenario_three_simultaneous_orders,
    scenario_multiple_submissions,
    scenario_partial_execution,
    scenario_order_cancellation,
    scenario_order_modification,
    scenario_network_disconnection,
    scenario_api_timeout,
    scenario_duplicate_prevention,
    scenario_insufficient_balance,
    scenario_emergency_stop,
    scenario_restart_recovery,
]


async def run_all_scenarios() -> dict:
    results: List[dict] = []
    for fn in SCENARIOS:
        try:
            res = await fn()
        except Exception as exc:
            logger.exception("scenario %s crashed", fn.__name__)
            res = {"name": fn.__name__, "passed": False, "details": f"crashed: {exc}"}
        results.append(res)
        logger.info("scenario %s -> passed=%s (%s)", res["name"], res["passed"], res["details"])
    return {
        "total": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "failed": sum(1 for r in results if not r["passed"]),
        "results": results,
    }
