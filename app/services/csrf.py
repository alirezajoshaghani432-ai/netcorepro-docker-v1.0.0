"""
app.services.csrf
=================
CSRF protection via the double-submit cookie pattern.

* ``GET /api/csrf`` mints the token, echoes it in the body and stores it in
  a ``csrf_token`` cookie (SameSite=Strict, readable by the dashboard JS).
* Every mutating API request (POST/PUT/PATCH/DELETE) must send the same
  token in the ``X-CSRF-Token`` header; mismatches are rejected with 403.

The cookie is minted exclusively by ``/api/csrf`` - no other code may set
``csrf_token``, otherwise two cookies race and the client stores the wrong
value.
"""
from __future__ import annotations

from flask import Flask, jsonify, request

COOKIE = "csrf_token"
HEADER = "X-CSRF-Token"


def install_csrf(app: Flask) -> None:
    @app.before_request
    def _csrf_guard():  # pragma: no cover - exercised via HTTP tests
        if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
            return None
        if not request.path.startswith("/api/"):
            return None
        header_token = request.headers.get(HEADER, "")
        cookie_token = request.cookies.get(COOKIE, "")
        if not header_token or not cookie_token or header_token != cookie_token:
            return jsonify({"ok": False,
                            "message": "CSRF token missing or invalid - "
                                       "GET /api/csrf first"}), 403
        return None
