"""
broker.mofid_login
==================
Optional Playwright-assisted login to Mofid EasyTrader (d.easytrader.ir).

Purpose: harvest the ``Authorization: Bearer <JWT>`` that the web app uses
against ``api-mts.orbis.easytrader.ir`` after a real browser login, then store
it in ``data/mofid.jwt`` for the MofidAdapter (MOFID_JWT_FILE).

FIXED BEHAVIOUR (2026-11, per field reports)
--------------------------------------------
1.  Request listening starts BEFORE the first navigation (context-level), so a
    JWT issued instantly after the login POST - or replayed by a restored
    session before any click - can no longer be missed
    ("هیچ توکن Bearer دریافت نشد" bug).
2.  Successful login is detected by MULTIPLE independent signals instead of
    the single (fragile) ``li[data-cy="mw-menu-icon"]`` selector:
      * a Bearer JWT seen on any request/response of the context,
      * a JWT-shaped value inside localStorage / sessionStorage / cookies,
      * the URL leaving the login screen together with any known app-shell
        element becoming visible (menu icon, dashboard components, ...).
3.  Token extraction also scans storage and cookies - the current EasyTrader
    build keeps the JWT in localStorage keys (``jwtToken`` / ``accessToken`` /
    ``token`` / ``auth``) in addition to request headers.
4.  The token is written with ``os.open(..., 0o600)`` - never world-readable
    for even an instant - and is NEVER printed to logs or the terminal (only
    the file path, its length and the JWT expiry are reported).
5.  After saving, a READ-ONLY account probe (server time + ``/easy/api/money``)
    is run when ``MOFID_LOGIN_VERIFY=1`` (default). No order is ever placed.
6.  Chrome-channel launch falls back to the bundled Chromium; the login URL
    and selectors are overridable via env vars for changed site layouts.

Usage:
    MOFID_USERNAME=... MOFID_PASSWORD=... python -m app.broker.mofid_login

Optional env vars:
    MOFID_JWT_FILE          target file (default data/mofid.jwt)
    MOFID_LOGIN_HEADED=1    visible browser (helps against WAF challenges)
    MOFID_LOGIN_URL         override the entry URL (debug / changed domain)
    MOFID_LOGIN_VERIFY=0    skip the read-only account probe after harvest
    MOFID_LOGIN_TIMEOUT     overall per-step timeout in seconds (default 60)

Requirements (optional dependency):
    pip install playwright && playwright install chromium

Security notes:
  * credentials come from MOFID_USERNAME / MOFID_PASSWORD env vars only -
    they are never written to disk or logged,
  * the harvested token grants FULL trading access to your account until it
    expires - keep data/mofid.jwt private (0600) and never commit it,
  * the engine refuses LIVE order placement until an admin explicitly
    confirms live mode in the dashboard; this script stays read-only.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

LOGIN_URL = "https://d.easytrader.ir/"

# --------------------------------------------------------------------------- #
# selectors - every list is tried in order; first match wins
# --------------------------------------------------------------------------- #
LOGIN_USER_SELECTORS = (
    "#user-name",
    'input[name="username"]',
    "#username",
    'input[name="nationalCode"]',
    "input[type='tel']",
)
LOGIN_PASS_SELECTORS = (
    "#password",
    'input[name="password"]',
    'input[type="password"]',
)
LOGIN_SUBMIT_SELECTORS = (
    "#primary_form button",
    "#primary_form button[type='submit']",
    "button[data-cy='login-btn']",
    "form button[type='submit']",
)
# signals that the app shell loaded AFTER a successful login (any one is enough)
POST_LOGIN_SELECTORS = (
    'li[data-cy="mw-menu-icon"]',
    '[data-cy="mw-menu-icon"]',
    '[data-cy="app-header"]',
    ".user-profile",
    ".main-layout",
    "#main-layout",
    "app-dashboard",
    "app-home",
    "app-orders",
    "app-shell",
)
# URL fragments that mean "still on the login screen"
LOGIN_URL_PATTERN = re.compile(r"(login|signin|sso|auth|register)", re.IGNORECASE)

ANNOUNCEMENT_CANCEL_SELECTORS = (
    "#cancel-action-confirm-btn",
    ".announcement-modal .close",
    "button[data-cy='announcement-close']",
    ".modal-header .close",
)

MIN_TOKEN_LEN = 64
# 3-segment JWT shape (EasyTrader uses RS256): header.payload.signature
JWT_RE = re.compile(
    r"eyJ[A-Za-z0-9_=-]{8,}\.[A-Za-z0-9_=-]{8,}\.[A-Za-z0-9_=-]{4,}"
)
_BEARER_RE = re.compile(r"^Bearer\s+(.+)$", re.IGNORECASE)
_AUTH_HEADERS = ("authorization", "x-authorization", "x-auth-token", "x-access-token")

STORAGE_SCAN_JS = """
() => {
  const dump = {};
  const grab = (store, prefix) => {
    try {
      for (let i = 0; i < store.length; i++) {
        const k = store.key(i);
        dump[prefix + k] = store.getItem(k) || '';
      }
    } catch (e) { /* storage may be blocked */ }
  };
  grab(window.localStorage, 'local:');
  grab(window.sessionStorage, 'session:');
  return dump;
}
"""


# --------------------------------------------------------------------------- #
# token capture - attached to the browser CONTEXT before any navigation
# --------------------------------------------------------------------------- #
class TokenCapture:
    """Collects Bearer JWTs from every request/response of the context."""

    def __init__(self) -> None:
        self.token: str | None = None
        self.source: str = ""

    # -- passive listeners -------------------------------------------------- #
    def attach(self, context) -> None:
        context.on("request", self._on_request)
        context.on("response", self._on_response)

    def _offer(self, value: str | None, source: str) -> None:
        if not value:
            return
        value = value.strip()
        m = _BEARER_RE.match(value)
        if m:
            value = m.group(1).strip()
        if len(value) >= MIN_TOKEN_LEN and value.startswith("eyJ"):
            if self.token is None:
                self.token, self.source = value, source

    def _on_request(self, req) -> None:
        try:
            headers = req.headers or {}
            for name in _AUTH_HEADERS:
                if headers.get(name):
                    self._offer(headers[name], f"request:{name} ({req.url[:60]})")
        except Exception:
            pass

    def _on_response(self, resp) -> None:
        try:
            headers = resp.headers or {}
            for name in _AUTH_HEADERS:
                if headers.get(name):
                    self._offer(headers[name], f"response:{name} ({resp.url[:60]})")
        except Exception:
            pass

    # -- active scans ------------------------------------------------------- #
    def scan_storage(self, page) -> None:
        """Deep-scan localStorage/sessionStorage for a JWT-shaped value."""
        try:
            dump = page.evaluate(STORAGE_SCAN_JS) or {}
        except Exception:
            return
        for key, value in dump.items():
            if self.token:
                return
            if not isinstance(value, str):
                continue
            m = JWT_RE.search(value)
            if m and len(m.group(0)) >= MIN_TOKEN_LEN:
                self.token, self.source = m.group(0), f"storage:{key}"

    def scan_cookies(self, context) -> None:
        try:
            cookies = context.cookies()
        except Exception:
            return
        for cookie in cookies:
            if self.token:
                return
            value = str(cookie.get("value") or "")
            m = JWT_RE.search(value)
            if m and len(m.group(0)) >= MIN_TOKEN_LEN:
                self.token, self.source = m.group(0), f"cookie:{cookie.get('name')}"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _fill_first(page, selectors, value: str, timeout_ms: int) -> str:
    """Try each selector until one fills; returns the selector used."""
    last_err: Exception | None = None
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            loc.wait_for(state="visible", timeout=timeout_ms)
            loc.fill(value, timeout=timeout_ms)
            return sel
        except Exception as exc:  # noqa: BLE001 - try next selector
            last_err = exc
    raise RuntimeError(
        "فیلد ورود در صفحه پیدا نشد - ساختار سایت تغییر کرده است؛ "
        f"آخرین خطا: {last_err}"
    )


def _click_first(page, selectors, timeout_ms: int) -> str:
    last_err: Exception | None = None
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            loc.wait_for(state="visible", timeout=timeout_ms)
            loc.click(timeout=timeout_ms)
            return sel
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(
        f"دکمه ورود در صفحه پیدا نشد - آخرین خطا: {last_err}"
    )


def _dismiss_popups(page) -> None:
    for sel in ANNOUNCEMENT_CANCEL_SELECTORS:
        try:
            page.locator(sel).first.click(timeout=1500)
            return
        except Exception:
            continue


def _launch_browser(pw, headless: bool):
    """Prefer installed Google Chrome, fall back to bundled Chromium."""
    last_err: Exception | None = None
    for channel in ("chrome", "msedge", None):
        try:
            if channel:
                return pw.chromium.launch(headless=headless, channel=channel)
            return pw.chromium.launch(headless=headless)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(
        "هیچ مرورگر Chromium/Chrome در دسترس نیست - "
        "«playwright install chromium» را اجرا کنید؛ "
        f"آخرین خطا: {last_err}"
    )


def _looks_like_login_error(page) -> str | None:
    """Best-effort detection of a wrong-credential / blocked message."""
    try:
        loc = page.locator("[role='alert'], [class*='error' i], [class*='invalid' i], .swal2-popup").first
        if not loc.is_visible(timeout=500):
            return None
        text = (loc.inner_text(timeout=500) or "").strip()
        keywords = ("رمز", "گذر", "کاربری", "نادرست", "اشتباه", "نامعتبر",
                    "password", "invalid", "incorrect", "wrong")
        low = text.lower()
        if text and any(k.lower() in low for k in keywords):
            return text[:120]
    except Exception:
        pass
    return None


def _wait_for_login_success(page, capture: TokenCapture, deadline: float) -> tuple[bool, str]:
    """Poll for any login-success signal. Returns (ok, reason)."""
    timeout_ms = 800
    while time.monotonic() < deadline:
        # 1) JWT already seen on the wire (strongest signal)
        if capture.token:
            return True, capture.source
        # 2) JWT in web storage (site keeps token client-side)
        capture.scan_storage(page)
        if capture.token:
            return True, capture.source
        # 3) URL left the login screen + an app-shell element is visible
        try:
            url = page.url or ""
            off_login = not LOGIN_URL_PATTERN.search(url)
        except Exception:
            off_login = False
        if off_login:
            for sel in POST_LOGIN_SELECTORS:
                try:
                    if page.locator(sel).first.is_visible(timeout=200):
                        # give the app a moment to fire its API calls
                        page.wait_for_timeout(1200)
                        capture.scan_storage(page)
                        if capture.token:
                            return True, capture.source
                        return True, f"dom:{sel}"
                except Exception:
                    continue
        err_text = _looks_like_login_error(page)
        if err_text:
            return False, f"پیام خطای صفحه ورود: {err_text}"
        page.wait_for_timeout(300)
    return False, "زمان انتظار برای تشخیص ورود موفق به پایان رسید (نشانه‌ای از ورود/توکن دیده نشد)"


def _save_token_securely(path: Path, token: str) -> None:
    """Write 0600 from creation - the file is never world-readable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


