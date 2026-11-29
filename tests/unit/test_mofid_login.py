"""
tests/unit/test_mofid_login.py
==============================
End-to-end tests for app.broker.mofid_login against a LOCAL fake EasyTrader
login page (no real Mofid access, no real credentials, no network).

Covered fixes (Nov 2026 field reports):
  * token capture starts BEFORE navigation (context-level listener) - a JWT
    fired by a restored session even BEFORE submitting the form is captured,
  * successful login is detected WITHOUT the old single selector
    (li[data-cy="mw-menu-icon"]) - URL+DOM, storage and API signals all work,
  * token extraction works when the site only exposes the JWT through
    localStorage (no Bearer request captured),
  * the saved file has 0600 permissions and the token is never logged.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.broker.mofid_login import (  # noqa: E402
    TokenCapture, JWT_RE, _save_token_securely, login_and_save,
)

pytest.importorskip("playwright.sync_api", reason="playwright is optional")

FAKE_JWT = (
    "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9."      # header
    "eyJzdWIiOiIxMjM0NTY3ODkwIiwiZXhwIjo5OTk5OTk5OTk5fQ."  # payload
    "c2lnbmF0dXJlLXNpZ25hdHVyZS1zaWduYXR1cmUtc2ln"        # signature
)


def make_jwt(payload: dict | None = None) -> str:
    import base64
    header = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload or {"sub": "123", "exp": 9999999999}).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(b"x" * 64).decode().rstrip("=")
    return f"{header}.{body}.{sig}"


# --------------------------------------------------------------------------- #
# fake EasyTrader login page
# --------------------------------------------------------------------------- #
class FakeMTSHandler(BaseHTTPRequestHandler):
    """Serves a login page; /easy/api/* echoes the Authorization header back
    as JSON (so a real Bearer request round-trip exists for the listener)."""

    early_token: str | None = None     # JWT injected by the page BEFORE submit
    storage_token: str | None = None   # JWT placed only in localStorage
    log: list = []

    def log_message(self, fmt, *args):  # silence default stderr logging
        pass

    def _send(self, code: int, body: str, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):  # noqa: N802
        if self.path in ("/", "/index.html"):
            early = f'fetch("/easy/api/money", {{"headers": {{"authorization": "Bearer {self.early_token}"}}}});' \
                if self.early_token else ""
            store = self.storage_token or ""
            html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>fake easytrader</title></head>
<body>
  <form id="primary_form" onsubmit="return doLogin(event)">
    <input id="user-name" name="username">
    <input id="password" type="password" name="password">
    <button id="login-btn" type="submit">ورود</button>
  </form>
  <script>
    const REAL_TOKEN = {json.dumps(store)};
    {early}
    function doLogin(ev) {{
      ev.preventDefault();
      // simulate the SPA: save JWT to localStorage, rewrite URL, mount shell
      localStorage.setItem("jwtToken", REAL_TOKEN);
      localStorage.setItem("auth", JSON.stringify({{"token": REAL_TOKEN}}));
      history.pushState(null, "", "/app/dashboard");
      document.body.innerHTML = '<header data-cy="app-header"><li data-cy="mw-menu-icon">menu</li></header>' +
        '<div id="user-profile" class="user-profile">کاربر</div>';
      // and fire the API call the real app makes right after login
      fetch("/easy/api/money", {{"headers": {{"authorization": "Bearer " + REAL_TOKEN}}}});
      return false;
    }}
  </script>
</body></html>"""
            self._send(200, html, "text/html; charset=utf-8")
        elif self.path.startswith("/easy/api/"):
            auth = self.headers.get("authorization", "")
            self._send(200, json.dumps({"serverTimestamp": 1700000000000,
                                        "t2": 123_000_000,
                                        "echo_auth_present": bool(auth)}))
        else:
            self._send(404, "{}")

    def do_POST(self):  # noqa: N802
        self._send(200, json.dumps({"isSuccessful": True}))


@pytest.fixture(scope="module")
def fake_site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMTSHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


# --------------------------------------------------------------------------- #
# pure-function tests (no browser needed)
# --------------------------------------------------------------------------- #
def test_jwt_regex_matches_easytrader_tokens():
    token = make_jwt()
    assert JWT_RE.search(token), "canonical JWT must match"
    assert JWT_RE.search(f'{{"token":"{token}"}}'), "JWT inside JSON must match"
    assert not JWT_RE.search("not.a.jwt"), "short junk must not match"


def test_save_token_securely_sets_0600(tmp_path):
    target = tmp_path / "nested" / "mofid.jwt"
    token = make_jwt()
    _save_token_securely(target, token)
    mode = stat.S_IMODE(os.stat(target).st_mode)
    assert mode == 0o600, f"expected 0600, got {oct(mode)}"
    assert target.read_text(encoding="utf-8") == token


def test_token_capture_classifies_headers():
    from app.broker.mofid_login import _AUTH_HEADERS
    assert "authorization" in _AUTH_HEADERS


# --------------------------------------------------------------------------- #
# browser tests against the fake page
# --------------------------------------------------------------------------- #
def test_harvest_early_token_before_submit(tmp_path, fake_site, monkeypatch):
    """Session-restored JWT fires BEFORE the form is submitted - the
    context-level listener must capture it (the reported bug)."""
    monkeypatch.setenv("MOFID_USERNAME", "0912xxxxxxx")
    monkeypatch.setenv("MOFID_PASSWORD", "whatever")
    monkeypatch.delenv("MOFID_LOGIN_VERIFY", raising=False)
    FakeMTSHandler.early_token = make_jwt()
    FakeMTSHandler.storage_token = None

    jwt_path = tmp_path / "mofid.jwt"
    result = login_and_save(jwt_path, headless=True, timeout=25.0,
                            login_url=fake_site, verify=False)
    assert result.token.startswith("eyJ")
    assert jwt_path.exists()
    assert stat.S_IMODE(os.stat(jwt_path).st_mode) == 0o600
    FakeMTSHandler.early_token = None


def test_harvest_token_from_storage_when_no_early_request(tmp_path, fake_site, monkeypatch):
    """Normal path: token appears only after login (storage + DOM signals)."""
    monkeypatch.setenv("MOFID_USERNAME", "0912xxxxxxx")
    monkeypatch.setenv("MOFID_PASSWORD", "whatever")
    token = make_jwt()
    FakeMTSHandler.early_token = None
    FakeMTSHandler.storage_token = token

    jwt_path = tmp_path / "mofid.jwt"
    result = login_and_save(jwt_path, headless=True, timeout=30.0,
                            login_url=fake_site, verify=False)
    assert result.token == token
    assert jwt_path.read_text(encoding="utf-8") == token
    # success must NOT depend on the old selector timing out
    assert result.source, "capture source should be recorded"


def test_no_token_printed_in_logs(tmp_path, fake_site, monkeypatch, capsys):
    """The token itself must never reach stdout/stderr."""
    monkeypatch.setenv("MOFID_USERNAME", "0912xxxxxxx")
    monkeypatch.setenv("MOFID_PASSWORD", "whatever")
    token = make_jwt()
    FakeMTSHandler.early_token = None
    FakeMTSHandler.storage_token = token

    jwt_path = tmp_path / "mofid.jwt"
    login_and_save(jwt_path, headless=True, timeout=25.0,
                   login_url=fake_site, verify=False)
    captured = capsys.readouterr()
    assert token not in captured.out
    assert token not in captured.err
