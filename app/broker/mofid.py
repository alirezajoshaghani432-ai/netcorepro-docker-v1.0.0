"""
broker.mofid
============
Mofid Securities (کارگزاری مفید) adapter — EasyTrader MTS protocol.

This is a complete, working implementation of the HTTP protocol that Mofid's
"سامانه معاملات آنلاین / EasyTrader" web application (d.easytrader.ir) uses.
The protocol was captured from live browser traffic (October–November 2026)
and cross-validated against two independent open-source implementations
(github.com/hosseiin1993/AutoTrade-MofidBroker and github.com/Hesvm/easytrader-mcp).

WHAT IS IMPLEMENTED (verified protocol)
---------------------------------------
Trading API  (base: https://api-mts.orbis.easytrader.ir, Bearer JWT):
  GET  /easy/api/account/server-time/{ms}     broker clock (serverTimestamp)
  GET  /easy/api/money                        cash / buying power (t2, t1, t0 ...)
  GET  /core/api/order                        today's order rows
  POST /core/api/v2/order                     submit new order   {order: {...}}
  PUT  /core/api/v2/order                     modify open order  {modifyOrder: {...}}
  DELETE /core/api/v2/delete-order            cancel order       {orderId, orderFrom}
  POST /symbols/api/symbols/all               instrument list    {"hash": "null"}
  POST /symbols/api/marketdata/v2             live market rows   [isin, ...]

Market data API (base: https://bv.emofid.com/gateway, public, see
``app.broker.mofid_market``) — quotes, order book, candles, symbol search.

AUTHENTICATION
--------------
The MTS API authenticates with the Bearer JWT of an EasyTrader browser
session. Mofid does not publish an official REST API with API keys for
retail clients, so the token must come from a logged-in session:

  * MOFID_JWT          - paste the ``Authorization: Bearer …`` header value
                         from the browser DevTools of a logged-in
                         d.easytrader.ir session (see docs/MOFID_INTEGRATION.md),
  * MOFID_JWT_FILE     - path to a file that holds the same token
                         (kept under data/, git-ignored),
  * (optional) Playwright-assisted login: run
                         ``python -m app.broker.mofid_login`` to open a real
                         browser, log in with MOFID_USERNAME / MOFID_PASSWORD
                         and harvest + store the token automatically.

The adapter parses the JWT ``exp`` claim, warns before expiry, maps HTTP 401
to a clear "token expired" error, and NEVER sends orders when the trading
window is closed or the order value is below the TSE minimum (5,000,000 Rial)
unless explicitly overridden in configuration.

Honest disclosure: this protocol is *unofficial* (not a broker-published API).
It can change without notice. The simulator remains the default provider;
switch with BROKER_PROVIDER=mofid only when you accept that risk.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

from app.broker.base import (
    BrokerAdapter, BrokerAuthError, BrokerBalance, BrokerError, BrokerHealth,
    BrokerNetworkError, BrokerOrderRequest, BrokerOrderResult, BrokerOrderState,
    BrokerOrderStatus, BrokerPosition, BrokerRateLimitError, OrderSide,
)
from app.broker.rate_limiter import AsyncRateLimiter

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Protocol constants (captured from live EasyTrader traffic, 2026-10/11)
# --------------------------------------------------------------------------- #
API_BASE = "https://api-mts.orbis.easytrader.ir"
WEB_ORIGIN = "https://d.easytrader.ir"

SERVER_TIME_PATH = "/easy/api/account/server-time/{ms}"
MONEY_PATH = "/easy/api/money"
ORDER_LIST_PATH = "/core/api/order"
ORDER_SUBMIT_PATH = "/core/api/v2/order"        # POST submit / PUT modify
ORDER_DELETE_PATH = "/core/api/v2/delete-order"  # DELETE cancel
SYMBOLS_ALL_PATH = "/symbols/api/symbols/all"    # POST {"hash": "null"}
MARKETDATA_PATH = "/symbols/api/marketdata/v2"   # POST [isin, ...]

SIDE_BUY = 0
SIDE_SELL = 1
ORDER_MODEL_TYPE = 1
ORDER_FROM = 34                 # EasyTrader 2.6.1 buy-ticket capture
VALIDITY_TYPE_DAY = 0

MIN_NOTIONAL_RIAL = 5_000_000   # TSE standard-market minimum (EasyTrader check)
DEFAULT_BUY_COMMISSION = 0.003712
DEFAULT_SELL_COMMISSION = 0.0088
SUBMIT_INTERVAL_FLOOR_S = 0.32  # OMS code 13021 otherwise
READ_TIMEOUT_MS = 10_000
MIN_TOKEN_LEN = 64

# Tehran fixed time (Iran abolished DST in 2022)
TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

ORDER_WINDOW_OPEN = (8, 45)     # 08:45 Tehran
ORDER_WINDOW_CLOSE = (12, 30)   # 12:30 Tehran

# OMS error codes observed in the captured traffic
OMS_CODE_ORDER_INTERVAL = 13021
OMS_CODE_ORDER_WINDOW = 8702
OMS_CODE_GROUP_INACTIVE = 11000
OMS_CODE_MIN_ORDER_VALUE = 8006
OMS_CODES_NOT_OPEN = frozenset({OMS_CODE_ORDER_WINDOW, OMS_CODE_GROUP_INACTIVE})

OMS_MESSAGE_FA = {
    OMS_CODE_ORDER_INTERVAL: "فاصله بین ثبت سفارش‌ها رعایت نشده است (حداقل ۰٫۳۲ ثانیه)",
    OMS_CODE_ORDER_WINDOW: "ساعت مجاز ثبت سفارش نیست (پنجره بازار: ۰۸:۴۵ تا ۱۲:۳۰)",
    OMS_CODE_GROUP_INACTIVE: "گروه معاملاتی فعال نیست",
    OMS_CODE_MIN_ORDER_VALUE: "حداقل ارزش سفارش ۵٬۰۰۰٬۰۰۰ ریال است",
}

# orderState codes from the EasyTrader web app
ORDER_STATE_NONE = 0
ORDER_STATE_ERROR = 2
ORDER_STATE_CANCEL = 3
ORDER_STATE_ON_BOARD = 6
ORDER_STATE_PARTIALLY = 8
ORDER_STATE_ON_CANCELING = 9
ORDER_STATE_ON_MODIFY_BOARD = 19
ORDER_STATE_EXECUTED = 20
ORDER_STATE_IN_OMS_QUEUE = 28
ORDER_STATE_OPEN = 29

ORDER_STATE_NAMES = {
    0: "None", 1: "Modify", 2: "Error", 3: "Cancel", 4: "CancelBySurveillance",
    5: "Done", 6: "OnBoard", 7: "OnSending", 8: "PartiallyExecution",
    9: "OnCanceling", 10: "OnCancelError", 11: "OnModifyError", 12: "DeleteByBroker",
    13: "Expired", 14: "PartiallyExecutedAndExpired", 15: "PartiallyExecutedAndModified",
    16: "OnModifying", 17: "DeleteByNsc", 18: "CancelByBroker", 19: "OnModifyBoard",
    20: "OrderExecuted", 24: "CancelOrderConfirmed", 28: "InOmsQueue", 29: "Open",
    35: "PartiallyExecutedAndError", 36: "PartiallyExecutedAndCanceled",
    40: "DeleteBySupervisor",
}

OPEN_ORDER_STATES = frozenset({0, 6, 8, 10, 11, 19, 28, 29})
DELETABLE_ORDER_STATES = OPEN_ORDER_STATES | {2}
CANCELLED_ORDER_STATES = frozenset({3, 4, 12, 13, 14, 17, 18, 24, 36, 40})
EXECUTED_ORDER_STATES = frozenset({20})
PARTIAL_ORDER_STATES = frozenset({8, 14, 15, 35, 36})
TRANSITION_ORDER_STATES = frozenset({1, 9, 16})  # modify / cancel in flight

BUY_POWER_KEYS = ("t2", "buyPowerT2", "buyPowerT1", "t1", "t0", "buyPowerT0")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def format_create_datetime(n: datetime) -> str:
    """EasyTrader's en-US style: ``MM/DD/YYYY, H:MM:SS AM/PM`` (no leading-zero hour)."""
    h12 = n.hour % 12 or 12
    ampm = "AM" if n.hour < 12 else "PM"
    return f"{n.month:02d}/{n.day:02d}/{n.year}, {h12}:{n.minute:02d}:{n.second:02d} {ampm}"


