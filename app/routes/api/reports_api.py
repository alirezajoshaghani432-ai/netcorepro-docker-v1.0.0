"""REST endpoints: reports, exports, simulator scenarios & audit trail."""
from __future__ import annotations

from flask import jsonify, request, send_file

from app.routes.api.helpers import _ctx, _run_coro, api, api_error, require_perm
from app.security.auth import AuthError


@api.get("/reports/export")
def export_report():
    try:
        user = require_perm("reports.export")
        ctx = _ctx()
        kind = request.args.get("kind", "orders")
        fmt = request.args.get("format", "csv")
        symbol = request.args.get("symbol")
        if kind not in ("orders", "trades", "audit"):
            return api_error("نوع گزارش نامعتبر است")
        if fmt == "xlsx":
            path = ctx.reports.export_xlsx(kind, symbol)
        else:
            path = ctx.reports.export_csv(kind, symbol)
        ctx.audit.record(user["username"], "report.export", {"kind": kind, "format": fmt})
        return send_file(path, as_attachment=True)
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/reports/period")
def period_report():
    """Daily / weekly / monthly aggregated report."""
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        kind = request.args.get("kind", "daily")
        try:
            return jsonify({"ok": True, **ctx.reports.period_report(kind)})
        except ValueError:
            return api_error("نوع دوره نامعتبر است (daily | weekly | monthly)")
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/reports/per-symbol")
def per_symbol_report():
    try:
        require_perm("dashboard.view")
        return jsonify({"ok": True, **_ctx().reports.per_symbol_performance()})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/reports/pnl")
def pnl_report():
    """Realized P&L (FIFO lot matching), fees and open lots."""
    try:
        require_perm("dashboard.view")
        return jsonify({"ok": True, **_ctx().reports.pnl_report()})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/scenarios/run")
def run_scenarios():
    try:
        user = require_perm("bot.control")
        ctx = _ctx()
        from app.simulator.scenarios import run_all_scenarios
        result = _run_coro(run_all_scenarios(), timeout=240)
        ctx.audit.record(user["username"], "scenarios.run",
                         f"passed={result['passed']}/{result['total']}")
        return jsonify({"ok": True, **result})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/audit")
def audit_log():
    try:
        require_perm("settings.manage")
        return jsonify({"ok": True, "audit": _ctx().db.list_audit(limit=300)})
    except AuthError as exc:
        return api_error(str(exc), 401)
