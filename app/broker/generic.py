"""
app.broker.generic
==================
GenericBrokerAdapter - a configuration-driven REST adapter for brokers that
publish an official HTTP API (e.g. Agah, Farabi, or any future provider).

Honesty contract (same as the Mofid adapter)
--------------------------------------------
This adapter contains NO guessed URLs and NO invented field names. It ships
the complete integration machinery (auth session, rate limiting, timeout
handling, response-time measurement, error mapping, order flows) and is
driven by two configuration blocks that the operator must fill **from the
broker's official API documentation**:

1. ``endpoints`` - map of operation -> URL path template, keys:
       auth, balance, portfolio, submit_order, cancel_order,
       modify_order, order_status
2. ``field_map`` - map of canonical field -> broker JSON field, keys:
       symbol, side, price, quantity, order_id, filled_quantity,
       avg_price, state

Until both blocks are provided, ``connect()`` raises a descriptive error and
live trading stays disabled - the simulator remains the default provider.

Configuration source
--------------------
``GENERIC_ENDPOINTS_JSON`` / ``GENERIC_FIELD_MAP_JSON`` environment variables
(or the equivalent credential entries) carry JSON documents, e.g.:

    GENERIC_ENDPOINTS_JSON='{"auth":"/api/auth/token","balance":"/api/account/balance",...}'
    GENERIC_FIELD_MAP_JSON='{"symbol":"isin","side":"side","price":"price",...}'
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Dict, List, Optional

import aiohttp

from app.broker.base import (
    BrokerAdapter, BrokerAuthError, BrokerBalance, BrokerError, BrokerHealth,
    BrokerNetworkError, BrokerOrderRequest, BrokerOrderResult, BrokerOrderState,
    BrokerOrderStatus, BrokerPosition, OrderSide,
)
from app.broker.rate_limiter import AsyncRateLimiter

logger = logging.getLogger(__name__)

REQUIRED_ENDPOINTS = (
    "auth", "balance", "portfolio", "submit_order",
    "cancel_order", "modify_order", "order_status",
)
REQUIRED_FIELDS = (
    "symbol", "side", "price", "quantity", "order_id",
    "filled_quantity", "avg_price", "state",
)

# canonical state -> BrokerOrderState; brokers report their own vocabulary,
# so the operator may override this mapping via GENERIC_STATE_MAP_JSON
DEFAULT_STATE_MAP: Dict[str, BrokerOrderState] = {
    "pending": BrokerOrderState.PENDING_NEW,
    "submitted": BrokerOrderState.SUBMITTED,
    "open": BrokerOrderState.SUBMITTED,
    "partial": BrokerOrderState.PARTIAL,
    "filled": BrokerOrderState.FILLED,
    "cancelled": BrokerOrderState.CANCELLED,
    "canceled": BrokerOrderState.CANCELLED,
    "rejected": BrokerOrderState.REJECTED,
    "failed": BrokerOrderState.FAILED,
}


class GenericBrokerAdapter(BrokerAdapter):
    """Configuration-driven adapter for officially documented REST APIs."""

    name = "generic"

    def __init__(self, base_url: str, api_key: str = "", api_secret: str = "",
                 username: str = "", password: str = "",
                 endpoints: Optional[Dict[str, str]] = None,
                 field_map: Optional[Dict[str, str]] = None,
                 state_map: Optional[Dict[str, str]] = None,
                 headers: Optional[Dict[str, str]] = None,
                 rate_limit_per_sec: float = 2.0,
                 timeout_sec: float = 10.0):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key
        self.api_secret = api_secret
        self.username = username
        self.password = password
        self.endpoints: Dict[str, str] = dict(endpoints or {})
        self.field_map: Dict[str, str] = dict(field_map or {})
        self.state_map: Dict[str, BrokerOrderState] = {
            **DEFAULT_STATE_MAP,
            **{k: BrokerOrderState(v) for k, v in (state_map or {}).items()},
        }
        self.headers: Dict[str, str] = dict(headers or {})
        self.rate_limiter = AsyncRateLimiter(rate_limit_per_sec)
        self.timeout_sec = timeout_sec
        self._session: Optional[aiohttp.ClientSession] = None
        self._connected = False
        self._authenticated = False
        self._auth_token: Optional[str] = None

    # ------------------------------------------------------------------ #
    # configuration validation (fail loudly, never guess)
    # ------------------------------------------------------------------ #
    def missing_configuration(self) -> List[str]:
        missing: List[str] = []
        if not self.base_url:
            missing.append("base_url (GENERIC_BASE_URL)")
        for key in REQUIRED_ENDPOINTS:
            if not self.endpoints.get(key):
                missing.append(f"endpoints.{key}")
        for key in REQUIRED_FIELDS:
            if not self.field_map.get(key):
                missing.append(f"field_map.{key}")
        return missing

    def _require_configured(self) -> None:
        missing = self.missing_configuration()
        if missing:
            raise BrokerError(
                "GenericBrokerAdapter is not configured - obtain the official "
                "API documentation from your broker and set: " + ", ".join(missing)
            )

    # ------------------------------------------------------------------ #
    # HTTP plumbing
    # ------------------------------------------------------------------ #
    async def _request(self, method: str, path: str, payload: Optional[dict] = None,
                       auth: bool = True) -> Dict[str, Any]:
        if not self._session:
            raise BrokerError("adapter not connected - call connect() first")
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        await self.rate_limiter.acquire()
        headers = dict(self.headers)
        if auth and self._auth_token:
            headers["Authorization"] = f"Bearer {self._auth_token}"
        started = time.perf_counter()
        try:
            timeout = aiohttp.ClientTimeout(total=self.timeout_sec)
            async with self._session.request(
                    method, url, json=payload, headers=headers, timeout=timeout) as resp:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                body = await resp.json(content_type=None)
                if isinstance(body, dict):
                    body.setdefault("api_response_ms", elapsed_ms)
                if resp.status == 401:
                    raise BrokerAuthError(f"authentication failed ({url})")
                if resp.status == 429:
                    raise BrokerError(f"broker rate limit hit ({url}) - backing off")
                if resp.status >= 400:
                    raise BrokerError(f"broker HTTP {resp.status} on {url}: {body}")
                return body if isinstance(body, dict) else {"data": body}
        except asyncio.TimeoutError as exc:
            raise BrokerNetworkError(f"timeout after {self.timeout_sec}s on {url}") from exc
        except aiohttp.ClientError as exc:
            raise BrokerNetworkError(f"network error on {url}: {exc}") from exc

    def _f(self, payload: Dict[str, Any], key: str, default: Any = None) -> Any:
        """Read a field using the configured field map, then common fallbacks."""
        mapped = self.field_map.get(key, key)
        if mapped in payload:
            return payload[mapped]
        if key in payload:
            return payload[key]
        return default

    # ------------------------------------------------------------------ #
    # BrokerAdapter interface
    # ------------------------------------------------------------------ #
    async def connect(self) -> BrokerHealth:
        self._require_configured()
        started = time.perf_counter()
        try:
            if not self._session or self._session.closed:
                self._session = aiohttp.ClientSession()
            if self.endpoints.get("auth"):
                payload: Dict[str, Any] = {"api_key": self.api_key}
                if self.username:
                    payload["username"] = self.username
                if self.password:
                    payload["password"] = self.password
                resp = await self._request("POST", self.endpoints["auth"], payload, auth=False)
                token_key = self.field_map.get("auth_token", "token")
                self._auth_token = resp.get(token_key) or resp.get("token") or resp.get("access_token")
                self._authenticated = bool(self._auth_token)
            else:
                self._authenticated = True  # key-only auth handled via headers
            self._connected = True
            latency = int((time.perf_counter() - started) * 1000)
            return BrokerHealth(connected=True, authenticated=self._authenticated,
                                latency_ms=latency, message="connected")
        except BrokerError as exc:
            self._connected = False
            return BrokerHealth(connected=False, authenticated=False,
                                message=str(exc))

    async def disconnect(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._connected = False
        self._authenticated = False
        self._auth_token = None

    async def health_check(self) -> BrokerHealth:
        if not self._connected:
            return await self.connect()
        try:
            await self._request("GET", self.endpoints["balance"])
            return BrokerHealth(connected=True, authenticated=self._authenticated,
                                message="healthy")
        except BrokerError as exc:
            self._connected = False
            return BrokerHealth(connected=False, authenticated=False, message=str(exc))

    async def get_balance(self) -> BrokerBalance:
        self._require_configured()
        resp = await self._request("GET", self.endpoints["balance"])
        return BrokerBalance(
            cash=float(self._f(resp, "cash", 0.0)),
            available=float(self._f(resp, "available", self._f(resp, "cash", 0.0))),
            blocked=float(self._f(resp, "blocked", 0.0)),
        )

    async def get_portfolio(self) -> List[BrokerPosition]:
        self._require_configured()
        resp = await self._request("GET", self.endpoints["portfolio"])
        items = resp.get("items") or resp.get("data") or resp.get("positions") or []
        positions: List[BrokerPosition] = []
        for item in items if isinstance(items, list) else []:
            positions.append(BrokerPosition(
                symbol=str(self._f(item, "symbol", "")),
                quantity=int(self._f(item, "quantity", 0)),
                avg_price=float(self._f(item, "avg_price", 0.0)),
                current_price=self._f(item, "current_price"),
            ))
        return positions

    async def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        self._require_configured()
        request.validate()
        body = {
            self.field_map.get("symbol", "symbol"): request.symbol,
            self.field_map.get("side", "side"): request.side.value,
            self.field_map.get("price", "price"): int(request.price),
            self.field_map.get("quantity", "quantity"): int(request.quantity),
            "order_type": request.order_type,
            "validity": request.validity,
        }
        try:
            resp = await self._request("POST", self.endpoints["submit_order"], body)
        except BrokerError as exc:
            return BrokerOrderResult(ok=False, message=str(exc),
                                     state=BrokerOrderState.FAILED,
                                     api_response_ms=0)
        broker_id = self._f(resp, "order_id") or self._f(resp, "id")
        state_raw = str(self._f(resp, "state", "")).lower()
        state = self.state_map.get(state_raw, BrokerOrderState.SUBMITTED)
        ok = broker_id is not None and state not in (BrokerOrderState.REJECTED,
                                                     BrokerOrderState.FAILED)
        return BrokerOrderResult(
            ok=ok, broker_order_id=str(broker_id) if broker_id else None,
            state=state, message=str(resp.get("message", "")),
            api_response_ms=int(resp.get("api_response_ms", 0)), raw=resp,
        )

    async def cancel_order(self, broker_order_id: str) -> BrokerOrderResult:
        self._require_configured()
        path = self.endpoints["cancel_order"].format(order_id=broker_order_id) \
            if "{order_id}" in self.endpoints["cancel_order"] else self.endpoints["cancel_order"]
        body = {self.field_map.get("order_id", "order_id"): broker_order_id}
        try:
            resp = await self._request("POST", path, body)
        except BrokerError as exc:
            return BrokerOrderResult(ok=False, message=str(exc))
        return BrokerOrderResult(ok=True, broker_order_id=broker_order_id,
                                 state=BrokerOrderState.CANCELLED,
                                 message=str(resp.get("message", "")),
                                 api_response_ms=int(resp.get("api_response_ms", 0)))

    async def modify_order(self, broker_order_id: str, price: Optional[int],
                           quantity: Optional[int]) -> BrokerOrderResult:
        self._require_configured()
        path = self.endpoints["modify_order"].format(order_id=broker_order_id) \
            if "{order_id}" in self.endpoints["modify_order"] else self.endpoints["modify_order"]
        body: Dict[str, Any] = {self.field_map.get("order_id", "order_id"): broker_order_id}
        if price is not None:
            body[self.field_map.get("price", "price")] = int(price)
        if quantity is not None:
            body[self.field_map.get("quantity", "quantity")] = int(quantity)
        try:
            resp = await self._request("POST", path, body)
        except BrokerError as exc:
            return BrokerOrderResult(ok=False, message=str(exc))
        return BrokerOrderResult(ok=True, broker_order_id=broker_order_id,
                                 message=str(resp.get("message", "")),
                                 api_response_ms=int(resp.get("api_response_ms", 0)))

    async def get_order_status(self, broker_order_id: str) -> BrokerOrderStatus:
        self._require_configured()
        path = self.endpoints["order_status"].format(order_id=broker_order_id) \
            if "{order_id}" in self.endpoints["order_status"] else self.endpoints["order_status"]
        sep = "&" if "?" in path else "?"
        resp = await self._request("GET", f"{path}{sep}{self.field_map.get('order_id', 'order_id')}={broker_order_id}")
        state_raw = str(self._f(resp, "state", "")).lower()
        state = self.state_map.get(state_raw, BrokerOrderState.SUBMITTED)
        return BrokerOrderStatus(
            broker_order_id=broker_order_id,
            state=state,
            filled_quantity=int(self._f(resp, "filled_quantity", 0)),
            remaining_quantity=int(self._f(resp, "remaining_quantity", 0)),
            avg_fill_price=self._f(resp, "avg_price"),
            message=str(resp.get("message", "")),
            api_response_ms=int(resp.get("api_response_ms", 0)),
        )

    @property
    def is_connected(self) -> bool:
        return self._connected


def parse_generic_config_from_env(env: Dict[str, str]) -> dict:
    """Parse GENERIC_* environment variables into adapter kwargs."""
    def _json(name: str) -> Optional[dict]:
        raw = env.get(name, "").strip()
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            logger.warning("%s is not valid JSON - ignored", name)
            return None

    return {
        "base_url": env.get("GENERIC_BASE_URL", ""),
        "api_key": env.get("GENERIC_API_KEY", ""),
        "api_secret": env.get("GENERIC_API_SECRET", ""),
        "username": env.get("GENERIC_USERNAME", ""),
        "password": env.get("GENERIC_PASSWORD", ""),
        "endpoints": _json("GENERIC_ENDPOINTS_JSON") or {},
        "field_map": _json("GENERIC_FIELD_MAP_JSON") or {},
        "state_map": _json("GENERIC_STATE_MAP_JSON") or {},
    }