def order_total_value(*, side: OrderSide, price: int, quantity: int, commission: float) -> int:
    if side is OrderSide.BUY:
        return round(price * quantity * (1 + commission))
    return round(price * quantity * (1 - commission))


def buying_power(money: Dict[str, Any]) -> Optional[int]:
    """EasyTrader ticket uses t2 as buying power; fall back through known keys."""
    if not isinstance(money, dict):
        return None
    for key in BUY_POWER_KEYS:
        value = money.get(key)
        if isinstance(value, (int, float)) and value:
            return int(value)
    return 0


def parse_oms_error(resp: Any) -> Optional[Dict[str, Any]]:
    """Extract ``{code, name, message}`` from an MTS error envelope."""
    if not isinstance(resp, dict):
        return None
    errs = resp.get("omsError") or resp.get("errors")
    first = errs[0] if isinstance(errs, list) and errs and isinstance(errs[0], dict) else None
    top = resp.get("message") or resp.get("error")
    if first is None and not top and resp.get("isSuccessful") is not False:
        return None
    code = None
    message = str(top or "")
    if first is not None:
        try:
            code = int(first.get("code"))
        except (TypeError, ValueError):
            code = None
        message = str(first.get("error") or first.get("message") or message)
    return {"code": code, "message": message}


def jwt_expiry(token: str) -> Optional[int]:
    """Unix-seconds ``exp`` claim of an EasyTrader JWT (RS256, 3 segments)."""
    import base64
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return None
        pad = "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
        exp = payload.get("exp")
        return int(exp) if exp else None
    except Exception:
        return None


