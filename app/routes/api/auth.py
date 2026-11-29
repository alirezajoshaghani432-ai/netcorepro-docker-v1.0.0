"""REST endpoints: authentication & account management."""
from __future__ import annotations

import re

from flask import jsonify, request

from app.routes.api.helpers import (
    _ctx, api, api_error, current_user, require_perm,
)
from app.security.auth import AuthError, hash_password

PASSWORD_RULES = (
    (lambda p: len(p) >= 8, "رمز عبور باید حداقل ۸ نویسه باشد"),
    (lambda p: re.search(r"[A-Za-z]", p), "رمز عبور باید شامل حروف باشد"),
    (lambda p: re.search(r"\d", p), "رمز عبور باید شامل رقم باشد"),
)


@api.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or not password:
        return api_error("نام کاربری و رمز عبور الزامی است")
    ip = request.remote_addr or ""
    ctx = _ctx()
    token = ctx.auth.login(username, password, ip)
    if not token:
        return api_error("نام کاربری یا رمز عبور اشتباه است", 401)
    resp = jsonify({"ok": True, "username": username})
    resp.set_cookie("session_token", token, httponly=True, samesite="Lax",
                    max_age=ctx.settings.session_ttl_minutes * 60)
    return resp


@api.post("/logout")
def logout():
    user = current_user()
    token = request.cookies.get("session_token", "")
    if user:
        _ctx().auth.logout(token, user["username"])
    resp = jsonify({"ok": True})
    resp.delete_cookie("session_token")
    return resp


@api.get("/me")
def me():
    user = current_user()
    if not user:
        return api_error("not authenticated", 401)
    return jsonify({"ok": True, "username": user["username"], "role": user["role"]})


@api.get("/csrf")
def csrf_token():
    """Issue the CSRF double-submit token (cookie + body echo)."""
    import secrets
    token = request.cookies.get("csrf_token", "")
    if not token:
        token = secrets.token_urlsafe(32)
    resp = jsonify({"ok": True, "token": token})
    resp.set_cookie("csrf_token", token, samesite="Strict", httponly=False)
    return resp


@api.post("/auth/password")
def change_password():
    user = current_user()
    if not user:
        return api_error("ابتدا وارد شوید", 401)
    ctx = _ctx()
    data = request.get_json(silent=True) or {}
    current = data.get("current_password") or ""
    new = data.get("new_password") or ""
    problems = [msg for rule, msg in PASSWORD_RULES if not rule(new)]
    if problems:
        return api_error("؛ ".join(problems))
    if not ctx.auth.change_password(user["username"], current, new):
        return api_error("رمز عبور فعلی اشتباه است", 403)
    return jsonify({"ok": True, "message": "رمز عبور تغییر کرد"})


@api.get("/users")
def list_users():
    try:
        require_perm("settings.manage")
        ctx = _ctx()
        users = ctx.db.query(
            "SELECT id, username, role, created_at, last_login FROM users ORDER BY id")
        return jsonify({"ok": True, "users": users})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/users")
def create_user():
    try:
        user = require_perm("settings.manage")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        role = data.get("role") or "viewer"
        if not username or len(username) < 3:
            return api_error("نام کاربری باید حداقل ۳ نویسه باشد")
        if role not in ("admin", "operator", "viewer"):
            return api_error("نقش نامعتبر است")
        problems = [msg for rule, msg in PASSWORD_RULES if not rule(password)]
        if problems:
            return api_error("؛ ".join(problems))
        if ctx.db.get_user(username):
            return api_error("این نام کاربری قبلاً ثبت شده است")
        ctx.db.create_user(username, hash_password(password), role)
        ctx.audit.record(user["username"], "user.created",
                         {"username": username, "role": role})
        return jsonify({"ok": True})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/users/<int:user_id>/role")
def change_role(user_id: int):
    try:
        user = require_perm("settings.manage")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        role = data.get("role") or ""
        if role not in ("admin", "operator", "viewer"):
            return api_error("نقش نامعتبر است")
        target = ctx.db.query_one("SELECT id, username, role FROM users WHERE id=?", (user_id,))
        if not target:
            return api_error("کاربر یافت نشد", 404)
        if target["role"] == "admin" and role != "admin":
            admins = [u for u in ctx.db.query("SELECT role FROM users") if u["role"] == "admin"]
            if len(admins) <= 1:
                return api_error("حداقل یک مدیر باید باقی بماند")
        ctx.db.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
        ctx.audit.record(user["username"], "user.role_changed",
                         {"user": target["username"], "role": role})
        return jsonify({"ok": True})
    except AuthError as exc:
        return api_error(str(exc), 401)