async def verify_token_readonly(token: str, timeout_sec: float = 20.0) -> dict:
    """READ-ONLY probe of the harvested token. Never places any order.

    Returns {"ok": bool, "detail": str, "buying_power": int|None,
             "expires_at": str|None}
    """
    from app.broker.mofid import (
        BrokerError, MofidMTSClient, buying_power, jwt_expiry,
        TEHRAN_TZ,
    )
    from datetime import datetime

    client = MofidMTSClient(token=token, timeout_sec=timeout_sec)
    result: dict = {"ok": False, "detail": "", "buying_power": None, "expires_at": None}
    try:
        exp = jwt_expiry(token)
        if exp:
            result["expires_at"] = datetime.fromtimestamp(exp, TEHRAN_TZ).strftime("%Y-%m-%d %H:%M")
        await client.server_timestamp()
        money = await client.money()
        result["buying_power"] = buying_power(money)
        result["ok"] = True
        result["detail"] = "زمان سرور و موجودی با موفقیت خوانده شد (فقط-خواندنی)"
        return result
    except Exception as exc:  # noqa: BLE001
        result["detail"] = str(exc)[:200]
        return result
    finally:
        try:
            await client.close()
        except Exception:
            pass


def run_readonly_verify(token: str) -> bool:
    """Synchronous wrapper - prints a NON-sensitive summary."""
    print("\nبررسی فقط-خواندنی توکن (هیچ سفارشی ثبت نمی‌شود)...")
    try:
        result = asyncio.run(verify_token_readonly(token))
    except Exception as exc:  # noqa: BLE001
        print(f"  ✘ بررسی ناموفق: {exc}")
        return False
    if result.get("expires_at"):
        print(f"  انقضای توکن: {result['expires_at']} (تهران)")
    if result["ok"]:
        bp = result.get("buying_power")
        print(f"  ✔ اتصال فقط-خواندنی موفق - قدرت خرید t2: {bp:,} ریال" if bp is not None
              else "  ✔ اتصال فقط-خواندنی موفق")
        return True
    print(f"  ✘ اتصال فقط-خواندنی ناموفق: {result['detail']}")
    print("    توکن ذخیره شد اما کارگزار آن را نپذیرفت - دوباره لاگین کنید یا WAF/IP را بررسی کنید.")
    return False


