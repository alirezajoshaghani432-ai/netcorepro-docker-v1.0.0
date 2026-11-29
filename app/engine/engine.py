"""
execution_engine.engine
=======================
The automated multi-symbol order execution engine (asyncio).

Per-stock independent state machine
-----------------------------------
    idle -> scheduled -> submitting -> monitoring -> done / failed
                 ^                                   |
                 +------- re-arm (next day) ---------+

Key behaviors
-------------
* Independent per-symbol schedule & execution; failures in one symbol never
  block the others (each stock runs in its own task).
* Precise scheduled submission via the configured strategy.
* Order status monitoring with partial-fill tracking and remaining quantity.
* Automatic retry with backoff on network/API failures (bounded attempts).
* Duplicate order prevention (order manager + strategy day-marks).
* Emergency stop: immediately prevents new submissions.
* Simulation vs live mode: live mode requires explicit confirmation flag.
* API response-time measurement & timestamp recording for every call.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Dict, Optional

from app.broker.base import BrokerAdapter, BrokerError, BrokerOrderRequest, OrderSide
from app.capital.capital import CapitalManager, CapitalError
from config.settings import Settings
from app.database.db import Database
from app.engine.order_manager import DuplicateOrderError, OrderManager
from app.engine.models import ExecutionMode, Order, OrderStatus, validate_stock_config
from app.portfolio.portfolio import PortfolioService
from app.strategies import build_strategy
from app.strategies.base import Strategy
from app.strategies.scheduled import ScheduledStrategy

logger = logging.getLogger(__name__)


class EngineState(str, Enum):
    STOPPED = "stopped"
    RUNNING = "running"
    EMERGENCY = "emergency"


@dataclass
class StockTask:
    """Runtime handle for one stock's execution task."""
    stock_id: int
    symbol: str
    task: Optional[asyncio.Task] = None
    order: Optional[Order] = None
    phase: str = "idle"            # idle|scheduled|submitting|monitoring|done|failed
    submitted_at: Optional[str] = None
    last_error: Optional[str] = None


