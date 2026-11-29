"""
broker.simulator
================
Full-featured broker simulator.

Behavior
--------
* Maintains an internal cash balance and portfolio, so the whole application
  stack (capital manager, portfolio, P&L, dashboard) can be exercised without
  touching the real market.
* Simulates an exchange order book: orders fill progressively in random
  chunks (partial fills), with configurable fill probability.
* Simulates realistic API conditions: latency, occasional timeouts, transient
  disconnection windows, and sporadic rejections.
* Simulation mode NEVER forwards anything to a real broker - it is fully
  self-contained and offline-capable.

Used by the automated test suite and by the "simulation mode" of the app.
"""
from __future__ import annotations

import asyncio
import logging
import random
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from app.broker.base import (
    BrokerAdapter, BrokerBalance, BrokerError, BrokerHealth, BrokerOrderRequest,
    BrokerOrderResult, BrokerOrderState, BrokerOrderStatus, BrokerPosition,
    OrderSide,
)

logger = logging.getLogger(__name__)


class _SimOrder:
    def __init__(self, request: BrokerOrderRequest, broker_order_id: str):
        self.request = request
        self.broker_order_id = broker_order_id
        self.state = BrokerOrderState.SUBMITTED
        self.filled_quantity = 0
        self.remaining = request.quantity
        self.fill_prices: List[int] = []
        self.created_at = datetime.now(timezone.utc)
        self.next_fill_at: Optional[float] = None  # monotonic deadline

    @property
    def avg_fill_price(self) -> Optional[float]:
        if not self.fill_prices:
            return None
        total_qty = self.filled_quantity
        if total_qty == 0:
            return None
        # weight fills: we store (qty, price) pairs flattened as repeated price
        # simpler: keep parallel list of (price, qty)
        return None  # replaced by weighted property below