# --------------------------------------------------------------------------- #
# main entry
# --------------------------------------------------------------------------- #
@dataclass
class LoginResult:
    token: str
    jwt_path: Path
    source: str
    expires_at: str | None = None
    verified: bool = False


def login_and_save(
    jwt_path: Path,
    headless: bool = True,
    timeout: float = 60.0,
    login_url: str | None = None,
    verify: bool | None = None,
) -> LoginResult:
    """Open a real browser, log in, harvest the JWT, save it (0600).

    The token is NEVER returned into logs - only the path/length/expiry are
    logged. Returns a :class:`LoginResult` (token included for the caller).
    """
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    if not username or not password:
        raise RuntimeError("MOFID_USERNAME / MOFID_PASSWORD در محیط تنظیم نشده‌اند")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright نصب نیست: pip install playwright && playwright install chromium"
        ) from exc

    url = (login_url or os.environ.get("MOFID_LOGIN_URL") or LOGIN_URL).strip()
    if verify is None:
        verify = os.environ.get("MOFID_LOGIN_VERIFY", "1").lower() not in {"0", "false", "no"}
    timeout_ms = int(timeout * 1000)

    started = time.monotonic()
    with sync_playwright() as pw:
        browser = _launch_browser(pw, headless=headless)
        context = browser.new_context(
            ignore_https_errors=True,
            viewport={"width": 1600, "height": 1000},
            locale="fa-IR",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
        )
        # CRITICAL FIX: listeners attach to the CONTEXT before ANY navigation,
        # so the JWT cannot slip through before harvesting starts.
        capture = TokenCapture()
        capture.attach(context)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            logger.info("در حال باز کردن سامانه مفید (%s)", url)
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(1500)  # SPA mount

            used_user = _fill_first(page, LOGIN_USER_SELECTORS, username, timeout_ms)
            used_pass = _fill_first(page, LOGIN_PASS_SELECTORS, password, timeout_ms)
            logger.info("فیلدها پر شدند (%s / %s) - ارسال فرم", used_user, used_pass)
            try:
                _click_first(page, LOGIN_SUBMIT_SELECTORS, timeout_ms)
            except RuntimeError:
                logger.warning("دکمه ورود پیدا نشد - ارسال با کلید Enter")
                page.keyboard.press("Enter")

            success, reason = _wait_for_login_success(page, capture, time.monotonic() + timeout)
            if not success:
                capture.scan_storage(page)
                capture.scan_cookies(context)
            if not capture.token:
                raise RuntimeError(
                    "ورود تشخیص داده نشد یا توکن استخراج نشد. جزئیات: "
                    + reason
                    + " - اگر WAF چالش نشان می‌دهد MOFID_LOGIN_HEADED=1 را امتحان کنید"
                    " یا از IP ایران اجرا کنید"
                )
            logger.info("ورود موفق تشخیص داده شد (منبع: %s) - %s", capture.source,
                        "توکن استخراج شد")

            _dismiss_popups(page)
        finally:
            try:
                context.close()
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass

    token = capture.token or ""
    _save_token_securely(jwt_path, token)
    logger.info("توکن در %s ذخیره شد (حجم %d کاراکتر، مدت کل %s ثانیه)",
                jwt_path, len(token), int(time.monotonic() - started))

    expires_at: str | None = None
    try:
        from app.broker.mofid import TEHRAN_TZ, jwt_expiry
        exp = jwt_expiry(token)
        if exp:
            expires_at = datetime.fromtimestamp(exp, TEHRAN_TZ).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass

    verified = False
    if verify:
        verified = run_readonly_verify(token)

    return LoginResult(
        token=token, jwt_path=jwt_path, source=capture.source,
        expires_at=expires_at, verified=verified,
    )


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s | %(levelname)-7s | %(message)s")
    from config.settings import PROJECT_ROOT

    jwt_path = Path(os.environ.get("MOFID_JWT_FILE",
                                   str(PROJECT_ROOT / "data" / "mofid.jwt")))
    headed = os.environ.get("MOFID_LOGIN_HEADED", "").lower() in {"1", "true", "yes"}
    timeout = float(os.environ.get("MOFID_LOGIN_TIMEOUT", "60"))
    try:
        result = login_and_save(jwt_path, headless=not headed, timeout=timeout)
    except Exception as exc:
        logger.error("لاگین مفید ناموفق: %s", exc)
        return 1

    if result.expires_at:
        logger.info("توکن تا %s معتبر است (به وقت تهران)", result.expires_at)
    print(f"OK: {result.jwt_path}")  # فقط مسیر - خود توکن هرگز چاپ نمی‌شود
    if result.verified:
        print("بررسی فقط-خواندنی حساب: موفق")
    print("MOFID_JWT_FILE را در .env روی این مسیر تنظیم کنید:")
    print(f"  MOFID_JWT_FILE={result.jwt_path}")
    print("یادآوری: ثبت سفارش واقعی فقط با تأیید صریح مدیر در داشبورد فعال می‌شود.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