def load_jwt_from_config(jwt: str, jwt_file: str) -> str:
    """Resolve the token from an env value or a file (env wins)."""
    token = (jwt or "").strip()
    if token:
        return token
    path = (jwt_file or "").strip()
    if path:
        try:
            return Path.read_text_text(path)
        except FileNotFoundError:
            raise BrokerAuthError(
                f"MOFID_JWT_FILE does not exist: {path}"
            )
    return ""


class Path:
    """Tiny path helper kept local so broker module stays dependency-free."""

    @staticmethod
    def read_text_text(path: str) -> str:
        from pathlib import Path as _P
        return _P(path).read_text(encoding="utf-8").strip()


def map_mts_state(order_state: Optional[int], filled: int, quantity: int) -> BrokerOrderState:
    """Map an MTS orderState code (plus fill info) onto the internal state enum."""
    if order_state in EXECUTED_ORDER_STATES:
        return BrokerOrderState.FILLED
    if quantity and filled >= quantity and (order_state is None or order_state in OPEN_ORDER_STATES):
        return BrokerOrderState.FILLED
    if order_state in PARTIAL_ORDER_STATES:
        return BrokerOrderState.PARTIAL
    if order_state in CANCELLED_ORDER_STATES:
        return BrokerOrderState.CANCELLED
    if order_state == ORDER_STATE_ERROR:
        return BrokerOrderState.REJECTED
    if order_state in TRANSITION_ORDER_STATES:
        return BrokerOrderState.MODIFYING
    if order_state in OPEN_ORDER_STATES:
        return BrokerOrderState.SUBMITTED
    return BrokerOrderState.SUBMITTED


