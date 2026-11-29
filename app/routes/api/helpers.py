"""
app.routes.api.helpers
======================
Shared plumbing for every REST blueprint: context access, session auth,
RBAC enforcement, coroutine bridging into the engine loop and error handlers.
"""
from __future__ import annotations

import asyncio
import logging

from flask import Blueprint, jsonify, request

from app.broker.base import BrokerError
from app.capital.capital import CapitalError
from app.engine.order_manager import DuplicateOrderError
from app.security.auth import AuthError

logger = logging.getLogger(__name__)

api = Blueprint("api", __name__, url_prefix="/api")


def _ctx():
    from flask import current_app
    return current_app.config["APP_CTX"]


def _loop():
    return _ctx().loop


def _run_coro(coro, timeout=30.0):
    """Submit a coroutine to the engine loop and wait for the result."""
    future = asyncio.run_coroutine_threadsafe(coro, _loop())
    try:
        return future.result(timeout=timeout)
    except asyncio.TimeoutError:
        future.cancel()
        raise


def current_user():
    from flask import request as req
    token = req.cookies.get("session_token", "")
    return _ctx().auth.validate_session(token)


def require_perm(permission: str):
    user = current_user()
    if not user:
        raise AuthError("ابتدا وارد شوید (not authenticated)")
    ctx = _ctx()
    if not ctx.auth.role_has_permission(user["role"], permission):
        raise AuthError(f"دسترسی کافی نیست (permission '{permission}' required)")
    return user


def api_error(message: str, status: int = 400):
    return jsonify({"ok": False, "message": message}), status


# ---------------------------------------------------------------------- #
# error handlers
# ---------------------------------------------------------------------- #
@api.errorhandler(BrokerError)
def broker_error(exc):
    return api_error(f"خطای بروکر: {exc}", 502)


@api.errorhandler(CapitalError)
def capital_error(exc):
    return api_error(f"خطای سرمایه: {exc}")


@api.errorhandler(DuplicateOrderError)
def duplicate_error(exc):
    return api_error(f"سفارش تکراری: {exc}")


@api.errorhandler(AuthError)
def auth_error(exc):
    return api_error(str(exc), 401)


@api.errorhandler(500)
def internal_error(exc):
    logger.exception("API internal error")
    return api_error("خطای داخلی سرور", 500)
