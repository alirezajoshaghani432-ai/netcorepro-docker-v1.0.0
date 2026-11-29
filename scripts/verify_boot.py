#!/usr/bin/env python3
"""End-to-end boot verification for the v2 dashboard + engine."""
import asyncio
import http.cookiejar
import json
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

PROJECT = Path("/home/z/my-project/tehran_trading_bot")
BASE = "http://127.0.0.1:5000"

PAGES = ["/dashboard", "/stocks", "/orders", "/engine", "/capital", "/portfolio",
         "/broker", "/network", "/history", "/pnl", "/reports", "/security",
         "/settings", "/logs"]


def http_call(method, path, data=None, opener=None, headers=None):
    req = urllib.request.Request(BASE + path, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(data).encode()
    try:
        resp = opener.open(req, timeout=30)
    except urllib.error.HTTPError as exc:  # expected on the CSRF-rejection check
        resp = exc
    body = resp.read().decode()
    try:
        return resp.status if hasattr(resp, "status") else resp.code, json.loads(body)
    except json.JSONDecodeError:
        return resp.status if hasattr(resp, "status") else resp.code, body


def main() -> int:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    # 1) CSRF handshake
    status, csrf = http_call("GET", "/api/csrf", opener=opener)
    assert status == 200 and csrf.get("token"), "csrf endpoint failed"
    token = csrf["token"]
    print("[1] CSRF handshake OK")

    # 2) login with default admin
    status, data = http_call("POST", "/api/login",
                             {"username": "admin", "password": "ChangeMe!123"},
                             opener=opener, headers={"X-CSRF-Token": token})
    assert status == 200 and data.get("ok"), f"login failed: {data}"
    print("[2] Login OK (admin)")

    # 3) CSRF rejection without token
    status, data = http_call("POST", "/api/bot/start", {"mode": "simulation"},
                             opener=opener)
    assert status == 403, f"CSRF guard failed: {status}"
    print("[3] CSRF guard rejects tokenless POST: OK")

    # 4) all 14 pages render
    for page in PAGES:
        req = urllib.request.Request(BASE + page)
        resp = opener.open(req, timeout=30)
        html = resp.read().decode()
        assert resp.status == 200 and "sidebar" in html, f"page broken: {page}"
    print(f"[4] All {len(PAGES)} dashboard pages render OK")

    # 5) summary + stocks
    status, data = http_call("GET", "/api/summary", opener=opener)
    assert data["ok"] and "capital" in data
    status, data = http_call("GET", "/api/stocks", opener=opener)
    assert data["ok"] and len(data["stocks"]) == 3, "expected 3 demo symbols"
    print(f"[5] Summary OK, 3 symbols configured: {[s['symbol'] for s in data['stocks']]}")

    # 6) start bot in simulation
    status, data = http_call("POST", "/api/bot/start", {"mode": "simulation"},
                             opener=opener, headers={"X-CSRF-Token": token})
    recovered = (not data.get("ok") and "already running" in (data.get("message") or ""))
    if recovered:
        # restart-recovery restored the previous running state (spec #17)
        status2, st = http_call("GET", "/api/bot/status", opener=opener)
        assert st["engine"]["state"] == "running", "recovery did not restore running state"
        print("[6] Restart recovery resumed running state: OK")
    else:
        assert data.get("ok"), f"bot start failed: {data}"
        print(f"[6] Bot started: {data['message']}")

    # 7) manual buy (fills through simulator). The scheduled execution may
    # already hold an open buy for this symbol - the duplicate-order guard
    # must then refuse it (that refusal is itself a verification).
    status, data = http_call("POST", "/api/orders/manual-buy",
                             {"symbol": "شپنا", "price": 9600, "quantity": 100},
                             opener=opener, headers={"X-CSRF-Token": token})
    duplicate_guarded = (not data.get("ok")
                         and "Open buy order already exists" in (data.get("message") or ""))
    if duplicate_guarded:
        print("[7] Duplicate-order guard refused second buy for شپنا: OK")
    else:
        assert data.get("ok"), f"manual buy failed: {data}"
        oid = data["order"]["id"]
        print(f"[7] Manual buy submitted (order #{oid})")

    status, data = http_call("GET", "/api/orders", opener=opener)
    open_buys = [o for o in data["orders"]
                 if o["side"] == "buy" and o["status"] in ("pending", "submitted", "partial", "modifying")]
    assert open_buys, "expected at least one open buy order from scheduled execution"
    oid = open_buys[0]["id"]
    print(f"    open orders tracked: {[o['symbol'] for o in open_buys]}")

    # wait for fill
    deadline = time.time() + 30
    order_status = None
    while time.time() < deadline:
        status, data = http_call("GET", "/api/orders", opener=opener)
        row = next(o for o in data["orders"] if o["id"] == oid)
        order_status = row["status"]
        if order_status in ("filled", "partial", "rejected", "failed", "cancelled"):
            break
        time.sleep(1)
    assert order_status in ("filled", "partial"), f"order not filled: {order_status}"
    print(f"[8] Order reached status={order_status}")

    # 8) notifications + reports + workers endpoints
    for path in ("/api/notifications", "/api/reports/period?kind=daily",
                 "/api/reports/per-symbol", "/api/reports/pnl",
                 "/api/bot/workers", "/api/broker/info", "/api/settings",
                 "/api/network"):
        status, data = http_call("GET", path, opener=opener)
        assert status == 200 and data.get("ok"), f"endpoint failed: {path}"
    print("[9] New v2 endpoints OK (notifications/reports/workers/settings/network)")

    # 9) graceful stop
    status, data = http_call("POST", "/api/bot/stop", {}, opener=opener,
                             headers={"X-CSRF-Token": token})
    assert data.get("ok"), f"stop failed: {data}"
    print("[10] Bot stopped gracefully")

    print("\nALL BOOT VERIFICATIONS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
