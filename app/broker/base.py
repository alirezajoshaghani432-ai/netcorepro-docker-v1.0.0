"""
broker.base
===========
Broker abstraction layer.

Every broker integration (Mofid, simulator, future brokers) implements the
``BrokerAdapter`` interface. The execution engine only talks to this
interface, so swapping between the simulator and a live broker is a
configuration change - no engine code changes.

IMPORTANT
---------
Only officially documented broker APIs and authorized integration methods are
used. The Mofid adapter holds the correct integration *shape* (token auth,
order endpoints) and requires the official endpoint URL + credentials to be
provided by the broker before it can operate. It refuses to run with empty
endpoints instead of guessing URLs.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class BrokerError(Exception):
    """Base class for broker integration failures."""


class BrokerAuthError(BrokerError):
    """Authentication/token failures."""


class BrokerNetworkError(BrokerError):
    """Timeouts, DNS failures, connection resets."""


class BrokerRateLimitError(BrokerError):
    """Official rate limits hit - back off and retry later."""


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class BrokerOrderState(str, Enum):
    PENDING_NEW = "pending"          # accepted locally, not yet confirmed by broker
    SUBMITTED = "submitted"          # live on the exchange book
    PARTIAL = "partial"              # partially filled
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    FAILED = "failed"                # transport / unknown failure
    MODIFYING = "modifying"


@dataclass
class BrokerOrderRequest:
    symbol: str
    side: OrderSide
    price: int                       # TSE prices are integer Rial
    quantity: int
    order_type: str = "limit"        # limit | market (TSE supports limit mostly)
    validity: str = "day"            # day | ioc | gt

    def validate(self) -> None:
        if not self.symbol:
            raise BrokerError("symbol is required")
        if self.quantity <= 0:
            raise BrokerError("quantity must be positive")
        if self.price <= 0:
            raise BrokerError("price must be positive")


@dataclass
class BrokerOrderResult:
    ok: bool
    broker_order_id: Optional[str] = None
    state: BrokerOrderState = BrokerOrderState.FAILED
    message: str = ""
    api_response_ms: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class BrokerOrderStatus:
    broker_order_id: str
    state: BrokerOrderState
    filled_quantity: int = 0
    remaining_quantity: int = 0
    avg_fill_price: Optional[float] = None
    executed_price: Optional[int] = None
    message: str = ""
    api_response_ms: int = 0


@dataclass
class BrokerBalance:
    cash: float                      # total cash
    available: float                 # buying power
    blocked: float = 0.0             # reserved by open orders


@dataclass
class BrokerPosition:
    symbol: str
    quantity: int
    avg_price: float
    current_price: Optional[float] = None


@dataclass
class BrokerHealth:
    connected: bool
    authenticated: bool
    latency_ms: int = 0
    message: str = ""


class BrokerAdapter(ABC):
    """Abstract async broker interface - implemented by simulator & real brokers."""

    name: str = "abstract"

    @abstractmethod
    async def connect(self) -> BrokerHealth:
        """Establish session / authenticate. Must be idempotent."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Close session cleanly."""

    @abstractmethod
    async def health_check(self) -> BrokerHealth:
        """Cheap liveness probe used by the network monitor."""

    @abstractmethod
    async def get_balance(self) -> BrokerBalance:
        """Account cash balance."""

    @abstractmethod
    async def get_portfolio(self) -> List[BrokerPosition]:
        """Current holdings."""

    @abstractmethod
    async def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        """Submit a new order."""

    @abstractmethod
    async def cancel_order(self, broker_order_id: str) -> BrokerOrderResult:
        """Cancel an open order."""

    @abstractmethod
    async def modify_order(self, broker_order_id: str, price: Optional[int],
                           quantity: Optional[int]) -> BrokerOrderResult:
        """Modify price/quantity of an open order."""

    @abstractmethod
    async def get_order_status(self, broker_order_id: str) -> BrokerOrderStatus:
        """Fetch live order state incl. fills."""

    @property
    @abstractmethod
    def is_connected(self) -> bool: ...