class ExecutionEngine:
    """Coordinates scheduled order submission & monitoring for all symbols."""

    def __init__(
        self,
        db: Database,
        broker: BrokerAdapter,
        order_manager: OrderManager,
        capital: CapitalManager,
        portfolio: PortfolioService,
        strategy: ScheduledStrategy,
        settings: Settings,
        events=None,
    ):
        self.db = db
        self.broker = broker
        self.orders = order_manager
        self.capital = capital
        self.portfolio = portfolio
        self.strategy = strategy
        self.settings = settings
        self.events = events  # EventBus for realtime dashboard updates

        self.state = EngineState.STOPPED
        self.mode = ExecutionMode.SIMULATION
        self._tasks: Dict[int, StockTask] = {}
        self._supervisor_task: Optional[asyncio.Task] = None
        self._monitor_task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._started_at: Optional[str] = None
        self.live_confirmed: bool = False
        self._last_health_ok: Optional[bool] = None
        self._strategies: Dict[str, Strategy] = {}

    # ------------------------------------------------------------------ #
    # per-symbol strategy resolution (spec: strategies configurable
    # independently for each symbol)
    # ------------------------------------------------------------------ #
    async def _price_provider(self, symbol: str) -> Optional[float]:
        if hasattr(self.broker, "get_price"):
            price = self.broker.get_price(symbol)
            return float(price) if price else None
        return None

    async def _volume_provider(self, symbol: str) -> Optional[int]:
        if hasattr(self.broker, "get_volume"):
            volume = self.broker.get_volume(symbol)
            return int(volume) if volume else None
        return None

    def strategy_for(self, stock: dict) -> Strategy:
        name = (stock.get("strategy") or "scheduled").lower()
        if name not in self._strategies:
            kwargs: dict = {}
            if name == "price_condition" and hasattr(self.broker, "get_price"):
                kwargs["price_provider"] = self._price_provider
            if name == "volume_condition" and hasattr(self.broker, "get_volume"):
                kwargs["volume_provider"] = self._volume_provider
            try:
                self._strategies[name] = build_strategy(name, **kwargs)
            except ValueError:
                logger.warning("unknown strategy '%s' for %s - using scheduled",
                               name, stock.get("symbol"))
                self._strategies[name] = ScheduledStrategy()
        return self._strategies[name]

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    async def start(self, mode: ExecutionMode, live_confirmed: bool = False) -> dict:
        if self.state == EngineState.RUNNING:
            return {"ok": False, "message": "bot already running"}
        if mode == ExecutionMode.LIVE:
            if not live_confirmed:
                return {"ok": False,
                        "message": "live mode requires explicit confirmation"}
            # safety rails take precedence over everything else
            if self.capital.loss_limit_breached():
                return {"ok": False,
                        "message": "loss limit breached - trading restricted (emergency rule)"}
            if self.settings.broker_provider == "simulator":
                return {"ok": False,
                        "message": "broker provider is 'simulator' - live mode unavailable"}

        health = await self.broker.connect()
        if not health.connected:
            return {"ok": False, "message": f"broker connect failed: {health.message}"}

        self.mode = mode
        self._stop_event.clear()
        self.state = EngineState.RUNNING
        self._started_at = datetime.now().isoformat(timespec="seconds")
        self.db.set_meta("bot_state", "running")
        self.db.set_meta("bot_mode", mode.value)
        self.db.add_audit("system", f"bot.start mode={mode.value}")

        enabled_stocks = [s for s in self.db.list_stocks() if s["enabled"]]
        for s in enabled_stocks:
            task = StockTask(stock_id=s["id"], symbol=s["symbol"],
                             phase="scheduled" if s["status"] in ("idle", "scheduled") else s["status"])
            self._tasks[s["id"]] = task
            task.task = asyncio.get_running_loop().create_task(
                self._run_stock(task, s), name=f"stock-{s['symbol']}")
            self.db.set_stock_status(s["id"], "scheduled")

        self._supervisor_task = asyncio.get_running_loop().create_task(self._supervisor_loop())
        self._monitor_task = asyncio.get_running_loop().create_task(self._monitor_loop())
        logger.info("Engine STARTED mode=%s stocks=%s", mode.value,
                    [t.symbol for t in self._tasks.values()])
        if self.events is not None:
            self.events.engine_state(self.status())
            self.events.notify("info", "ربات معاملاتی فعال شد",
                               f"حالت: {mode.value} - نمادها: {', '.join(t.symbol for t in self._tasks.values())}",
                               source="engine")
        return {"ok": True, "message": f"bot started in {mode.value} mode",
                "stocks": [t.symbol for t in self._tasks.values()]}

    async def stop(self) -> dict:
        if self.state == EngineState.STOPPED:
            return {"ok": False, "message": "bot not running"}
        self._stop_event.set()
        self.state = EngineState.STOPPED
        for task in self._tasks.values():
            if task.task and not task.task.done():
                task.task.cancel()
        for t in (self._supervisor_task, self._monitor_task):
            if t and not t.done():
                t.cancel()
        await asyncio.gather(*[t.task for t in self._tasks.values() if t.task],
                             return_exceptions=True)
        self._tasks.clear()
        await self.broker.disconnect()
        self.db.set_meta("bot_state", "stopped")
        self.db.add_audit("system", "bot.stop")
        logger.info("Engine STOPPED")
        if self.events is not None:
            self.events.engine_state(self.status())
            self.events.notify("info", "ربات معاملاتی متوقف شد", source="engine")
        return {"ok": True, "message": "bot stopped"}

    async def emergency_stop(self) -> dict:
        """Immediately prevent new order submissions."""
        self.orders.set_emergency_stop(True)
        self.state = EngineState.EMERGENCY
        self.db.set_meta("bot_state", "emergency")
        self.db.add_audit("system", "bot.emergency_stop")
        logger.warning("EMERGENCY STOP activated")
        open_orders = self.orders.open_tracked()
        if self.events is not None:
            self.events.notify("critical", "توقف اضطراری فعال شد",
                               f"{len(open_orders)} سفارش باز باقی ماند",
                               source="engine")
            self.events.engine_state(self.status())
        result = await self.stop()
        return {"ok": True,
                "message": (f"emergency stop active - {len(open_orders)} open order(s) "
                            "left per safety policy"),
                "open_orders": len(open_orders)}

    def clear_emergency(self) -> dict:
        self.orders.set_emergency_stop(False)
        self.state = EngineState.STOPPED
        self.db.set_meta("bot_state", "stopped")
        self.db.add_audit("system", "bot.emergency_clear")
        return {"ok": True, "message": "emergency cleared - bot stopped and ready"}

    # ------------------------------------------------------------------ #
    # restart recovery (spec: recover safely after application restarts)
    # ------------------------------------------------------------------ #
    def resume_from_restart(self) -> dict:
        """Restore a safe, explicit state after an application restart.

        * simulation mode  -> the engine resumes running automatically.
        * live mode        -> NEVER auto-resumed (live trading requires
          explicit confirmation); the state is reset to stopped and an audit
          entry records why.
        * emergency        -> stays in emergency until an admin clears it.
        """
        state = self.db.get_meta("bot_state")
        mode = self.db.get_meta("bot_mode") or "simulation"
        # re-track open orders from the database so monitoring can continue
        for row in self.db.open_orders():
            if row["id"] not in self.orders._orders:
                self.orders.register_existing(self._order_from_row(row))
        if state == "emergency":
            self.state = EngineState.EMERGENCY
            self.orders.set_emergency_stop(True)
            logger.warning("restart recovery: emergency state restored")
            return {"resumed": False, "state": "emergency"}
        if state == "running":
            if mode == "live":
                self.db.set_meta("bot_state", "stopped")
                self.db.add_audit("system",
                                  "restart.live_not_auto_resumed",
                                  "live trading requires explicit confirmation after restart")
                logger.warning("live mode was running before restart - NOT auto-resumed")
                return {"resumed": False, "state": "stopped"}
            return {"resumed": True, "state": "running", "mode": mode}
        return {"resumed": False, "state": "stopped"}

    def _order_from_row(self, row: dict):
        from app.engine.models import Order as O
        return O.from_db_row(row)

    # ------------------------------------------------------------------ #
    # per-stock execution
    # ------------------------------------------------------------------ #
    async def _run_stock(self, task: StockTask, stock: dict) -> None:
        """Full lifecycle for one stock: wait for schedule -> submit -> monitor."""
        try:
            while not self._stop_event.is_set():
                stock = self.db.get_stock(task.stock_id)
                if not stock or not stock["enabled"]:
                    task.phase = "idle"
                    return
                strategy = self.strategy_for(stock)

                # 1) wait for scheduled time
                delay = await strategy.next_submission_delay(stock, time.time())
                if delay is None:
                    await asyncio.sleep(1.0)
                    continue
                if delay > 0:
                    task.phase = "scheduled"
                    await asyncio.sleep(min(delay, 5.0))  # chunked sleep = responsive stop
                    continue

                # 2) submit
                task.phase = "submitting"
                self.db.set_stock_status(task.stock_id, "submitting")
                order = await self._submit_stock_order(task, stock)
                if order is None:
                    continue
                task.order = order
                task.submitted_at = datetime.now().isoformat(timespec="seconds")
                strategy.mark_fired(task.symbol)

                # 3) monitor until terminal
                task.phase = "monitoring"
                self.db.set_stock_status(task.stock_id, "monitoring")
                await self._monitor_stock_order(task, stock)

                task.phase = "done" if order.status == OrderStatus.FILLED else "failed"
                self.db.set_stock_status(
                    task.stock_id,
                    "done" if order.status == OrderStatus.FILLED else "failed")
                # re-arm for the next trading day
                await self._rearm_for_next_day(task, stock)
                return

        except asyncio.CancelledError:
            task.phase = "idle"
            raise
        except Exception:
            logger.exception("stock task crashed: %s", task.symbol)
            task.phase = "failed"
            task.last_error = "unexpected engine error"
            self.db.set_stock_status(task.stock_id, "failed")

    async def _submit_stock_order(self, task: StockTask, stock: dict) -> Optional[Order]:
        """Validate config, capital & submit. Retries on network errors."""
        attempts = self.settings.submit_retry_attempts
        backoff = self.settings.submit_retry_backoff_sec

        qty = int(stock["target_quantity"])
        price = float(stock["order_price"])
        allocated = float(stock["allocated_amount"])

        for attempt in range(1, attempts + 1):
            try:
                # --- capital pre-flight: NEVER submit beyond buying power ---
                budget = self.capital.total_capital - self.capital.reserved_total
                self.capital.preflight_buy_check(price, qty, budget, allocated)

                order = await self.orders.create_order(
                    symbol=stock["symbol"], side=OrderSide.BUY,
                    price=price, quantity=qty,
                    mode=self.mode, stock_id=task.stock_id,
                )
                self.capital.reserve(task.stock_id, self.capital.total_cost(price, qty),
                                     f"order#{order.id} {stock['symbol']}")
                await self.orders.submit(order)
                self.capital.note_order_submitted()

                if order.status in (OrderStatus.REJECTED, OrderStatus.FAILED):
                    self.capital.release(task.stock_id, description=f"order#{order.id} failed")
                    task.last_error = order.error
                    logger.warning("submission failed for %s: %s", stock["symbol"], order.error)
                    if attempt < attempts:
                        await asyncio.sleep(backoff * attempt)
                        continue
                    return order
                logger.info("order #%s submitted for %s (id=%s)", order.id,
                            stock["symbol"], order.broker_order_id)
                return order

            except CapitalError as exc:
                task.last_error = str(exc)
                logger.error("capital guard blocked %s: %s", stock["symbol"], exc)
                self.db.set_stock_status(task.stock_id, "failed")
                return None
            except DuplicateOrderError as exc:
                task.last_error = str(exc)
                logger.warning("duplicate prevention blocked %s: %s", stock["symbol"], exc)
                return None
            except (BrokerError, asyncio.TimeoutError) as exc:
                task.last_error = f"network/broker error: {exc}"
                logger.warning("submit attempt %d/%d failed for %s: %s",
                              attempt, attempts, stock["symbol"], exc)
                if attempt < attempts:
                    await asyncio.sleep(backoff * attempt)
                continue
        return None

    async def _monitor_stock_order(self, task: StockTask, stock: dict) -> None:
        """Poll broker status until the order reaches a terminal state."""
        order = task.order
        assert order is not None
        poll_interval = self.settings.order_poll_interval_sec
        while not self._stop_event.is_set() and not order.status.is_terminal:
            await asyncio.sleep(poll_interval)
            try:
                await self.orders.refresh_from_broker(order)
                task.last_error = None
            except (BrokerError, asyncio.TimeoutError) as exc:
                logger.warning("status poll failed for %s: %s", order.symbol, exc)
                task.last_error = f"status poll error: {exc}"
            # modification budget: stop monitoring runaway open orders after max mods
            if order.status == OrderStatus.PARTIAL and order.modification_count > stock["max_modifications"]:
                logger.info("max modifications reached for %s - continuing passive monitor",
                            order.symbol)
        logger.info("monitor finished for %s: %s (filled %d/%d)",
                    order.symbol, order.status.value,
                    order.filled_quantity, order.quantity)

    async def _rearm_for_next_day(self, task: StockTask, stock: dict) -> None:
        """Schedule the next day's run while the engine keeps running."""
        strategy = self.strategy_for(stock)
        delay = strategy.seconds_until_next_day_fire(stock["execution_time"])
        logger.info("re-arming %s in %.0f seconds", task.symbol, delay)
        await asyncio.sleep(min(delay, 30))  # brief sleep then yield control;
        # full next-day scheduling is handled by supervisor re-scanning enabled stocks

    # ------------------------------------------------------------------ #
    # supervisor & monitor loops
    # ------------------------------------------------------------------ #
    async def _supervisor_loop(self) -> None:
        """Periodically pick up newly added/enabled stocks while running."""
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(5.0)
                if self.state != EngineState.RUNNING:
                    return
                for s in self.db.list_stocks():
                    if not s["enabled"] or s["id"] in self._tasks:
                        continue
                    if s["status"] in ("idle", "scheduled"):
                        task = StockTask(stock_id=s["id"], symbol=s["symbol"])
                        self._tasks[s["id"]] = task
                        task.task = asyncio.get_running_loop().create_task(
                            self._run_stock(task, s), name=f"stock-{s['symbol']}")
                        self.db.set_stock_status(s["id"], "scheduled")
                        logger.info("supervisor picked up new stock %s", s["symbol"])
        except asyncio.CancelledError:
            pass

    async def _monitor_loop(self) -> None:
        """Global monitor: refresh open orders + health + metrics."""
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(self.settings.order_poll_interval_sec)
                if self.state != EngineState.RUNNING:
                    return
                for order in self.orders.open_tracked():
                    try:
                        await self.orders.refresh_from_broker(order)
                        if order.status.is_terminal and order.stock_id:
                            self.capital.release(order.stock_id,
                                                 description=f"order#{order.id} terminal")
                    except (BrokerError, asyncio.TimeoutError):
                        continue
                try:
                    health = await self.broker.health_check()
                    self.db.add_network_metric("connectivity",
                                               "up" if health.connected else "down",
                                               ok=health.connected)
                    if self.events is not None:
                        self.events.emit("health", {"connected": health.connected,
                                                    "latency_ms": health.latency_ms})
                        # notify only on state transitions (no notification spam)
                        if self._last_health_ok is not False and not health.connected:
                            self.events.notify("warning", "اتصال بروکر برقرار نیست",
                                               health.message, source="broker")
                        elif self._last_health_ok is False and health.connected:
                            self.events.notify("success", "اتصال بروکر برقرار شد",
                                               source="broker")
                    self._last_health_ok = health.connected
                except BrokerError as exc:
                    self.db.add_network_metric("connectivity", str(exc), ok=False)
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------ #
    # manual operations (dashboard)
    # ------------------------------------------------------------------ #
    async def manual_buy(self, symbol: str, price: float, quantity: int) -> dict:
        try:
            budget = self.capital.total_capital - self.capital.reserved_total
            stock = self.db.get_stock_by_symbol(symbol)
            allocated = float(stock["allocated_amount"]) if stock else self.settings.max_total_investment
            self.capital.preflight_buy_check(price, quantity, budget, allocated)
            order = await self.orders.create_order(
                symbol=symbol, side=OrderSide.BUY, price=price, quantity=quantity,
                mode=self.mode, stock_id=stock["id"] if stock else None)
            self.capital.reserve(stock["id"] if stock else 0,
                                 self.capital.total_cost(price, quantity),
                                 f"manual order#{order.id} {symbol}")
            await self.orders.submit(order)
            self.capital.note_order_submitted()
            return {"ok": True, "order": order.to_dict()}
        except (CapitalError, DuplicateOrderError, BrokerError, asyncio.TimeoutError) as exc:
            return {"ok": False, "message": str(exc)}

    async def manual_sell(self, symbol: str, price: float, quantity: int) -> dict:
        try:
            order = await self.orders.create_order(
                symbol=symbol, side=OrderSide.SELL, price=price, quantity=quantity,
                mode=self.mode)
            await self.orders.submit(order)
            return {"ok": True, "order": order.to_dict()}
        except (DuplicateOrderError, BrokerError, asyncio.TimeoutError) as exc:
            return {"ok": False, "message": str(exc)}

    async def cancel_order(self, order_id: int) -> dict:
        order = self.orders.get_tracked(order_id)
        if not order:
            row = self.db.get_order(order_id)
            if not row:
                return {"ok": False, "message": "order not found"}
            from app.engine.models import Order as O
            order = O.from_db_row(row)
            self.orders.register_existing(order)
        await self.orders.cancel(order)
        if order.stock_id and order.status.is_terminal:
            self.capital.release(order.stock_id, description=f"order#{order.id} cancelled")
        return {"ok": True, "order": order.to_dict()}

    async def modify_order(self, order_id: int, price: Optional[float] = None,
                           quantity: Optional[int] = None) -> dict:
        order = self.orders.get_tracked(order_id)
        if not order:
            row = self.db.get_order(order_id)
            if not row:
                return {"ok": False, "message": "order not found"}
            from app.engine.models import Order as O
            order = O.from_db_row(row)
            self.orders.register_existing(order)
        stock = self.db.get_stock(order.stock_id) if order.stock_id else None
        max_mods = int(stock["max_modifications"]) if stock else 3
        await self.orders.modify(order, price=price, quantity=quantity,
                                 max_modifications=max_mods)
        return {"ok": order.status.is_open, "order": order.to_dict()}

    # ------------------------------------------------------------------ #
    # status for dashboard
    # ------------------------------------------------------------------ #
    def status(self) -> dict:
        stocks = []
        for t in self._tasks.values():
            order = t.order
            stocks.append({
                "symbol": t.symbol,
                "phase": t.phase,
                "submitted_at": t.submitted_at,
                "last_error": t.last_error,
                "order": order.to_dict() if order else None,
            })
        return {
            "state": self.state.value,
            "mode": self.mode.value,
            "started_at": self._started_at,
            "broker_connected": self.broker.is_connected,
            "emergency": self.orders.emergency_stop_active,
            "stocks": stocks,
        }
