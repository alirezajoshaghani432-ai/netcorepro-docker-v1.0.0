"""REST endpoints: broker connection & network monitoring / fixed IP."""
from __future__ import annotations

from flask import jsonify, request

from app.broker.base import BrokerError
from app.network.monitor import NetworkMonitor
from app.routes.api.helpers import _ctx, _run_coro, api, api_error, require_perm
from app.security.auth import AuthError


@api.post("/broker/test")
def broker_test():
    try:
        user = require_perm("bot.control")
        ctx = _ctx()

        async def _test():
            health = await ctx.broker.connect()
            balance = None
            if health.connected:
                try:
                    b = await ctx.broker.get_balance()
                    balance = {"cash": b.cash, "available": b.available}
                except BrokerError:
                    balance = None
            result = {"connected": health.connected, "authenticated": health.authenticated,
                      "latency_ms": health.latency_ms, "message": health.message,
                      "balance": balance}
            # Mofid extras: order window + token expiry for the dashboard
            if hasattr(ctx.broker, "account_snapshot"):
                try:
                    snap = await ctx.broker.account_snapshot()
                    result["mofid"] = {k: snap.get(k) for k in (
                        "window_open", "window_message", "token_expires_at",
                        "token_minutes_left", "clock_offset_ms", "open_orders")}
                except BrokerError:
                    pass
            return result

        result = _run_coro(_test(), timeout=30)
        ctx.audit.record(user["username"], "broker.test", result)
        return jsonify({"ok": True, **result})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/broker/info")
def broker_info():
    """Static broker configuration info (never returns secrets)."""
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        settings = ctx.settings
        adapter = type(ctx.broker).__name__
        # token presence for Mofid (never the token itself)
        token_ready = False
        token_minutes_left = None
        if settings.broker_provider == "mofid":
            token_ready = bool(getattr(settings, "mofid_jwt", "") or
                               getattr(settings, "mofid_jwt_file", ""))
            if token_ready:
                try:
                    from app.broker.mofid import load_jwt_from_config, jwt_expiry
                    tok = load_jwt_from_config(settings.mofid_jwt, settings.mofid_jwt_file)
                    exp = jwt_expiry(tok)
                    if exp:
                        import time as _t
                        token_minutes_left = max(0, int((exp - _t.time()) / 60))
                except Exception:
                    token_minutes_left = None
        return jsonify({
            "ok": True,
            "provider": settings.broker_provider,
            "adapter": adapter,
            "connected": ctx.broker.is_connected,
            "rate_limit_per_sec": settings.broker_rate_limit_per_sec,
            "timeout_sec": settings.broker_timeout_sec,
            "configured": settings.broker_provider != "simulator",
            "api_base_url": settings.mofid_api_base_url or None,
            "token_ready": token_ready,
            "token_minutes_left": token_minutes_left,
            "allow_outside_window": getattr(settings, "mofid_allow_outside_window", False),
        })
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/broker/market")
def broker_market():
    """Live market data from the Mofid Bourse View gateway (read-only)."""
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        if not getattr(ctx.settings, "mofid_market_data_enabled", True):
            return api_error("دیتای بازار مفید غیرفعال است (MOFID_MARKET_DATA=0)")

        from app.broker.mofid_market import MofidMarketData
        md = MofidMarketData()

        async def _quotes():
            out = {}
            try:
                h = await md.health()
                out["gateway"] = {"ok": h.get("ok"), "latency_ms": h.get("latency_ms")}
                stocks = ctx.db.query("SELECT symbol FROM stocks WHERE enabled = 1") or []
                names = [r["symbol"] for r in stocks] or ["فولاد", "فملی", "شپنا"]
                isins = []
                for name in names[:6]:
                    try:
                        isins.append((name, await md.resolve_isin(name)))
                    except Exception:
                        continue
                quotes = await md.get_quotes([isin for _, isin in isins])
                qmap = {q.isin: q for q in quotes}
                out["stocks"] = [{
                    "symbol": name, "isin": isin,
                    "last": q.last, "close": q.close, "prev_close": q.prev_close,
                    "high_allowed": q.high_allowed, "low_allowed": q.low_allowed,
                    "change_pct": (round(((q.last or q.close) - q.prev_close) / q.prev_close * 100, 2)
                                   if (q.prev_close and (q.last or q.close)) else None),
                } for name, isin in isins if isin in qmap and (q := qmap[isin])]
            finally:
                await md.close()
            return out

        data = _run_coro(_quotes(), timeout=30)
        return jsonify({"ok": True, **data})
    except AuthError as exc:
        return api_error(str(exc), 401)
    except Exception as exc:
        return api_error(f"خطای دیتای بازار: {exc}", 502)


@api.get("/network")
def network_status():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        metrics = ctx.db.query(
            "SELECT * FROM network_metrics ORDER BY id DESC LIMIT 30")
        latest = ctx.db.query(
            "SELECT metric, value, ok, recorded_at FROM network_metrics nm "
            "WHERE id = (SELECT MAX(id) FROM network_metrics WHERE metric = nm.metric)")
        return jsonify({
            "ok": True,
            "last": ctx.network.last_status.to_dict() if ctx.network.last_status else None,
            "latest": latest,
            "recent": metrics,
            "configured_ip": ctx.settings.fixed_public_ip,
        })
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/network/diagnose")
def network_diagnose():
    try:
        require_perm("bot.control")
        ctx = _ctx()
        status = _run_coro(ctx.network.full_diagnosis(), timeout=45)
        return jsonify({"ok": True, **status.to_dict()})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/network/ip")
def set_fixed_ip():
    try:
        user = require_perm("settings.manage")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        ip = (data.get("ip") or "").strip()
        if ip and not NetworkMonitor.validate_static_ip_format(ip):
            return api_error("قالب IP نامعتبر است (مثال: 185.12.34.56)")
        ctx.settings.fixed_public_ip = ip
        ctx.db.set_meta("fixed_public_ip", ip)
        ctx.audit.record(user["username"], "network.ip_set", ip)
        return jsonify({"ok": True, "ip": ip})
    except AuthError as exc:
        return api_error(str(exc), 401)
