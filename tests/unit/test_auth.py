"""Unit tests: security.auth (password hashing, sessions, RBAC)."""
from __future__ import annotations

import pytest

from app.security.auth import AuthError, AuthService, hash_password, require_permission, verify_password


class TestPasswordHashing:
    def test_hash_and_verify(self):
        stored = hash_password("MyPass123")
        assert stored.startswith("pbkdf2$")
        assert verify_password("MyPass123", stored)
        assert not verify_password("wrong", stored)

    def test_salts_are_random(self):
        assert hash_password("same") != hash_password("same")

    def test_verify_malformed_hash(self):
        assert not verify_password("x", "garbage")


class TestAuthService:
    def test_ensure_admin_creates_once(self, auth, db):
        auth.ensure_admin_user("admin", "other-pass")
        users = db.query("SELECT * FROM users WHERE username='admin'")
        assert len(users) == 1

    def test_login_success_returns_token(self, auth):
        token = auth.login("admin", "Secret!123", ip="127.0.0.1")
        assert token
        session = auth.validate_session(token)
        assert session["username"] == "admin"
        assert session["role"] == "admin"

    def test_login_failure(self, auth):
        assert auth.login("admin", "nope") is None

    def test_logout_invalidates(self, auth):
        token = auth.login("admin", "Secret!123")
        auth.logout(token)
        assert auth.validate_session(token) is None

    def test_change_password(self, auth):
        assert auth.change_password("admin", "Secret!123", "NewPass!456")
        assert auth.login("admin", "NewPass!456")
        assert not auth.login("admin", "Secret!123")

    def test_create_user_with_role(self, auth):
        uid = auth.create_user("admin", "trader", "Pass!789", "operator")
        assert uid > 0
        with pytest.raises(AuthError):
            auth.create_user("admin", "x", "p", "superadmin")
        with pytest.raises(AuthError):
            auth.create_user("admin", "trader", "p", "viewer")  # duplicate


class TestRBAC:
    def test_role_permissions(self):
        assert AuthService.role_has_permission("admin", "order.live")
        assert not AuthService.role_has_permission("operator", "order.live")
        assert AuthService.role_has_permission("operator", "bot.control")
        assert not AuthService.role_has_permission("viewer", "bot.control")
        assert AuthService.role_has_permission("viewer", "dashboard.view")

    def test_require_permission_raises(self):
        with pytest.raises(AuthError):
            require_permission("viewer", "order.live")