class SimulatorBroker(BrokerAdapter):
    """Self-contained exchange + broker simulator."""

    name = "simulator"

    def __init__(
        self,
        initial_cash: float = 1_000_000_000.0,   # 1,000,000,000 Rial
        base_prices: Optional[Dict[str, int]] = None,
        fill_probability: float = 0.75,
        partial_fill_ratio: float = 0.45,
        reject_probability: float = 0.03,
        timeout_probability: float = 0.02,
        disconnect_probability: float = 0.015,
        disconnect_duration_sec: float = 8.0,
        latency_ms_range=(40, 320),
    ):
        self._cash = initial_cash
        self._initial_cash = initial_cash
        self._base_prices: Dict[str, int] = base_prices or {
            "فولاد": 13500, "فملی": 8200, "شپنا": 9600,
        }
        self._prices: Dict[str, float] = dict(self._base_prices)
        # PUBLIC attributes: tests & scenarios tune these at runtime
        self.fill_probability = fill_probability
        self.partial_fill_ratio = partial_fill_ratio
        self.reject_probability = reject_probability
        self.timeout_probability = timeout_probability
        self.disconnect_probability = disconnect_probability
        self.disconnect_duration_sec = disconnect_duration_sec
        self._latency_range = latency_ms_range

        self._connected = False
        self._authenticated = False
        self._orders: Dict[str, _SimOrder] = {}
        self._positions: Dict[str, Dict[str, float]] = {}
        self._disconnect_until = 0.0  # monotonic timestamp
        self._tick_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------ #
    # price simulation
    # ------------------------------------------------------------------ #
    def get_price(self, symbol: str) -> int:
        """Latest simulated price (int Rial, TSE style)."""
        return int(round(self._prices.get(symbol, self._base_prices.get(symbol, 10000))))

    def set_price(self, symbol: str, price: int) -> None:
        """Manually pin a price (used by tests/scenarios)."""
        self._prices[symbol] = float(price)

    async def _price_walk(self) -> None:
        """Background random-walk tick every second, +/-1.5%."""
        while True:
            await asyncio.sleep(1.0)
            for sym in list(self._prices.keys()):
                base = self._base_prices.get(sym, 10000)
                drift = random.uniform(-0.015, 0.015)
                new_price = self._prices[sym] * (1 + drift)
                # keep within TSE daily band (-7% .. +5%) of base
                new_price = max(base * 0.93, min(base * 1.05, new_price))
                self._prices[sym] = max(1.0, new_price)
            await self._try_fills()

    # ------------------------------------------------------------------ #
    # fill engine
    # ------------------------------------------------------------------ #
    def _schedule_next_fill(self, order: _SimOrder) -> None:
        loop = asyncio.get_running_loop()
        order.next_fill_at = loop.time() + random.uniform(0.6, 2.5)

    async def _try_fills(self) -> None:
        loop = asyncio.get_running_loop()
        now = loop.time()
        for order in list(self._orders.values()):
            if order.state not in (BrokerOrderState.SUBMITTED, BrokerOrderState.PARTIAL):
                continue
            if order.next_fill_at is None:
                self._schedule_next_fill(order)
                continue
            if now < order.next_fill_at:
                continue
            self._schedule_next_fill(order)
            if random.random() > self.fill_probability:
                continue
            price = self.get_price(order.request.symbol)
            # fills only when market price is within 1% of limit (simulation realism)
            if order.request.side == OrderSide.BUY and price > order.request.price * 1.01:
                continue
            if order.request.side == OrderSide.SELL and price < order.request.price * 0.99:
                continue
            qty = order.remaining
            if random.random() < self.partial_fill_ratio:
                qty = max(1, int(order.remaining * random.uniform(0.15, 0.6)))
            self._apply_fill(order, price, qty)

    def _apply_fill(self, order: _SimOrder, price: int, quantity: int) -> None:
        quantity = min(quantity, order.remaining)
        if quantity <= 0:
            return
        order.fill_prices.extend([price] * quantity)
        order.filled_quantity += quantity
        order.remaining -= quantity
        side = order.request.side
        notional = price * quantity
        if side == OrderSide.BUY:
            self._cash -= notional
            pos = self._positions.setdefault(order.request.symbol, {"quantity": 0, "avg_price": 0.0})
            old_qty, old_avg = pos["quantity"], pos["avg_price"]
            pos["avg_price"] = ((old_avg * old_qty) + (price * quantity)) / (old_qty + quantity)
            pos["quantity"] = old_qty + quantity
        else:
            self._cash += notional
            pos = self._positions.setdefault(order.request.symbol, {"quantity": 0, "avg_price": float(price)})
            pos["quantity"] = max(0, pos["quantity"] - quantity)

        if order.remaining == 0:
            order.state = BrokerOrderState.FILLED
        else:
            order.state = BrokerOrderState.PARTIAL
        logger.debug("SIM fill %s %s x%d @ %d -> state=%s",
                     side, order.request.symbol, quantity, price, order.state.value)

    # ------------------------------------------------------------------ #
    # failure simulation helpers
    # ------------------------------------------------------------------ #
    def _simulate_latency_ms(self) -> int:
        return random.randint(*self._latency_range)

    async def _maybe_network_faults(self) -> None:
        loop = asyncio.get_running_loop()
        now = loop.time()
        if now < self._disconnect_until:
            raise BrokerError("simulated network disconnection window")
        if self.disconnect_probability and random.random() < self.disconnect_probability:
            self._disconnect_until = now + self.disconnect_duration_sec
            logger.warning("SIM: injected network disconnection for %.1fs", self.disconnect_duration_sec)
            raise BrokerError("simulated network disconnection window")
        if self.timeout_probability and random.random() < self.timeout_probability:
            await asyncio.sleep(0.05)
            raise asyncio.TimeoutError("simulated API timeout")

    # ------------------------------------------------------------------ #
    # BrokerAdapter implementation
    # ------------------------------------------------------------------ #
    async def connect(self) -> BrokerHealth:
        latency = self._simulate_latency_ms()
        await asyncio.sleep(latency / 1000)
        self._connected = True
        self._authenticated = True
        if self._tick_task is None or self._tick_task.done():
            self._tick_task = asyncio.get_running_loop().create_task(self._price_walk())
        return BrokerHealth(True, True, latency, "simulator connected")

    async def disconnect(self) -> None:
        self._connected = False
        self._authenticated = False
        if self._tick_task and not self._tick_task.done():
            self._tick_task.cancel()
            try:
                await self._tick_task
            except asyncio.CancelledError:
                pass
            self._tick_task = None

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def health_check(self) -> BrokerHealth:
        await self._maybe_network_faults()
        return BrokerHealth(self._connected, self._authenticated,
                            self._simulate_latency_ms(), "ok")

    async def get_balance(self) -> BrokerBalance:
        await self._maybe_network_faults()
        blocked = 0.0
        for o in self._orders.values():
            if o.state in (BrokerOrderState.SUBMITTED, BrokerOrderState.PARTIAL) \
                    and o.request.side == OrderSide.BUY:
                blocked += o.request.price * o.remaining
        return BrokerBalance(cash=self._cash + blocked,  # broker reports cash incl. blocked
                             available=self._cash,
                             blocked=blocked)

    async def get_portfolio(self) -> List[BrokerPosition]:
        await self._maybe_network_faults()
        return [
            BrokerPosition(symbol=sym, quantity=int(p["quantity"]),
                           avg_price=p["avg_price"],
                           current_price=float(self.get_price(sym)))
            for sym, p in self._positions.items() if p["quantity"] > 0
        ]

    async def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        request.validate()
        await self._maybe_network_faults()
        latency = self._simulate_latency_ms()
        await asyncio.sleep(latency / 1000)

        if random.random() < self.reject_probability:
            return BrokerOrderResult(False, None, BrokerOrderState.REJECTED,
                                     "simulated broker rejection (risk/validation)",
                                     latency, {"reject_code": "SIM-R002"})

        broker_id = f"SIM-{uuid.uuid4().hex[:10].upper()}"
        order = _SimOrder(request, broker_id)
        # freeze remaining so engine sees correct state from the start
        order.remaining = request.quantity
        self._orders[broker_id] = order
        # immediate first fill attempt (TSE-style: quick first trade)
        if random.random() < self.fill_probability:
            qty = request.quantity
            if random.random() < self.partial_fill_ratio:
                qty = max(1, int(qty * random.uniform(0.15, 0.6)))
            self._apply_fill(order, self.get_price(request.symbol), qty)
        else:
            self._schedule_next_fill(order)
        return BrokerOrderResult(True, broker_id, order.state, "accepted",
                                 latency, {"sim": True})

    async def cancel_order(self, broker_order_id: str) -> BrokerOrderResult:
        await self._maybe_network_faults()
        latency = self._simulate_latency_ms()
        await asyncio.sleep(latency / 1000)
        order = self._orders.get(broker_order_id)
        if not order:
            return BrokerOrderResult(False, broker_order_id, BrokerOrderState.FAILED,
                                     "unknown order id", latency)
        if order.state in (BrokerOrderState.FILLED, BrokerOrderState.CANCELLED):
            return BrokerOrderResult(False, broker_order_id, order.state,
                                     f"cannot cancel order in state {order.state.value}", latency)
        order.state = BrokerOrderState.CANCELLED
        return BrokerOrderResult(True, broker_order_id, BrokerOrderState.CANCELLED,
                                 "cancelled", latency)

    async def modify_order(self, broker_order_id: str, price: Optional[int],
                           quantity: Optional[int]) -> BrokerOrderResult:
        await self._maybe_network_faults()
        latency = self._simulate_latency_ms()
        await asyncio.sleep(latency / 1000)
        order = self._orders.get(broker_order_id)
        if not order:
            return BrokerOrderResult(False, broker_order_id, BrokerOrderState.FAILED,
                                     "unknown order id", latency)
        if order.state not in (BrokerOrderState.SUBMITTED, BrokerOrderState.PARTIAL):
            return BrokerOrderResult(False, broker_order_id, order.state,
                                     f"cannot modify order in state {order.state.value}", latency)
        if price is not None:
            order.request.price = int(price)
        if quantity is not None:
            new_qty = int(quantity)
            if new_qty < order.filled_quantity:
                return BrokerOrderResult(False, broker_order_id, order.state,
                                         "quantity below filled amount", latency)
            order.remaining = new_qty - order.filled_quantity
            order.request.quantity = new_qty
        return BrokerOrderResult(True, broker_order_id, order.state, "modified", latency)

    async def get_order_status(self, broker_order_id: str) -> BrokerOrderStatus:
        await self._maybe_network_faults()
        latency = self._simulate_latency_ms()
        await asyncio.sleep(latency / 2000)
        order = self._orders.get(broker_order_id)
        if not order:
            return BrokerOrderStatus(broker_order_id, BrokerOrderState.FAILED,
                                     message="unknown order id", api_response_ms=latency)
        # opportunistic fill progression between polls
        if order.state in (BrokerOrderState.SUBMITTED, BrokerOrderState.PARTIAL):
            if random.random() < self.fill_probability * 0.5:
                qty = order.remaining
                if random.random() < self.partial_fill_ratio:
                    qty = max(1, int(qty * random.uniform(0.15, 0.6)))
                self._apply_fill(order, self.get_price(order.request.symbol), qty)
        total_filled = order.filled_quantity
        avg = (sum(order.fill_prices) / total_filled) if total_filled else None
        return BrokerOrderStatus(
            broker_order_id=order.broker_order_id,
            state=order.state,
            filled_quantity=total_filled,
            remaining_quantity=order.remaining,
            avg_fill_price=avg,
            api_response_ms=latency,
        )

    # ------------------------------------------------------------------ #
    # test/scenario helpers
    # ------------------------------------------------------------------ #
    def reset(self) -> None:
        self._cash = self._initial_cash
        self._positions.clear()
        self._orders.clear()
        self._prices = dict(self._base_prices)
        self._disconnect_until = 0.0

    def force_fill(self, broker_order_id: str, price: Optional[int] = None) -> None:
        """Immediately fill the remaining quantity (used by test scenarios)."""
        order = self._orders.get(broker_order_id)
        if not order:
            raise BrokerError("unknown order id")
        self._apply_fill(order, price or self.get_price(order.request.symbol), order.remaining)

    @property
    def positions_dict(self) -> Dict[str, Dict[str, float]]:
        return dict(self._positions)

    @property
    def cash(self) -> float:
        return self._cash
