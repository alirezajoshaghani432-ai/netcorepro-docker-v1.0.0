"""REST endpoints: bot lifecycle & emergency controls."""
from __future__ import annotations

from flask import jsonify, request

from app.engine.models import ExecutionMode
from app.routes.api.helpers import _ctx, _run_coro, api, api_error, require_perm
from app.security.auth import AuthError


@api.post("/bot/start")
def bot_start():
    try:
        user = require_perm("bot.control")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        mode = ExecutionMode.LIVE if data.get("mode") == "live" else ExecutionMode.SIMULATION
        confirmed = bool(data.get("confirmed", False))
        result = _run_coro(ctx.engine.start(mode, live_confirmed=confirmed), timeout=60)
        ctx.audit.record(user["username"], f"bot.start mode={mode.value}", result)
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/bot/stop")
def bot_stop():
    try:
        user = require_perm("bot.control")
        ctx = _ctx()
        result = _run_coro(ctx.engine.stop(), timeout=60)
        ctx.audit.record(user["username"], "bot.stop", result)
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/bot/emergency-stop")
def bot_emergency():
    try:
        user = require_perm("bot.control")
        ctx = _ctx()
        result = _run_coro(ctx.engine.emergency_stop(), timeout=60)
        ctx.audit.record(user["username"], "bot.EMERGENCY_STOP", result)
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/bot/clear-emergency")
def bot_clear_emergency():
    try:
        user = require_perm("bot.control")
        ctx = _ctx()
        result = ctx.engine.clear_emergency()
        ctx.audit.record(user["username"], "bot.emergency_clear", result)
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/bot/status")
def bot_status():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        return jsonify({"ok": True, "engine": ctx.engine.status()})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/bot/workers")
def bot_workers():
    """Worker health: one independent execution worker per symbol."""
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        engine = ctx.engine
        workers = []
        status = engine.status()
        for s in status.get("stocks", []):
            workers.append({
                "symbol": s["symbol"],
                "phase": s["phase"],
                "alive": engine.state.value == "running",
                "submitted_at": s.get("submitted_at"),
                "last_error": s.get("last_error"),
                "order": s.get("order"),
            })
        return jsonify({
            "ok": True,
            "state": status["state"],
            "mode": status["mode"],
            "worker_count": len(workers),
            "workers": workers,
        })
    except AuthError as exc:
        return api_error(str(exc), 401)
