"""REST endpoints: manual orders, cancellation, modification, history."""
from __future__ import annotations

from flask import jsonify, request

from app.routes.api.helpers import _ctx, _run_coro, api, api_error, require_perm
from app.security.auth import AuthError


@api.post("/orders/manual-buy")
def manual_buy():
    try:
        user = require_perm("order.manual")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        symbol = (data.get("symbol") or "").strip()
        price = float(data.get("price", 0))
        qty = int(data.get("quantity", 0))
        if not symbol or price <= 0 or qty <= 0:
            return api_error("نماد، قیمت و تعداد معتبر الزامی است")
        result = _run_coro(ctx.engine.manual_buy(symbol, price, qty), timeout=60)
        ctx.audit.record(user["username"], "order.manual_buy",
                         {"symbol": symbol, "price": price, "quantity": qty})
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)
    except (ValueError, TypeError) as exc:
        return api_error(f"داده نامعتبر: {exc}")


@api.post("/orders/manual-sell")
def manual_sell():
    try:
        user = require_perm("order.manual")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        symbol = (data.get("symbol") or "").strip()
        price = float(data.get("price", 0))
        qty = int(data.get("quantity", 0))
        if not symbol or price <= 0 or qty <= 0:
            return api_error("نماد، قیمت و تعداد معتبر الزامی است")
        result = _run_coro(ctx.engine.manual_sell(symbol, price, qty), timeout=60)
        ctx.audit.record(user["username"], "order.manual_sell",
                         {"symbol": symbol, "price": price, "quantity": qty})
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)
    except (ValueError, TypeError) as exc:
        return api_error(f"داده نامعتبر: {exc}")


@api.post("/orders/<int:order_id>/cancel")
def cancel_order(order_id: int):
    try:
        user = require_perm("order.manual")
        ctx = _ctx()
        result = _run_coro(ctx.engine.cancel_order(order_id), timeout=60)
        ctx.audit.record(user["username"], "order.cancel", {"order_id": order_id, **result})
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/orders/<int:order_id>/modify")
def modify_order(order_id: int):
    try:
        user = require_perm("order.manual")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        price = float(data["price"]) if data.get("price") else None
        qty = int(data["quantity"]) if data.get("quantity") else None
        result = _run_coro(ctx.engine.modify_order(order_id, price=price, quantity=qty), timeout=60)
        ctx.audit.record(user["username"], "order.modify",
                         {"order_id": order_id, "price": price, "quantity": qty})
        return jsonify(result)
    except AuthError as exc:
        return api_error(str(exc), 401)
    except (ValueError, TypeError) as exc:
        return api_error(f"داده نامعتبر: {exc}")


@api.get("/orders")
def list_orders():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        symbol = request.args.get("symbol")
        status = request.args.get("status")
        orders = ctx.db.list_orders(symbol=symbol, status=status)
        return jsonify({"ok": True, "orders": orders})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/trades")
def list_trades():
    try:
        require_perm("dashboard.view")
        return jsonify({"ok": True, "trades": _ctx().db.list_trades(limit=300)})
    except AuthError as exc:
        return api_error(str(exc), 401)
