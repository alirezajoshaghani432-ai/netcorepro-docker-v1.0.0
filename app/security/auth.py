"""
security.auth
=============
Authentication & authorization:

* PBKDF2-SHA256 password hashing with per-user salt and fixed work factor.
* Opaque session tokens (secrets.token_urlsafe) persisted server side; the
  browser only ever holds the random token in an HttpOnly cookie.
* Role based access control with three roles:
    admin    - full control (users, credentials, live trading, config)
    operator - bot control + manual orders in simulation mode
    viewer   - read-only dashboard access
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from typing import Any, Dict, Optional

from app.database.db import Database

logger = logging.getLogger(__name__)

PBKDF2_ITERATIONS = 240_000
ROLES = ("admin", "operator", "viewer")

# which roles may perform which action families
PERMISSIONS: Dict[str, tuple] = {
    "dashboard.view": ("admin", "operator", "viewer"),
    "bot.control": ("admin", "operator"),
    "order.manual": ("admin", "operator"),
    "order.live": ("admin",),
    "stock.manage": ("admin", "operator"),
    "settings.manage": ("admin",),
    "credentials.manage": ("admin",),
    "reports.view": ("admin", "operator", "viewer"),
    "reports.export": ("admin", "operator"),
    "users.manage": ("admin",),
}


class AuthError(Exception):
    """Raised for any authentication/authorization failure."""


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """Return 'pbkdf2$iterations$salt_hex$hash_hex'."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt_hex, hash_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False


class AuthService:
    """Session-backed authentication service."""

    def __init__(self, db: Database, session_ttl_minutes: int = 120):
        self.db = db
        self.ttl = session_ttl_minutes

    # ---------------- users ---------------- #
    def ensure_admin_user(self, username: str, initial_password: str) -> None:
        """Create the initial admin account on first run only."""
        if self.db.get_user(username) is None:
            self.db.create_user(username, hash_password(initial_password), "admin")
            logger.info("Initial admin user '%s' created. Change the password after first login.", username)

    def login(self, username: str, password: str, ip: str = "") -> Optional[str]:
        user = self.db.get_user(username)
        if not user or not verify_password(password, user["password_hash"]):
            self.db.add_audit(username or "?", "login.failed", ip=ip)
            return None
        token = secrets.token_urlsafe(32)
        self.db.save_session(token, user["id"], user["role"], self.ttl, ip)
        self.db.touch_login(username)
        self.db.add_audit(username, "login.success", ip=ip)
        return token

    def logout(self, token: str, username: str = "") -> None:
        self.db.delete_session(token)
        self.db.add_audit(username, "logout")

    def validate_session(self, token: str) -> Optional[Dict[str, Any]]:
        session = self.db.get_session(token)
        if not session:
            return None
        user = self.db.query_one("SELECT username, role FROM users WHERE id=?", (session["user_id"],))
        if not user:
            return None
        return {"token": token, "username": user["username"], "role": user["role"]}

    def change_password(self, username: str, old_password: str, new_password: str) -> bool:
        user = self.db.get_user(username)
        if not user or not verify_password(old_password, user["password_hash"]):
            return False
        self.db.update_user_password(username, hash_password(new_password))
        self.db.add_audit(username, "password.changed")
        return True

    def create_user(self, admin_username: str, username: str, password: str, role: str) -> int:
        if role not in ROLES:
            raise AuthError(f"Unknown role: {role}")
        if self.db.get_user(username):
            raise AuthError("Username already exists")
        user_id = self.db.create_user(username, hash_password(password), role)
        self.db.add_audit(admin_username, "user.created", {"username": username, "role": role})
        return user_id

    # ---------------- RBAC ---------------- #
    @staticmethod
    def role_has_permission(role: str, permission: str) -> bool:
        return role in PERMISSIONS.get(permission, ())


def require_permission(role: str, permission: str) -> None:
    if not AuthService.role_has_permission(role, permission):
        raise AuthError(f"Role '{role}' lacks permission '{permission}'")
