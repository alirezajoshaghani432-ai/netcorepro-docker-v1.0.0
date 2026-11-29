"""
tests.fake_mts_server
=====================
A faithful in-process fake of Mofid's EasyTrader MTS API + Bourse View
gateway, used by the test-suite so the REAL ``MofidAdapter`` code runs
end-to-end (auth, submit, modify, cancel, fills, errors) with zero network
access and zero credentials.

Protocol shapes mirror the captured live traffic:
  POST /core/api/v2/order          -> {isSuccessful, id, ...} or omsError
  PUT  /core/api/v2/order          -> modify (parentId replaces row)
  DELETE /core/api/v2/delete-order -> cancel by orderId
  GET  /core/api/order             -> {orders: [...]}
  GET  /easy/api/money             -> {t2, t1, t0, block, balance, ...}
  GET  /easy/api/account/server-time/{ms} -> {serverTimestamp}
  POST /symbols/api/symbols/all    -> {symbols: [...]}
  POST /symbols/api/marketdata/v2  -> [row, ...]

The fake enforces:
  * Bearer JWT present + not expired (401 otherwise)
  * OMS code 13021 when two submits arrive closer than 0.32 s
  * OMS code 8702 outside 08:45-12:30 Tehran
  * OMS code 8006 below 5,000,000 Rial minimum
  * orderState lifecycle: InOmsQueue(28) -> OnBoard(6) -> fills -> Executed(20)
"""
from __future__ import annotations

import json
import time
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from aiohttp import web

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

TEST_TOKEN_PAYLOAD = {"sub": "demo-user", "exp": int(time.time()) + 3600, "iss": "fake-mts"}


def make_test_jwt(exp_offset_s: int = 3600) -> str:
    """A structurally valid RS256-looking JWT (signature not verified by us)."""
    import base64

    def b64(obj: Dict[str, Any]) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    header = {"alg": "RS256", "typ": "JWT"}
    payload = {"sub": "demo-user", "iat": int(time.time()),
               "exp": int(time.time()) + exp_offset_s}
    return f"{b64(header)}.{b64(payload)}.fakesignature-fakesignature-fakesignature"


OMS_INTERVAL = 13021
OMS_WINDOW = 8702
OMS_MIN_VALUE = 8006

SYMBOLS = [
    {"symbolIsin": "IRO1FOLD0001", "symbolName": "فولاد", "title": "فولاد", "isActive": True,
     "buyRatio": 0.003712, "sellRatio": 0.0088},
    {"symbolIsin": "IRO1MSMI0001", "symbolName": "فملی", "title": "فملی", "isActive": True,
     "buyRatio": 0.003712, "sellRatio": 0.0088},
    {"symbolIsin": "IRO1PNES0001", "symbolName": "شپنا", "title": "شپنا", "isActive": True,
     "buyRatio": 0.003712, "sellRatio": 0.0088},
]


class FakeMTSState:
    """Mutable account/order state shared by the HTTP handlers."""

    def __init__(self, valid_token: str, now_fn: Callable[[], float] = time.time):
        self.valid_token = valid_token
        self.now_fn = now_fn
        self.lock = threading.Lock()
        self.orders: List[Dict[str, Any]] = []
        self.next_id = 1001
        self.cash_t2 = 1_000_000_000        # 1 milliard Rial
        self.block = 0
        self.last_submit_ts: float = 0.0
        self.window_override: Optional[Tuple[int, int]] = None   # Tehran hour/min for tests
        self.fill_script: List[int] = []    # per-order quantities to fill, then OnBoard
        self.submit_counter = 0

    # -- helpers ---------------------------------------------------------- #
    def tehran_now(self) -> datetime:
        if self.window_override is not None:
            h, m = self.window_override
            base = datetime.now(TEHRAN_TZ)
            return base.replace(hour=h, minute=m, second=0, microsecond=0)
        return datetime.now(TEHRAN_TZ)

    def in_window(self) -> bool:
        n = self.tehran_now()
        return (8, 45) <= (n.hour, n.minute) <= (12, 30)

    def _make_order(self, body: Dict[str, Any], parent_id: Optional[str] = None) -> Dict[str, Any]:
        order = dict(body.get("order") or body.get("modifyOrder") or body)
        oid = str(self.next_id)
        self.next_id += 1
        order["id"] = oid
        order["orderState"] = 28                      # InOmsQueue
        order["orderStateStr"] = "InOmsQueue"
        order["executedQuantity"] = 0
        order["trades"] = []
        order["parentId"] = parent_id
        return order

    def advance_fills(self, order_id: Optional[str] = None) -> None:
        """Apply scripted fills: move OnBoard orders toward Executed."""
        with self.lock:
            for row in self.orders:
                if order_id is not None and str(row.get("id")) != str(order_id):
                    continue
                if row.get("orderState") == 28:
                    row["orderState"] = 6
                    row["orderStateStr"] = "OnBoard"
                if row.get("orderState") in (6, 8) and self.fill_script:
                    qty = self.fill_script.pop(0)
                    row["executedQuantity"] = int(row.get("executedQuantity") or 0) + qty
                    row["trades"].append({"quantity": qty, "price": row.get("price"), "isCancel": False})
                    remaining = int(row["quantity"]) - int(row["executedQuantity"])
                    if remaining <= 0:
                        row["orderState"] = 20
                        row["orderStateStr"] = "OrderExecuted"
                    else:
                        row["orderState"] = 8
                        row["orderStateStr"] = "PartiallyExecution"


