"""REST endpoints: symbol (stock) CRUD & per-symbol enable/disable."""
from __future__ import annotations

from flask import jsonify, request

from app.engine.models import validate_stock_config
from app.routes.api.helpers import _ctx, api, api_error, current_user, require_perm
from app.security.auth import AuthError


@api.get("/stocks")
def list_stocks():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        stocks = ctx.db.list_stocks()
        # enrich with open order info
        for s in stocks:
            open_orders = ctx.db.open_orders(s["symbol"])
            s["open_orders"] = len(open_orders)
            s["filled_quantity"] = sum(int(o["filled_quantity"] or 0) for o in open_orders)
        return jsonify({"ok": True, "stocks": stocks})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/stocks")
def add_stock():
    try:
        require_perm("stock.manage")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        problems = validate_stock_config(data)
        if problems:
            return api_error("؛ ".join(problems))
        if ctx.db.get_stock_by_symbol(data["symbol"].strip()):
            return api_error("این نماد قبلاً اضافه شده است")
        stock_id = ctx.db.add_stock({
            "symbol": data["symbol"].strip(),
            "enabled": 1 if data.get("enabled", True) else 0,
            "target_quantity": int(data["target_quantity"]),
            "order_price": float(data["order_price"]),
            "allocated_amount": float(data["allocated_amount"]),
            "execution_time": data["execution_time"],
            "max_modifications": int(data.get("max_modifications", 3)),
            "min_price": float(data["min_price"]) if data.get("min_price") else None,
            "max_price": float(data["max_price"]) if data.get("max_price") else None,
            "priority": int(data.get("priority", 5)),
            "status": "idle",
            "strategy": (data.get("strategy") or "scheduled").strip().lower(),
        })
        ctx.audit.record(current_user()["username"], "stock.added", data["symbol"])
        events = getattr(ctx, "events", None)
        if events is not None:
            events.notify("success", "نماد جدید اضافه شد", data["symbol"], source="stocks")
        return jsonify({"ok": True, "id": stock_id})
    except AuthError as exc:
        return api_error(str(exc), 401)
    except (ValueError, TypeError) as exc:
        return api_error(f"داده نامعتبر: {exc}")


@api.put("/stocks/<int:stock_id>")
def update_stock(stock_id: int):
    try:
        require_perm("stock.manage")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        stock = ctx.db.get_stock(stock_id)
        if not stock:
            return api_error("نماد یافت نشد", 404)
        merged = {**stock, **{k: data[k] for k in data if k in (
            "target_quantity", "order_price", "allocated_amount",
            "execution_time", "max_modifications", "min_price", "max_price", "priority")}}
        problems = validate_stock_config(merged)
        if problems:
            return api_error("؛ ".join(problems))
        allowed = {k: (int(v) if k == "enabled" else v) for k, v in data.items() if k in ctx.db.STOCK_FIELDS}
        ctx.db.update_stock(stock_id, allowed)
        ctx.audit.record(current_user()["username"], "stock.updated", {"id": stock_id, **allowed})
        return jsonify({"ok": True})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.delete("/stocks/<int:stock_id>")
def delete_stock(stock_id: int):
    try:
        user = require_perm("stock.manage")
        ctx = _ctx()
        stock = ctx.db.get_stock(stock_id)
        if not stock:
            return api_error("نماد یافت نشد", 404)
        if stock["enabled"]:
            return api_error("ابتدا نماد را غیرفعال کنید (disable first)")
        ctx.db.delete_stock(stock_id)
        ctx.audit.record(user["username"], "stock.deleted", stock["symbol"])
        return jsonify({"ok": True})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/stocks/<int:stock_id>/toggle")
def toggle_stock(stock_id: int):
    try:
        require_perm("stock.manage")
        ctx = _ctx()
        stock = ctx.db.get_stock(stock_id)
        if not stock:
            return api_error("نماد یافت نشد", 404)
        new_state = 0 if stock["enabled"] else 1
        ctx.db.update_stock(stock_id, {"enabled": new_state})
        ctx.audit.record(current_user()["username"],
                         f"stock.{'enabled' if new_state else 'disabled'}", stock["symbol"])
        return jsonify({"ok": True, "enabled": bool(new_state)})
    except AuthError as exc:
        return api_error(str(exc), 401)
