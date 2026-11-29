"""
app.services.app_factory
========================
Flask + Flask-SocketIO application factory.

* Serves the Persian RTL dashboard (threaded werkzeug server in a daemon
  thread while the asyncio execution engine owns the main loop).
* Real-time updates via WebSocket (Flask-SocketIO, threading async mode so
  it works on Windows and Linux without eventlet/gevent).
* CSRF double-submit protection, security headers, offline static assets.
"""
from __future__ import annotations

import logging
import secrets
from pathlib import Path

from flask import Flask, request
from flask_socketio import SocketIO, emit, join_room

from app.routes.api import api as api_bp, current_user
from app.routes.dashboard_views import pages

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "dashboard" / "static"
TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "dashboard" / "templates"


def _load_or_create_secret(ctx) -> str:
    """Stable SECRET_KEY so sessions/CSRF survive application restarts."""
    path = Path(ctx.settings.data_dir) / "flask_secret.key"
    try:
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        path.parent.mkdir(parents=True, exist_ok=True)
        value = secrets.token_hex(32)
        path.write_text(value, encoding="utf-8")
        try:
            import os
            os.chmod(path, 0o600)
        except OSError:
            pass
        return value
    except OSError:
        return secrets.token_hex(32)


def create_app(ctx):
    """Create the Flask app + SocketIO server (no network binding)."""
    app = Flask(__name__,
                static_folder=str(STATIC_DIR),
                template_folder=str(TEMPLATE_DIR))
    app.config["APP_CTX"] = ctx
    app.config["SECRET_KEY"] = _load_or_create_secret(ctx)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    socketio = SocketIO(
        app,
        async_mode="threading",
        cors_allowed_origins=[f"http://{ctx.settings.app_host}:{ctx.settings.app_port}",
                              "http://127.0.0.1:5000", "http://localhost:5000"],
        logger=False,
        engineio_logger=False,
    )

    # websocket auth: reuse the server-side session store
    @socketio.on("connect")
    def _on_connect():
        token = request.cookies.get("session_token", "")
        user = ctx.auth.validate_session(token)
        if not user:
            return False  # reject unauthenticated socket connections
        join_room("dashboard")
        emit("welcome", {"username": user["username"], "role": user["role"]})

    # attach the event bus to this socketio server
    if getattr(ctx, "events", None) is not None:
        ctx.events.boot(socketio, ctx.db)

    # blueprints
    app.register_blueprint(api_bp)
    app.register_blueprint(pages)

    # CSRF double-submit protection
    from app.services.csrf import install_csrf
    install_csrf(app)

    # security headers -------------------------------------------------- #
    @app.after_request
    def set_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    return app, socketio


def create_dashboard(ctx):
    """Create and return a running werkzeug server (serve_forever ready)."""
    app, socketio = create_app(ctx)

    # build a threaded production-ready server; simple-websocket provides
    # WebSocket transport inside werkzeug (polling is the fallback)
    from werkzeug.serving import make_server
    server = make_server(ctx.settings.app_host, ctx.settings.app_port, app, threaded=True)
    server.daemon_threads = True
    logger.info("Dashboard ready at http://%s:%s (WebSocket enabled)",
                ctx.settings.app_host, ctx.settings.app_port)
    return server


def create_gunicorn_app():
    """Entry point for `gunicorn -c docker/gunicorn.conf.py` (Linux servers).

    Builds the full application context (engine objects included) and returns
    the Flask app for the WSGI server. A dedicated asyncio loop runs in a
    background thread so the REST layer can submit engine coroutines exactly
    like in the built-in werkzeug deployment.
    """
    import asyncio
    import threading

    from config.settings import Settings, setup_logging
    from main import build_application

    settings = Settings.from_env()
    setup_logging(settings)
    ctx = build_application(settings)

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True, name="engine-loop").start()
    ctx.loop = loop

    app, socketio = create_app(ctx)
    return app
