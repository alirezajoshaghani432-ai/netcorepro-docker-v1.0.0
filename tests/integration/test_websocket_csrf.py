"""Integration: CSRF protection, SocketIO realtime layer, restart recovery,
notification center and the v2 reporting endpoints."""
from __future__ import annotations

import asyncio
import threading

import pytest


@pytest.fixture()
def full_client(app_ctx):
    """Full application factory (Flask + SocketIO + CSRF) with test clients."""
    from app.services.app_factory import create_app

    loop = asyncio.new_event_loop()
    app_ctx.loop = loop
    starter = threading.Thread(target=loop.run_forever, daemon=True)
    starter.start()

    app, socketio = create_app(app_ctx)
    yield app.test_client(), socketio, app_ctx

    loop.call_soon_threadsafe(loop.stop)
    import time as _time
    deadline = _time.monotonic() + 5
    while loop.is_running() and _time.monotonic() < deadline:
        _time.sleep(0.01)
    loop.close()


def _login(client):
    resp = client.get("/api/csrf")
    token = resp.get_json()["token"]
    resp = client.post("/api/login", json={"username": "admin", "password": "Secret!123"},
                       headers={"X-CSRF-Token": token})
    assert resp.status_code == 200
    return token


class TestCsrfProtection:
    def test_mutating_request_without_token_rejected(self, full_client):
        client, _socketio, _ctx = full_client
        resp = client.post("/api/login", json={"username": "admin", "password": "Secret!123"})
        assert resp.status_code == 403

    def test_mutating_request_with_wrong_token_rejected(self, full_client):
        client, _socketio, _ctx = full_client
        resp = client.post("/api/login", json={"username": "admin", "password": "Secret!123"},
                           headers={"X-CSRF-Token": "wrong-token"})
        assert resp.status_code == 403

    def test_csrf_endpoint_issues_cookie(self, full_client):
        client, _socketio, _ctx = full_client
        resp = client.get("/api/csrf")
        assert resp.get_json()["ok"]
        assert "csrf_token=" in (resp.headers.get("Set-Cookie") or "")

    def test_get_requests_do_not_need_csrf(self, full_client):
        client, _socketio, _ctx = full_client
        assert client.get("/api/me").status_code == 401  # auth, not CSRF
        assert client.get("/api/csrf").status_code == 200

    def test_login_with_valid_csrf_token(self, full_client):
        client, _socketio, _ctx = full_client
        assert _login(client) is not None


class TestSocketIOLayer:
    def test_unauthenticated_socket_rejected(self, full_client):
        client, socketio, _ctx = full_client
        ws = socketio.test_client(app=client.application, flask_test_client=client)
        assert not ws.is_connected()

    def test_authenticated_socket_welcomed(self, full_client):
        client, socketio, _ctx = full_client
        _login(client)
        ws = socketio.test_client(app=client.application, flask_test_client=client)
        assert ws.is_connected()
        received = ws.get_received()
        assert any(e["name"] == "welcome" for e in received)

    def test_event_bus_broadcasts_notifications(self, full_client):
        client, socketio, ctx = full_client
        _login(client)
        ws = socketio.test_client(app=client.application, flask_test_client=client)
        ctx.events.notify("warning", "تست اعلان", "پیام زنده", source="tests")
        received = ws.get_received()
        notes = [e for e in received if e["name"] == "notification"]
        assert notes and notes[0]["args"][0]["title"] == "تست اعلان"
        # and it is persisted for the notification center
        rows = ctx.db.list_notifications()
        assert any(n["title"] == "تست اعلان" for n in rows)

    def test_event_bus_emits_order_updates(self, full_client):
        client, socketio, ctx = full_client
        _login(client)
        ws = socketio.test_client(app=client.application, flask_test_client=client)
        ctx.events.emit("order_update", {"id": 1, "status": "submitted"})
        received = ws.get_received()
        assert any(e["name"] == "order_update" for e in received)