def _json(data: Any, status: int = 200) -> web.Response:
    return web.json_response(data, status=status)


def _auth_ok(request: web.Request, state: FakeMTSState) -> bool:
    header = request.headers.get("authorization") or ""
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if token != state.valid_token:
        return False
    # exp check
    try:
        import base64
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        return int(payload.get("exp") or 0) > time.time()
    except Exception:
        return False


def build_app(state: FakeMTSState) -> web.Application:
    app = web.Application()
    routes = web.RouteTableDef()

    @routes.get("/easy/api/account/server-time/{ms}")
    async def server_time(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        return _json({"serverTimestamp": int(time.time() * 1000)})

    @routes.get("/easy/api/money")
    async def money(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        with state.lock:
            return _json({
                "t2": state.cash_t2, "buyPowerT2": state.cash_t2,
                "t1": state.cash_t2, "t0": state.cash_t2,
                "block": state.block,
                "balance": state.cash_t2 - state.block,
            })

    @routes.post("/symbols/api/symbols/all")
    async def symbols_all(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        return _json({"symbols": SYMBOLS})

    @routes.post("/symbols/api/marketdata/v2")
    async def marketdata(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        body = await request.json()
        rows = []
        for isin in body or []:
            sym = next((s for s in SYMBOLS if s["symbolIsin"] == isin), None)
            if sym:
                rows.append({
                    "symbolIsin": isin, "symbolName": sym["symbolName"],
                    "last": 25850, "close": 25850, "open": 26000,
                    "buyRatio": sym["buyRatio"], "sellRatio": sym["sellRatio"],
                    "maxAllowed": 28440, "minAllowed": 23300,
                })
        return _json(rows)

    @routes.post("/core/api/v2/order")
    async def submit(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        body = await request.json()
        order = body.get("order") or {}
        now_mono = time.monotonic()
        with state.lock:
            # OMS validations in the same order the real gateway applies them
            if state.last_submit_ts and now_mono - state.last_submit_ts < 0.32:
                return _json({"isSuccessful": False, "omsError": [
                    {"code": OMS_INTERVAL, "name": "OrderInterval",
                     "error": "ساعت مجاز ثبت سفارش نیست"}]})
            state.last_submit_ts = now_mono
            if not state.in_window():
                return _json({"isSuccessful": False, "omsError": [
                    {"code": OMS_WINDOW, "name": "OrderWindow",
                     "error": "اجازه فعالیت نمی‌دهد"}]})
            total = int(order.get("price") or 0) * int(order.get("quantity") or 0)
            if total < 5_000_000:
                return _json({"isSuccessful": False, "omsError": [
                    {"code": OMS_MIN_VALUE, "name": "MinOrderValue",
                     "error": "حداقل ارزش سفارش"}]})
            if int(order.get("quantity") or 0) <= 0 or int(order.get("price") or 0) <= 0:
                return _json({"isSuccessful": False, "message": "invalid order fields"})
            row = state._make_order(body)
            state.orders.append(row)
            if order.get("side") == 0:  # buy blocks cash
                state.block += int(order.get("totalValue") or total)
            state.submit_counter += 1
        return _json({"isSuccessful": True, "id": row["id"], "order": row})

    @routes.put("/core/api/v2/order")
    async def modify(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        body = await request.json()
        mod = body.get("modifyOrder") or {}
        parent_id = str(mod.get("parentId") or mod.get("orderId") or "")
        with state.lock:
            target = next((o for o in state.orders if str(o.get("id")) == parent_id), None)
            if target is None:
                return _json({"isSuccessful": False, "message": "order not found"})
            if target.get("orderState") not in (0, 6, 8, 10, 11, 19, 28, 29):
                return _json({"isSuccessful": False, "message": "order not editable"})
            # replace remainder: mark parent modified, spawn child
            target["orderState"] = 1
            target["orderStateStr"] = "Modify"
            child = state._make_order({"order": {**mod, "id": None}}, parent_id=parent_id)
            child["price"] = int(mod.get("price") or target["price"])
            child["quantity"] = int(mod.get("quantity") or target["quantity"])
            state.orders.append(child)
        return _json({"isSuccessful": True, "id": child["id"]})

    @routes.delete("/core/api/v2/delete-order")
    async def cancel(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        body = await request.json()
        oid = str(body.get("orderId") or "")
        with state.lock:
            target = next((o for o in state.orders if str(o.get("id")) == oid), None)
            if target is None:
                return _json({"isSuccessful": False, "message": "order not found"})
            if target.get("orderState") not in (0, 6, 8, 2, 10, 11, 19, 28, 29):
                return _json({"isSuccessful": False, "message": "order not deletable"})
            if target.get("side") == 0:  # release blocked cash
                state.block -= int(target.get("totalValue") or 0)
            target["orderState"] = 3
            target["orderStateStr"] = "Cancel"
        return _json({"isSuccessful": True})

    @routes.get("/core/api/order")
    async def orders(request: web.Request) -> web.Response:
        if not _auth_ok(request, state):
            return _json({"message": "unauthorized"}, 401)
        with state.lock:
            return _json({"orders": [dict(o) for o in state.orders]})

    app.add_routes(routes)
    return app


class FakeMTSServer:
    """Runs the fake on a random localhost port inside pytest (async)."""

    def __init__(self, state: FakeMTSState):
        self.state = state
        self.app = build_app(state)
        self.runner: Optional[web.AppRunner] = None
        self.port = 0

    async def start(self) -> str:
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{self.port}"

    async def stop(self) -> None:
        if self.runner:
            await self.runner.cleanup()
