"""
Integration tests: REST API + full simulation scenarios.

The API test harness runs the engine asyncio loop in a background thread
(exactly like main.py) and exercises endpoints via Flask's test client.
The shared ``app_ctx`` fixture lives in tests/conftest.py.
"""
from __future__ import annotations

import asyncio
import threading

import pytest


@pytest.fixture()
def client(app_ctx):
    """Flask test client + running engine loop in a background thread.

    The client wraps the werkzeug test client and automatically performs the
    CSRF double-submit handshake for every mutating request (matching the
    production app factory behavior).
    """
    from app.routes.api import api as api_bp

    loop = asyncio.new_event_loop()
    app_ctx.loop = loop
    starter = threading.Thread(target=loop.run_forever, daemon=True)
    starter.start()

    import secrets
    from flask import Flask
    app = Flask(__name__)
    app.config["APP_CTX"] = app_ctx
    app.config["SECRET_KEY"] = secrets.token_hex(16)
    app.register_blueprint(api_bp)
    from app.services.csrf import install_csrf
    install_csrf(app)

    class ApiClient:
        """Test client with automatic X-CSRF-Token injection."""

        def __init__(self, inner):
            self.inner = inner
            self._token = None

        def _csrf(self):
            if not self._token:
                resp = self.inner.get("/api/csrf")
                self._token = resp.get_json()["token"]
            return self._token

        def _inject(self, kw):
            headers = dict(kw.pop("headers", None) or {})
            headers.setdefault("X-CSRF-Token", self._csrf())
            kw["headers"] = headers

        def get(self, path, **kw):
            return self.inner.get(path, **kw)

        def post(self, path, **kw):
            self._inject(kw)
            return self.inner.post(path, **kw)

        def put(self, path, **kw):
            self._inject(kw)
            return self.inner.put(path, **kw)

        def delete(self, path, **kw):
            self._inject(kw)
            return self.inner.delete(path, **kw)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    yield ApiClient(app.test_client())

    loop.call_soon_threadsafe(loop.stop)
    import time as _time
    deadline = _time.monotonic() + 5
    while loop.is_running() and _time.monotonic() < deadline:
        _time.sleep(0.01)
    loop.close()


def _login(client):
    resp = client.post("/api/login", json={"username": "admin", "password": "Secret!123"})
    assert resp.status_code == 200
    assert resp.get_json()["ok"]


class TestAuthEndpoints:
    def test_login_success(self, client):
        resp = client.post("/api/login", json={"username": "admin", "password": "Secret!123"})
        assert resp.get_json()["ok"]
        assert "session_token" in (resp.headers.get("Set-Cookie") or "")

    def test_login_failure(self, client):
        resp = client.post("/api/login", json={"username": "admin", "password": "wrong"})
        assert resp.status_code == 401

    def test_me_requires_auth(self, client):
        resp = client.get("/api/me")
        assert resp.status_code == 401

    def test_summary_requires_auth(self, client):
        resp = client.get("/api/summary")
        assert resp.status_code == 401


class TestDashboardEndpoints:
    def test_summary_ok(self, client, add_stock):
        _login(client)
        resp = client.get("/api/summary")
        data = resp.get_json()
        assert data["ok"]
        assert "capital" in data and "engine" in data

    def test_stocks_crud(self, client):
        _login(client)
        payload = {"symbol": "فولاد", "target_quantity": 100, "order_price": 13500,
                   "allocated_amount": 2_000_000, "execution_time": "08:45:00"}
        resp = client.post("/api/stocks", json=payload)
        assert resp.get_json()["ok"]
        # duplicate symbol rejected
        resp = client.post("/api/stocks", json=payload)
        assert resp.status_code == 400
        # invalid config rejected
        bad = {**payload, "execution_time": "99:99:99", "symbol": "شپنا"}
        resp = client.post("/api/stocks", json=bad)
        assert resp.status_code == 400

        resp = client.get("/api/stocks")
        stocks = resp.get_json()["stocks"]
        assert len(stocks) == 1
        sid = stocks[0]["id"]

        resp = client.put(f"/api/stocks/{sid}", json={"order_price": 13600})
        assert resp.get_json()["ok"]

        resp = client.post(f"/api/stocks/{sid}/toggle")
        assert resp.get_json()["enabled"] is False

        resp = client.delete(f"/api/stocks/{sid}")
        assert resp.get_json()["ok"]

    def test_bot_start_stop(self, client, add_stock):
        _login(client)
        add_stock("فولاد", execution_time="23:59:00")  # far future: no immediate submit
        resp = client.post("/api/bot/start", json={"mode": "simulation"})
        assert resp.get_json()["ok"]
        resp = client.post("/api/bot/stop")
        assert resp.get_json()["ok"]

    def test_broker_test_endpoint(self, client):
        _login(client)
        resp = client.post("/api/broker/test")
        data = resp.get_json()
        assert data["ok"] and data["connected"]

    def test_manual_buy_validation(self, client):
        _login(client)
        resp = client.post("/api/orders/manual-buy",
                           json={"symbol": "فولاد", "price": -5, "quantity": 10})
        assert resp.status_code == 400

    def test_scenarios_endpoint(self, client):
        _login(client)
        resp = client.post("/api/scenarios/run")
        data = resp.get_json()
        assert data["ok"]
        assert data["total"] == 11
        # all 11 scenarios must pass against the full stack
        assert data["failed"] == 0, [r for r in data["results"] if not r["passed"]]

    def test_export_csv(self, client):
        _login(client)
        resp = client.get("/api/reports/export?kind=orders&format=csv")
        assert resp.status_code == 200
        assert "فولاد" in resp.data.decode("utf-8-sig") or "شناسه" in resp.data.decode("utf-8-sig")