class TestRestartRecovery:
    def test_simulation_mode_resumes(self, app_ctx):
        from app.engine.engine import ExecutionEngine
        from app.engine.models import ExecutionMode

        engine = ExecutionEngine(app_ctx.db, app_ctx.broker, app_ctx.orders,
                                 app_ctx.capital, app_ctx.portfolio, None,
                                 app_ctx.settings)
        app_ctx.db.set_meta("bot_state", "running")
        app_ctx.db.set_meta("bot_mode", "simulation")
        result = engine.resume_from_restart()
        assert result["resumed"] is True and result["state"] == "running"

    def test_live_mode_never_auto_resumes(self, app_ctx):
        from app.engine.engine import ExecutionEngine

        engine = ExecutionEngine(app_ctx.db, app_ctx.broker, app_ctx.orders,
                                 app_ctx.capital, app_ctx.portfolio, None,
                                 app_ctx.settings)
        app_ctx.db.set_meta("bot_state", "running")
        app_ctx.db.set_meta("bot_mode", "live")
        result = engine.resume_from_restart()
        assert result["resumed"] is False
        assert app_ctx.db.get_meta("bot_state") == "stopped"
        actions = [a["action"] for a in app_ctx.db.list_audit()]
        assert "restart.live_not_auto_resumed" in actions

    def test_emergency_state_survives_restart(self, app_ctx):
        from app.engine.engine import EngineState, ExecutionEngine

        engine = ExecutionEngine(app_ctx.db, app_ctx.broker, app_ctx.orders,
                                 app_ctx.capital, app_ctx.portfolio, None,
                                 app_ctx.settings)
        app_ctx.db.set_meta("bot_state", "emergency")
        result = engine.resume_from_restart()
        assert result["state"] == "emergency"
        assert engine.state == EngineState.EMERGENCY
        assert engine.orders.emergency_stop_active

    def test_open_orders_retracked_from_db(self, app_ctx):
        from app.engine.engine import ExecutionEngine

        engine = ExecutionEngine(app_ctx.db, app_ctx.broker, app_ctx.orders,
                                 app_ctx.capital, app_ctx.portfolio, None,
                                 app_ctx.settings)
        oid = app_ctx.db.insert_order({"symbol": "فولاد", "side": "buy",
                                       "price": 100.0, "quantity": 10,
                                       "status": "submitted",
                                       "broker_order_id": "B-1"})
        result = engine.resume_from_restart()
        assert result["state"] == "stopped"
        assert engine.orders.get_tracked(oid) is not None


class TestV2Endpoints:
    def test_reports_period_and_pnl(self, full_client):
        client, _socketio, ctx = full_client
        _login(client)
        token = client.get("/api/csrf").get_json()["token"]
        oid = ctx.db.insert_order({"symbol": "فولاد", "side": "buy",
                                   "price": 1000.0, "quantity": 10,
                                   "status": "filled", "filled_quantity": 10,
                                   "avg_fill_price": 1000.0})
        ctx.db.add_trade(oid, "فولاد", "buy", 1000.0, 10, 15.0)

        resp = client.get("/api/reports/period?kind=daily")
        assert resp.status_code == 200 and resp.get_json()["ok"]
        resp = client.get("/api/reports/per-symbol")
        assert resp.get_json()["ok"]
        resp = client.get("/api/reports/pnl")
        data = resp.get_json()
        # buy-only history: no sells yet -> realized stays 0; fee lands in fees_total
        assert data["ok"] and data["realized_total"] == 0.0
        assert data["fees_total"] == 15.0
        assert data["open_lots"][0]["quantity"] == 10

        resp = client.get("/api/reports/period?kind=hourly")
        assert resp.status_code == 400

    def test_notifications_flow(self, full_client):
        client, _socketio, ctx = full_client
        token = _login(client)
        ctx.db.add_notification("info", "پیام داشبورد", "")
        resp = client.get("/api/notifications")
        data = resp.get_json()
        assert data["ok"] and data["unread"] >= 1
        resp = client.post("/api/notifications/read", json={},
                           headers={"X-CSRF-Token": token})
        assert resp.get_json()["unread"] == 0

    def test_workers_endpoint(self, full_client):
        client, _socketio, _ctx = full_client
        _login(client)
        resp = client.get("/api/bot/workers")
        data = resp.get_json()
        assert data["ok"] and data["state"] == "stopped"

    def test_settings_update_roundtrip(self, full_client):
        client, _socketio, ctx = full_client
        token = _login(client)
        resp = client.post("/api/settings",
                           json={"order_poll_interval_sec": 1.5},
                           headers={"X-CSRF-Token": token})
        assert resp.get_json()["ok"]
        assert ctx.settings.order_poll_interval_sec == 1.5
        assert ctx.db.get_meta("setting.order_poll_interval_sec") == "1.5"
        # invalid values rejected
        resp = client.post("/api/settings",
                           json={"api_response_warn_ms": -5},
                           headers={"X-CSRF-Token": token})
        assert resp.status_code == 400

    def test_users_management(self, full_client):
        client, _socketio, ctx = full_client
        token = _login(client)
        resp = client.post("/api/users",
                           json={"username": "operator1", "password": "OpPass123",
                                 "role": "operator"},
                           headers={"X-CSRF-Token": token})
        assert resp.get_json()["ok"]
        resp = client.get("/api/users")
        users = {u["username"]: u for u in resp.get_json()["users"]}
        assert users["operator1"]["role"] == "operator"
        # duplicate rejected
        resp = client.post("/api/users",
                           json={"username": "operator1", "password": "OpPass123",
                                 "role": "viewer"},
                           headers={"X-CSRF-Token": token})
        assert resp.status_code == 400

    def test_backup_endpoint_sqlite(self, full_client):
        client, _socketio, ctx = full_client
        token = _login(client)
        resp = client.post("/api/backups/run", json={},
                           headers={"X-CSRF-Token": token})
        data = resp.get_json()
        assert data["ok"] and data["path"].endswith(".db")