# --------------------------------------------------------------------------- #
# low-level HTTP client
# --------------------------------------------------------------------------- #
class MofidMTSClient:
    """Async HTTP client for the EasyTrader MTS API (Bearer JWT auth)."""

    def __init__(
        self,
        token: str,
        base_url: str = API_BASE,
        web_origin: str = WEB_ORIGIN,
        timeout_sec: float = 10.0,
        min_submit_interval: float = SUBMIT_INTERVAL_FLOOR_S,
    ):
        token = (token or "").strip()
        if not token:
            raise BrokerAuthError(
                "توکن احراز هویت مفید خالی است. MOFID_JWT را تنظیم کنید "
                "(راهنما: docs/MOFID_INTEGRATION.md)"
            )
        if len(token) < MIN_TOKEN_LEN:
            raise BrokerAuthError(
                f"توکن مفید کوتاه‌تر از حد انتظار است ({len(token)} < {MIN_TOKEN_LEN}) - "
                "مقدار کامل Bearer را کپی کنید"
            )
        self.token = token
        self.base_url = (base_url or API_BASE).rstrip("/")
        self.web_origin = (web_origin or WEB_ORIGIN).rstrip("/")
        self.min_submit_interval = max(0.0, float(min_submit_interval))
        self._timeout = aiohttp.ClientTimeout(total=timeout_sec)
        self._session: Optional[aiohttp.ClientSession] = None
        self._last_submit_at: float | None = None
        self._submit_lock = asyncio.Lock()
        self._symbols_cache: List[Dict[str, Any]] | None = None

    # -- session ---------------------------------------------------------- #
    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _headers(self, content_type: bool = False) -> Dict[str, str]:
        headers = {
            "authorization": f"Bearer {self.token}",
            "accept": "application/json, text/plain, */*",
            "accept-language": "fa",
            "origin": self.web_origin,
            "referer": f"{self.web_origin}/",
            "user-agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
        }
        if content_type:
            headers["content-type"] = "application/json"
        return headers

    # -- core request ------------------------------------------------------ #
    async def request(
        self,
        method: str,
        path: str,
        json_body: Any = None,
        _retry: int = 2,
    ) -> Any:
        session = await self._ensure_session()
        headers = self._headers(content_type=json_body is not None and method.upper() != "GET")
        url = f"{self.base_url}{path}"
        try:
            async with session.request(method, url, json=json_body, headers=headers) as resp:
                status = resp.status
                text = await resp.text()
                if status == 401:
                    raise BrokerAuthError(
                        "توکن مفید منقضی یا نامعتبر است (HTTP 401) - "
                        "توکن جدید از سامانه EasyTrader بگیرید"
                    )
                if status == 429:
                    raise BrokerRateLimitError("محدودیت نرخ درخواست کارگزار (HTTP 429)")
                if status >= 500 and _retry > 0:
                    await asyncio.sleep(1.0)
                    return await self.request(method, path, json_body, _retry - 1)
                snippet = (text or "")[:200].replace("\n", " ")
                if status >= 400:
                    if "waf" in snippet.lower() or "<html" in snippet.lower():
                        raise BrokerNetworkError(
                            f"HTTP {status}: پاسخ WAF/HTML (چالش ضدربات). "
                            "درخواست از مرورگر واقعی باید ارسال شود یا IP بررسی شود"
                        )
                    raise BrokerError(f"HTTP {status}: {snippet}")
                if (text or "").lstrip().startswith("<"):
                    raise BrokerNetworkError(
                        "پاسخ HTML/WAF به‌جای JSON - احتمالاً چالش ضدربات فعال شده است"
                    )
                return json.loads(text)
        except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
            raise BrokerNetworkError(f"{type(exc).__name__}: {exc}") from exc

    # -- verified endpoints ------------------------------------------------ #
    async def server_timestamp(self) -> int:
        data = await self.request(
            "GET", SERVER_TIME_PATH.format(ms=int(time.time() * 1000))
        )
        ts = data.get("serverTimestamp") if isinstance(data, dict) else None
        if not ts:
            raise BrokerError(f"server-time بدون serverTimestamp: {str(data)[:120]}")
        return int(ts)

    async def all_symbols(self, force: bool = False) -> List[Dict[str, Any]]:
        if self._symbols_cache is not None and not force:
            return self._symbols_cache
        data = await self.request("POST", SYMBOLS_ALL_PATH, json_body={"hash": "null"})
        symbols = data.get("symbols") if isinstance(data, dict) else None
        if not symbols:
            raise BrokerError("پاسخ symbols/all فهرست symbols ندارد")
        self._symbols_cache = symbols
        return symbols

    async def find_symbol(self, name: str) -> Dict[str, Any]:
        target = (name or "").strip()
        for sym in await self.all_symbols():
            if (sym.get("symbolName") or "").strip() == target or (sym.get("title") or "").strip() == target:
                return sym
        raise BrokerError(f"نماد {name!r} در فهرست کارگزار یافت نشد")

    async def market_data(self, isin: str) -> Dict[str, Any]:
        data = await self.request("POST", MARKETDATA_PATH, json_body=[isin])
        if isinstance(data, list):
            for row in data:
                if row.get("symbolIsin") == isin:
                    return row
        raise BrokerError(f"marketdata ردیفی برای {isin} برنگرداند")

    async def money(self) -> Dict[str, Any]:
        data = await self.request("GET", MONEY_PATH)
        if not isinstance(data, dict):
            raise BrokerError(f"پاسخ money شیء JSON نیست: {str(data)[:120]}")
        return data

    async def list_orders(self) -> List[Dict[str, Any]]:
        data = await self.request("GET", ORDER_LIST_PATH)
        orders = data.get("orders") if isinstance(data, dict) else None
        if orders is None:
            raise BrokerError(f"پاسخ order فهرست orders ندارد: {str(data)[:120]}")
        return orders

    async def submit_order_raw(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        async with self._submit_lock:
            waited = 0.0
            if self._last_submit_at is not None and self.min_submit_interval > 0:
                gap = time.monotonic() - self._last_submit_at
                if gap < self.min_submit_interval:
                    waited = self.min_submit_interval - gap
                    await asyncio.sleep(waited)
            self._last_submit_at = time.monotonic()
        return await self.request("POST", ORDER_SUBMIT_PATH, json_body=payload)

    async def modify_order_raw(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return await self.request("PUT", ORDER_SUBMIT_PATH, json_body=payload)

    async def cancel_order_raw(self, order_id: str, order_from: int = ORDER_FROM) -> Dict[str, Any]:
        if not order_id:
            raise BrokerError("لغو سفارش نیاز به orderId دارد")
        return await self.request(
            "DELETE", ORDER_DELETE_PATH,
            json_body={"orderId": str(order_id), "orderFrom": order_from},
        )


# --------------------------------------------------------------------------- #
# BrokerAdapter implementation
# --------------------------------------------------------------------------- #
@dataclass
class MofidAdapterConfig:
    """Everything the adapter needs, resolved from Settings by the factory."""

    jwt: str = ""
    jwt_file: str = ""
    api_base_url: str = API_BASE
    web_origin: str = WEB_ORIGIN
    allow_outside_window: bool = False
    enforce_min_notional: bool = True
    order_from: int = ORDER_FROM
    buy_commission: float = DEFAULT_BUY_COMMISSION
    sell_commission: float = DEFAULT_SELL_COMMISSION
    marketdata_commission: bool = True     # use buyRatio/sellRatio from marketdata/v2
    timeout_sec: float = 10.0
    min_submit_interval: float = SUBMIT_INTERVAL_FLOOR_S
    rate_limit_per_sec: float = 2.0
    now_fn: Any = None   # Optional[Callable[[], datetime]] - test hook for Tehran time


class MofidAdapter(BrokerAdapter):
    """Complete Mofid EasyTrader adapter (MTS protocol)."""

    name = "mofid"

    def __init__(self, config: MofidAdapterConfig):
        self.config = config
        self._client: Optional[MofidMTSClient] = None
        self._rate_limiter = AsyncRateLimiter(config.rate_limit_per_sec, burst=2)
        self._connected = False
        self._authenticated = False
        self._clock_offset_ms: float = 0.0
        self._clock_synced_at: float = 0.0
        self._token_exp: Optional[int] = None

    # ------------------------------------------------------------------ #
    # token / clock
    # ------------------------------------------------------------------ #
    def _resolve_token(self) -> str:
        return load_jwt_from_config(self.config.jwt, self.config.jwt_file)

    def _expire_warning(self) -> None:
        if self._token_exp and self._token_exp - time.time() < 600:
            logger.warning(
                "توکن مفید تا %d دقیقه دیگر منقضی می‌شود - پیش از ادامه، توکن جدید بگیرید",
                max(0, int((self._token_exp - time.time()) / 60)),
            )

    async def _ensure_client(self) -> MofidMTSClient:
        if self._client is None:
            token = self._resolve_token()
            self._client = MofidMTSClient(
                token=token,
                base_url=self.config.api_base_url,
                web_origin=self.config.web_origin,
                timeout_sec=self.config.timeout_sec,
                min_submit_interval=self.config.min_submit_interval,
            )
            self._token_exp = jwt_expiry(token)
        self._expire_warning()
        return self._client

    async def sync_clock(self) -> int:
        """Broker wall clock → offset used for createDateTime payloads."""
        client = await self._ensure_client()
        local_ms = time.time() * 1000.0
        server_ms = await client.server_timestamp()
        self._clock_offset_ms = server_ms - local_ms
        self._clock_synced_at = time.monotonic()
        logger.info("ساعت سرور مفید همگام شد (اختلاف %+.0f ms)", self._clock_offset_ms)
        return server_ms

    def _tehran_now(self) -> datetime:
        """Server-anchored Tehran time (falls back to local clock + TZ)."""
        if self.config.now_fn is not None:
            return self.config.now_fn()
        if self._clock_synced_at and time.monotonic() - self._clock_synced_at > 300:
            # opportunistically re-sync in the background; keep last offset
            self._clock_synced_at = time.monotonic()
            asyncio.ensure_future(self._resync_quietly())
        ts = (time.time() * 1000.0 + self._clock_offset_ms) / 1000.0
        return datetime.fromtimestamp(ts, TEHRAN_TZ)

    async def _resync_quietly(self) -> None:
        try:
            await self.sync_clock()
        except BrokerError as exc:
            logger.warning("همگام‌سازی مجدد ساعت کارگزار ناموفق: %s", exc)

    @staticmethod
    def window_state(now: Optional[datetime] = None) -> Tuple[bool, str]:
        """(open?, human message) for the 08:45–12:30 Tehran order window."""
        n = now or datetime.now(TEHRAN_TZ)
        open_t = n.replace(hour=ORDER_WINDOW_OPEN[0], minute=ORDER_WINDOW_OPEN[1], second=0, microsecond=0)
        close_t = n.replace(hour=ORDER_WINDOW_CLOSE[0], minute=ORDER_WINDOW_CLOSE[1], second=0, microsecond=0)
        if open_t <= n <= close_t:
            return True, "پنجره معاملاتی باز است"
        return False, (
            f"خارج از پنجره معاملاتی ({ORDER_WINDOW_OPEN[0]:02d}:{ORDER_WINDOW_OPEN[1]:02d}"
            f"–{ORDER_WINDOW_CLOSE[0]:02d}:{ORDER_WINDOW_CLOSE[1]:02d} تهران)"
        )

    def _preflight_order(self, request: BrokerOrderRequest, commission: float) -> None:
        request.validate()
        if self.config.enforce_min_notional and request.price * request.quantity < MIN_NOTIONAL_RIAL:
            raise BrokerError(
                f"ارزش سفارش کمتر از حداقل بازار است ({MIN_NOTIONAL_RIAL:,} ریال)"
            )
        if not self.config.allow_outside_window:
            open_, msg = self.window_state(self._tehran_now())
            if not open_:
                raise BrokerError(f"{msg} (allow_outside_window=False)")

    # ------------------------------------------------------------------ #
    # BrokerAdapter interface
    # ------------------------------------------------------------------ #
    async def connect(self) -> BrokerHealth:
        started = time.monotonic()
        try:
            client = await self._ensure_client()
            await self.sync_clock()
            # cheap read-only probe proves the JWT works
            await client.money()
            self._connected = True
            self._authenticated = True
            latency = int((time.monotonic() - started) * 1000)
            exp = self._token_exp
            msg = "احراز هویت موفق"
            if exp:
                msg += f" - توکن تا {datetime.fromtimestamp(exp, TEHRAN_TZ):%Y-%m-%d %H:%M} تهران معتبر است"
            return BrokerHealth(True, True, latency, msg)
        except BrokerError as exc:
            self._connected = False
            self._authenticated = False
            return BrokerHealth(False, False, int((time.monotonic() - started) * 1000), str(exc))

    async def disconnect(self) -> None:
        if self._client:
            await self._client.close()
        self._client = None
        self._connected = False
        self._authenticated = False

    @property
    def is_connected(self) -> bool:
        return self._connected and self._client is not None

    async def health_check(self) -> BrokerHealth:
        started = time.monotonic()
        try:
            client = await self._ensure_client()
            await client.server_timestamp()
            self._connected = True
            self._authenticated = True
            return BrokerHealth(True, True, int((time.monotonic() - started) * 1000),
                                "پاسخ سرور مفید سالم است")
        except BrokerError as exc:
            return BrokerHealth(False, self._authenticated,
                                int((time.monotonic() - started) * 1000), str(exc))

    async def get_balance(self) -> BrokerBalance:
        client = await self._ensure_client()
        await self._rate_limiter.acquire()
        money = await client.money()
        power = buying_power(money)
        total = money.get("balance") or money.get("total") or power or 0
        blocked = money.get("block") or 0
        return BrokerBalance(cash=float(total), available=float(power or 0), blocked=float(blocked or 0))

    async def get_portfolio(self) -> List[BrokerPosition]:
        """Holdings tracked locally from executed fills.

        The verified MTS protocol exposes cash and orders; an equity-positions
        endpoint is NOT part of the captured traffic, so inventing one would be
        unsafe. The app's own order/trade ledger (SQLite) remains the source of
        truth for positions - identical to the simulator behavior.
        """
        raise BrokerError(
            "پوزیشن کارگزار از پروتکل MTS در دسترس نیست - پورتفو از دفاتر داخلی ربات محاسبه می‌شود"
        )

    async def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        started = time.monotonic()
        try:
            client = await self._ensure_client()
            await self._rate_limiter.acquire()

            symbol = await client.find_symbol(request.symbol)
            isin = str(symbol.get("symbolIsin") or "")
            symbol_name = str(symbol.get("symbolName") or request.symbol)
            if not isin:
                raise BrokerError(f"ISIN نماد {request.symbol} در پاسخ کارگزار خالی است")

            commission = self.config.buy_commission if request.side is OrderSide.BUY \
                else self.config.sell_commission
            if self.config.marketdata_commission:
                try:
                    md = await client.market_data(isin)
                    ratio = md.get("buyRatio") if request.side is OrderSide.BUY \
                        else (md.get("sellRatio") or md.get("sellCommission"))
                    if ratio:
                        commission = float(ratio)
                except BrokerError as exc:
                    logger.warning("نرخ کارمزد از marketdata نیامد، مقدار پیش‌فرض: %s", exc)

            self._preflight_order(request, commission)

            payload = {
                "order": {
                    "price": int(request.price),
                    "quantity": int(request.quantity),
                    "side": SIDE_BUY if request.side is OrderSide.BUY else SIDE_SELL,
                    "validityType": VALIDITY_TYPE_DAY,
                    "createDateTime": format_create_datetime(self._tehran_now()),
                    "commission": commission,
                    "symbolIsin": isin,
                    "symbolName": symbol_name,
                    "orderModelType": ORDER_MODEL_TYPE,
                    "totalValue": order_total_value(
                        side=request.side, price=request.price,
                        quantity=request.quantity, commission=commission,
                    ),
                    "orderFrom": self.config.order_from,
                }
            }
            resp = await client.submit_order_raw(payload)

            err = parse_oms_error(resp)
            latency = int((time.monotonic() - started) * 1000)
            if err and resp.get("isSuccessful") is not True:
                code = err.get("code")
                msg = OMS_MESSAGE_FA.get(code) or err.get("message") or "سفارش پذیرفته نشد"
                state = BrokerOrderState.REJECTED
                if code == OMS_CODE_ORDER_INTERVAL:
                    state = BrokerOrderState.FAILED
                logger.warning("سفارش مفید رد شد (code=%s): %s", code, msg)
                return BrokerOrderResult(False, None, state, msg, latency, resp)

            order_id = str(resp.get("id") or resp.get("orderId") or "")
            if resp.get("isSuccessful") is False and not order_id:
                return BrokerOrderResult(False, None, BrokerOrderState.REJECTED,
                                         "کارگزار سفارش را نپذیرفت", latency, resp)
            logger.info("سفارش مفید ثبت شد: id=%s %s %s×%s @%s",
                        order_id, symbol_name, request.side.value,
                        request.quantity, request.price)
            return BrokerOrderResult(True, order_id or None, BrokerOrderState.SUBMITTED,
                                     "سفارش در صف بازار قرار گرفت", latency, resp)
        except BrokerError as exc:
            return BrokerOrderResult(False, None, BrokerOrderState.FAILED, str(exc),
                                     int((time.monotonic() - started) * 1000))

    async def cancel_order(self, broker_order_id: str) -> BrokerOrderResult:
        started = time.monotonic()
        try:
            client = await self._ensure_client()
            await self._rate_limiter.acquire()
            resp = await client.cancel_order_raw(broker_order_id, self.config.order_from)
            err = parse_oms_error(resp)
            latency = int((time.monotonic() - started) * 1000)
            if err and resp.get("isSuccessful") is not True:
                code = err.get("code")
                return BrokerOrderResult(False, broker_order_id, BrokerOrderState.FAILED,
                                         OMS_MESSAGE_FA.get(code) or err.get("message") or "لغو ناموفق",
                                         latency, resp)
            return BrokerOrderResult(True, broker_order_id, BrokerOrderState.CANCELLED,
                                     "درخواست لغو ثبت شد", latency, resp)
        except BrokerError as exc:
            return BrokerOrderResult(False, broker_order_id, BrokerOrderState.FAILED, str(exc),
                                     int((time.monotonic() - started) * 1000))

    async def modify_order(self, broker_order_id: str, price: Optional[int],
                           quantity: Optional[int]) -> BrokerOrderResult:
        started = time.monotonic()
        try:
            client = await self._ensure_client()
            await self._rate_limiter.acquire()

            # fetch the original row so the modify payload keeps isin/name/side
            row = None
            for item in await client.list_orders():
                rid = str((item.get("order") or item).get("id") or item.get("orderId") or "")
                if rid == str(broker_order_id):
                    row = item.get("order") or item
                    break
            if row is None:
                raise BrokerError(f"سفارش {broker_order_id} در فهرست امروز یافت نشد")

            old_price = int(row.get("price") or 0)
            old_qty = int(row.get("quantity") or 0)
            side_code = int(row.get("side") or 0)
            isin = str(row.get("symbolIsin") or "")
            name = str(row.get("symbolName") or "")
            new_price = int(price) if price is not None else old_price
            new_qty = int(quantity) if quantity is not None else old_qty
            commission = float(row.get("commission") or 0) or (
                self.config.buy_commission if side_code == SIDE_BUY else self.config.sell_commission)

            self._preflight_order(BrokerOrderRequest(
                symbol=name or isin,
                side=OrderSide.BUY if side_code == SIDE_BUY else OrderSide.SELL,
                price=new_price, quantity=max(new_qty, 1),
            ), commission)

            n = self._tehran_now()
            h12 = n.hour % 12 or 12
            ampm = "AM" if n.hour < 12 else "PM"
            body = {
                "modifyOrder": {
                    "price": new_price,
                    "quantity": new_qty,
                    "side": side_code,
                    "validityType": int(row.get("validityType") or VALIDITY_TYPE_DAY),
                    "createDateTime": f"{n.month:02d}/{n.day:02d}/{n.year}, {h12}:{n.minute:02d}:{n.second:02d} {ampm}",
                    "commission": commission,
                    "symbolIsin": isin,
                    "symbolName": name,
                    "orderModelType": ORDER_MODEL_TYPE,
                    "totalValue": round(new_price * new_qty * (1 + commission)) if side_code == SIDE_BUY
                    else round(new_price * new_qty * (1 - commission)),
                    "orderFrom": self.config.order_from,
                    "id": None,
                    "parentId": str(broker_order_id),
                }
            }
            resp = await client.modify_order_raw(body)
            err = parse_oms_error(resp)
            latency = int((time.monotonic() - started) * 1000)
            if err and resp.get("isSuccessful") is not True:
                code = err.get("code")
                return BrokerOrderResult(False, broker_order_id, BrokerOrderState.FAILED,
                                         OMS_MESSAGE_FA.get(code) or err.get("message") or "اصلاح ناموفق",
                                         latency, resp)
            return BrokerOrderResult(True, broker_order_id, BrokerOrderState.MODIFYING,
                                     "درخواست اصلاح ثبت شد", latency, resp)
        except BrokerError as exc:
            return BrokerOrderResult(False, broker_order_id, BrokerOrderState.FAILED, str(exc),
                                     int((time.monotonic() - started) * 1000))

    async def get_order_status(self, broker_order_id: str) -> BrokerOrderStatus:
        client = await self._ensure_client()
        await self._rate_limiter.acquire()
        for item in await client.list_orders():
            row = item.get("order") if isinstance(item.get("order"), dict) else item
            rid = str(row.get("id") or row.get("orderId") or item.get("id") or item.get("orderId") or "")
            if rid != str(broker_order_id):
                continue
            filled = 0
            for key in ("executedQuantity", "ExecutedQuantity", "volumeDone"):
                try:
                    v = int(row.get(key) or 0)
                except (TypeError, ValueError):
                    v = 0
                filled = max(filled, v)
            trades = row.get("trades")
            if isinstance(trades, list):
                traded = sum(int(t.get("quantity") or 0) for t in trades
                             if isinstance(t, dict) and not t.get("isCancel"))
                filled = max(filled, traded)
            quantity = int(row.get("quantity") or 0)
            state = map_mts_state(
                int(row["orderState"]) if row.get("orderState") is not None else None,
                filled, quantity,
            )
            prices = [float(t.get("price") or 0) for t in (row.get("trades") or [])
                      if isinstance(t, dict) and not t.get("isCancel")]
            avg_price = (sum(p * q for p, q in
                             zip(prices, [int(t.get("quantity") or 0) for t in (row.get("trades") or [])
                                          if isinstance(t, dict) and not t.get("isCancel")])) / filled
                         if filled and prices else None)
            return BrokerOrderStatus(
                broker_order_id=broker_order_id,
                state=state,
                filled_quantity=filled,
                remaining_quantity=max(quantity - filled, 0),
                avg_fill_price=avg_price,
                message=ORDER_STATE_NAMES.get(
                    int(row["orderState"]) if row.get("orderState") is not None else -1, ""),
            )
        raise BrokerError(f"سفارش {broker_order_id} در فهرست امروز یافت نشد")

    # ------------------------------------------------------------------ #
    # extras used by the dashboard / connection test
    # ------------------------------------------------------------------ #
    async def account_snapshot(self) -> Dict[str, Any]:
        """Everything the dashboard broker tab needs in one call."""
        health = await self.health_check()
        exp = self._token_exp
        open_, window_msg = self.window_state(self._tehran_now())
        snapshot: Dict[str, Any] = {
            "provider": self.name,
            "healthy": health.connected,
            "authenticated": health.authenticated,
            "latency_ms": health.latency_ms,
            "message": health.message,
            "window_open": open_,
            "window_message": window_msg,
            "token_expires_at": datetime.fromtimestamp(exp, TEHRAN_TZ).isoformat() if exp else None,
            "token_minutes_left": max(0, int((exp - time.time()) / 60)) if exp else None,
            "clock_offset_ms": round(self._clock_offset_ms),
        }
        if health.connected:
            try:
                balance = await self.get_balance()
                snapshot.update({
                    "balance_cash": balance.cash,
                    "balance_available": balance.available,
                    "balance_blocked": balance.blocked,
                })
                client = await self._ensure_client()
                snapshot["open_orders"] = len(await client.list_orders())
            except BrokerError as exc:
                snapshot["error"] = str(exc)
        return snapshot
