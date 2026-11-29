"""REST endpoints: application settings, backups & system logs."""
from __future__ import annotations

from flask import jsonify, request

from app.routes.api.helpers import _ctx, api, api_error, require_perm
from app.security.auth import AuthError

# settings exposed to the dashboard (read-only view uses the same keys)
EDITABLE_SETTINGS = {
    "order_poll_interval_sec": float,
    "api_response_warn_ms": int,
    "max_daily_orders": int,
    "dashboard_poll_ms": int,
}


def _register() -> None:  # keeps module import side-effect explicit in __init__
    pass


@api.get("/settings")
def get_settings():
    try:
        require_perm("dashboard.view")
        ctx = _ctx()
        s = ctx.settings
        return jsonify({
            "ok": True,
            "settings": {
                "app_env": s.app_env,
                "broker_provider": s.broker_provider,
                "database_backend": "postgresql" if s.database_url else "sqlite",
                "fixed_public_ip": s.fixed_public_ip,
                "commission_buy_rate": s.commission_buy_rate,
                "commission_sell_rate": s.commission_sell_rate,
                "max_total_investment": s.max_total_investment,
                "max_loss_limit": s.max_loss_limit,
                "max_daily_orders": s.max_daily_orders,
                "order_poll_interval_sec": s.order_poll_interval_sec,
                "api_response_warn_ms": s.api_response_warn_ms,
                "dashboard_poll_ms": s.dashboard_poll_ms,
                "broker_rate_limit_per_sec": s.broker_rate_limit_per_sec,
                "broker_timeout_sec": s.broker_timeout_sec,
            },
        })
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/settings")
def set_settings():
    try:
        user = require_perm("settings.manage")
        ctx = _ctx()
        data = request.get_json(silent=True) or {}
        applied, errors = [], []
        for key, cast in EDITABLE_SETTINGS.items():
            if key not in data:
                continue
            try:
                value = cast(data[key])
                if value <= 0:
                    raise ValueError
                setattr(ctx.settings, key, value)
                ctx.db.set_meta(f"setting.{key}", str(value))
                applied.append(key)
            except (TypeError, ValueError):
                errors.append(key)
        if errors:
            return api_error(f"مقادیر نامعتبر: {', '.join(errors)}")
        ctx.audit.record(user["username"], "settings.updated", applied)
        return jsonify({"ok": True, "applied": applied})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.post("/backups/run")
def run_backup():
    try:
        user = require_perm("settings.manage")
        ctx = _ctx()
        from datetime import datetime
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = ctx.settings.backup_dir / f"trading_bot_{stamp}.db"
        path = ctx.db.backup_to(dest)
        ctx.audit.record(user["username"], "backup.created", str(path))
        return jsonify({"ok": True, "path": str(path)})
    except AuthError as exc:
        return api_error(str(exc), 401)
    except NotImplementedError as exc:
        return api_error(str(exc), 400)


@api.get("/backups")
def list_backups():
    try:
        require_perm("settings.manage")
        ctx = _ctx()
        items = []
        for p in sorted(ctx.settings.backup_dir.glob("*.db*"), reverse=True)[:50]:
            items.append({"name": p.name, "size": p.stat().st_size,
                          "modified": p.stat().st_mtime})
        return jsonify({"ok": True, "backups": items})
    except AuthError as exc:
        return api_error(str(exc), 401)


@api.get("/logs")
def system_logs():
    try:
        require_perm("settings.manage")
        ctx = _ctx()
        log_file = ctx.settings.log_dir / "bot.log"
        if log_file.exists():
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
            return jsonify({"ok": True, "lines": lines})
        return jsonify({"ok": True, "lines": []})
    except AuthError as exc:
        return api_error(str(exc), 401)
    except OSError as exc:
        return api_error(str(exc), 500)
