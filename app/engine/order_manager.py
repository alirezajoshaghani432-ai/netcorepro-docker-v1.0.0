"""
order_manager.manager
=====================
Order lifecycle management.

Responsibilities
----------------
* Create orders with duplicate-submission prevention (one open order per
  symbol+side at a time, plus idempotency guard against racing submissions).
* Persist every state transition to the database (audit-safe history).
* Apply broker results (submit / partial fill / fill / fail) back to the
  domain model and DB, generating trades for each fill chunk.
* Modify & cancel workflows with modification-count budget enforcement.
* Emergency stop support: marks pending submissions rejected.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Dict, List, Optional

from app.broker.base import BrokerAdapter, BrokerError, BrokerOrderRequest, BrokerOrderResult, BrokerOrderState, OrderSide
from app.database.db import Database
from app.engine.models import ExecutionMode, Order, OrderStatus

logger = logging.getLogger(__name__)


class DuplicateOrderError(Exception):
    """Raised when a symbol already has an open order of the same side."""


class OrderManager:
    def __init__(self, db: Database, broker: BrokerAdapter):
        self.db = db
        self.broker = broker
        self.events = None  # EventBus, attached by the application bootstrap
        self._orders: Dict[int, Order] = {}          # local id -> Order
        self._submit_locks: Dict[str, asyncio.Lock] = {}
        self._emergency_stop = False

    # ------------------------------------------------------------------ #
    # emergency control
    # ------------------------------------------------------------------ #
    def set_emergency_stop(self, enabled: bool) -> None:
        self._emergency_stop = enabled
        if enabled:
            # reject anything still pending locally
            for order in self._orders.values():
                if order.status == OrderStatus.PENDING:
                    self._apply_status(order, OrderStatus.REJECTED, error="emergency stop")

    @property
    def emergency_stop_active(self) -> bool:
        return self._emergency_stop

    # ------------------------------------------------------------------ #
    # creation & duplicate prevention
    # ------------------------------------------------------------------ #
    def _lock_for(self, symbol: str) -> asyncio.Lock:
        if symbol not in self._submit_locks:
            self._submit_locks[symbol] = asyncio.Lock()
        return self._submit_locks[symbol]

    def has_open_order(self, symbol: str, side: Optional[OrderSide] = None) -> bool:
        for order in self._orders.values():
            if order.symbol != symbol or not order.status.is_open:
                continue
            if side is None or order.side == side:
                return True
        # also check DB (covers restart recovery)
        rows = self.db.open_orders(symbol)
        for row in rows:
            if side is None or row["side"] == side.value:
                return True
        return False

    def register_existing(self, order: Order) -> Order:
        """Track an order created elsewhere (e.g. reload from DB at startup)."""
        if order.id is not None:
            self._orders[order.id] = order
        return order

    async def create_order(self, symbol: str, side: OrderSide, price: float,
                           quantity: int, mode: ExecutionMode,
                           stock_id: Optional[int] = None) -> Order:
        """
        Validate + persist a new order. Raises DuplicateOrderError when an
        open order for the same symbol+side already exists.
        """
        if self._emergency_stop:
            raise BrokerError("Emergency stop active - order submission blocked")

        async with self._lock_for(symbol):
            if self.has_open_order(symbol, side):
                raise DuplicateOrderError(
                    f"Open {side.value} order already exists for {symbol}")

            order = Order(
                symbol=symbol, side=side, price=price, quantity=quantity,
                stock_id=stock_id, mode=mode, status=OrderStatus.PENDING,
            )
            order.id = self.db.insert_order(order.to_dict())
            self._orders[order.id] = order
            logger.info("Order #%s created: %s %s x%d @ %.0f [%s]",
                        order.id, side.value, symbol, quantity, price, mode.value)
            return order

    # ------------------------------------------------------------------ #
    # submission
    # ------------------------------------------------------------------ #
    async def submit(self, order: Order) -> Order:
        """Submit an order to the broker (rate-limited inside the adapter)."""
        if self._emergency_stop:
            self._apply_status(order, OrderStatus.REJECTED, error="emergency stop")
            return order

        request = BrokerOrderRequest(
            symbol=order.symbol, side=OrderSide(order.side.value),
            price=int(order.price), quantity=order.quantity,
            order_type=order.order_type,
        )
        try:
            result: BrokerOrderResult = await self.broker.submit_order(request)
        except (BrokerError, asyncio.TimeoutError) as exc:
            order.error = f"network/broker error: {exc}"
            self._apply_status(order, OrderStatus.FAILED)
            return order
        order.api_response_ms = result.api_response_ms

        if result.ok:
            order.broker_order_id = result.broker_order_id
            # Sync immediately: the broker may have filled (partially or fully)
            # during submission (TSE-style fast first trade). Poll once so the
            # local status, fills and trades reflect reality from the start.
            try:
                await self.refresh_from_broker(order)
            except (BrokerError, asyncio.TimeoutError):
                self._apply_status(order, OrderStatus.SUBMITTED)
            else:
                if order.status == OrderStatus.PENDING:
                    self._apply_status(order, OrderStatus.SUBMITTED)
        else:
            order.error = result.message or "broker submission failed"
            self._apply_status(order, OrderStatus.REJECTED if
                               result.state == BrokerOrderState.REJECTED
                               else OrderStatus.FAILED)
        return order

    # ------------------------------------------------------------------ #
    # state sync / fills
    # ------------------------------------------------------------------ #
    def _persist(self, order: Order) -> None:
        if order.id is None:
            return
        self.db.update_order(order.id, {
            "filled_quantity": order.filled_quantity,
            "avg_fill_price": order.avg_fill_price,
            "status": order.status.value,
            "broker_order_id": order.broker_order_id,
            "error": order.error,
            "api_response_ms": order.api_response_ms,
            "price": order.price,
            "quantity": order.quantity,
        })

    def _apply_status(self, order: Order, status: OrderStatus,
                      error: Optional[str] = None) -> None:
        order.status = status
        if error is not None:
            order.error = error
        self._persist(order)
        logger.info("Order #%s (%s) -> %s%s", order.id, order.symbol,
                    status.value, f" [{error}]" if error else "")
        if self.events is not None:
            self.events.order_update(order.to_dict())

    def apply_fill(self, order: Order, filled_quantity: int,
                   avg_fill_price: Optional[float]) -> List[dict]:
        """
        Update order with externally observed fill state (from status polling).
        Returns list of new trade chunks [{price, quantity}] created by this
        update (caller persists them via record_trades).
        """
        new_chunks: List[dict] = []
        delta = filled_quantity - order.filled_quantity
        if delta > 0 and avg_fill_price:
            chunk_value = delta * avg_fill_price
            prior_value = (order.avg_fill_price or 0.0) * order.filled_quantity
            order.filled_quantity = filled_quantity
            order.avg_fill_price = (prior_value + chunk_value) / order.filled_quantity \
                if order.filled_quantity else avg_fill_price
            new_chunks.append({"price": avg_fill_price, "quantity": delta})

        if order.filled_quantity >= order.quantity:
            new_status = OrderStatus.FILLED
        elif order.filled_quantity > 0:
            new_status = OrderStatus.PARTIAL
        elif order.status.is_open:
            new_status = order.status
        else:
            new_status = order.status
        if new_status != order.status:
            self._apply_status(order, new_status)
        else:
            self._persist(order)
        return new_chunks

    def record_trades(self, order: Order, chunks: List[dict]) -> None:
        for chunk in chunks:
            self.db.add_trade(order.id or 0, order.symbol, order.side.value,
                              float(chunk["price"]), int(chunk["quantity"]), 0.0)
            if self.events is not None:
                self.events.emit("trade_update", {
                    "order_id": order.id, "symbol": order.symbol,
                    "side": order.side.value, "price": float(chunk["price"]),
                    "quantity": int(chunk["quantity"]),
                })

    # ------------------------------------------------------------------ #
    # modify / cancel
    # ------------------------------------------------------------------ #
    async def modify(self, order: Order, price: Optional[float] = None,
                     quantity: Optional[int] = None,
                     max_modifications: int = 3) -> Order:
        if order.modification_count >= max_modifications:
            order.error = f"modification budget exhausted ({max_modifications})"
            self._persist(order)
            return order
        if not order.status.is_open or not order.broker_order_id:
            order.error = f"cannot modify order in state {order.status.value}"
            self._persist(order)
            return order

        prev_status = order.status
        self._apply_status(order, OrderStatus.MODIFYING)
        result = await self.broker.modify_order(
            order.broker_order_id,
            int(price) if price is not None else None,
            int(quantity) if quantity is not None else None,
        )
        if result.ok:
            if price is not None:
                order.price = price
            if quantity is not None:
                order.quantity = quantity
            order.modification_count += 1
            order.error = None
            self._apply_status(order, OrderStatus.SUBMITTED if prev_status == OrderStatus.MODIFYING
                               else prev_status)
        else:
            order.error = result.message or "modify failed"
            self._apply_status(order, OrderStatus.SUBMITTED, error=order.error)
        return order

    async def cancel(self, order: Order) -> Order:
        if order.status.is_terminal:
            logger.warning("cancel requested for terminal order #%s", order.id)
            return order
        if not order.broker_order_id:
            self._apply_status(order, OrderStatus.CANCELLED, error="cancelled before submission")
            return order
        result = await self.broker.cancel_order(order.broker_order_id)
        if result.ok:
            self._apply_status(order, OrderStatus.CANCELLED)
        else:
            order.error = result.message or "cancel failed"
            self._persist(order)
        return order

    # ------------------------------------------------------------------ #
    # status polling (used by engine monitor)
    # ------------------------------------------------------------------ #
    async def refresh_from_broker(self, order: Order) -> Order:
        """Poll broker for latest state & apply fills."""
        if not order.broker_order_id or order.status.is_terminal:
            return order
        status = await self.broker.get_order_status(order.broker_order_id)
        order.api_response_ms = status.api_response_ms

        if status.state in (BrokerOrderState.REJECTED, BrokerOrderState.FAILED):
            self._apply_status(order, OrderStatus.REJECTED if
                               status.state == BrokerOrderState.REJECTED else OrderStatus.FAILED,
                               error=status.message or "broker rejected")
            return order

        chunks = self.apply_fill(order, status.filled_quantity, status.avg_fill_price)
        if chunks:
            self.record_trades(order, chunks)

        if status.state == BrokerOrderState.CANCELLED and not order.status.is_terminal:
            self._apply_status(order, OrderStatus.CANCELLED)
        return order

    # ------------------------------------------------------------------ #
    # queries
    # ------------------------------------------------------------------ #
    def get_tracked(self, order_id: int) -> Optional[Order]:
        return self._orders.get(order_id)

    def tracked_orders(self) -> List[Order]:
        return list(self._orders.values())

    def open_tracked(self, symbol: Optional[str] = None) -> List[Order]:
        return [o for o in self._orders.values()
                if o.status.is_open and (symbol is None or o.symbol == symbol)]

    def clear_finished(self) -> None:
        """Drop terminal orders from the in-memory tracking dict."""
        for oid in [i for i, o in self._orders.items() if o.status.is_terminal]:
            del self._orders[oid]
