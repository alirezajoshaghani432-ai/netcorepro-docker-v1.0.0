"""REST endpoints: overview, portfolio, capital ledger & notifications."""
from __future__ import annotations

from flask import jsonify, request

from app.routes.api.helpers import _ctx, api, api_error, require_perm
from app.security.auth import AuthError


@api.get("/summary")
def summary():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        snap = ctx.capital.snapshot()
        portfolio_counts = ctx.portfolio.trade_counts()
        engine_status = ctx.engine.status()
        network = ctx.network.last_status
        return jsonify({
            "ok": True,
            "capital": {
                "total_capital": snap.total_capital,
                "available": snap.available,
                "reserved": snap.reserved,
                "invested": snap.invested,
                "realized_pnl": snap.realized_pnl,
            },
            "portfolio": portfolio_counts,
            "engine": engine_status,
            "network": network.to_dict() if network else None,
            "reports_summary": ctx.reports.summary(),
        })
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/portfolio")
def portfolio():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        view = _run_portfolio_snapshot(ctx)
        return jsonify({"ok": True, **view.to_dict()})
    except AuthError as exc:
        return api_error(str(exc), 401)


def _run_portfolio_snapshot(ctx):
    from app.routes.api.helpers import _run_coro
    return _run_coro(ctx.portfolio.snapshot())


@api.get("/capital-events")
def capital_events():
    try:
        require_perm("dashboard.view")
        return jsonify({"ok": True, "events": _ctx().db.list_capital_events(limit=100)})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/notifications")
def notifications():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        limit = min(int(request.args.get("limit", 50)), 200)
        return jsonify({
            "ok": True,
            "notifications": ctx.db.list_notifications(limit=limit),
            "unread": ctx.db.unread_notification_count(),
        })
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/notifications/read")
def notifications_read():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        ids = data.get("ids") or None
        ctx.db.mark_notifications_read(ids)
        return jsonify({"ok": True, "unread": ctx.db.unread_notification_count()})
    except AuthError as exc:
        return api_error(str(exc), 401)
