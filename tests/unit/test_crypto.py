"""Unit tests: security.crypto (encryption, masking, key management)."""
from __future__ import annotations

import pytest

from app.security.crypto import CredentialVault, generate_master_key, mask_secret


class TestCredentialVault:
    def test_encrypt_decrypt_roundtrip(self, vault):
        payload = {"api_key": "KEY-123", "password": "s3cret"}
        token = vault.encrypt(payload)
        assert token != str(payload)
        assert vault.decrypt(token) == payload

    def test_wrong_key_fails(self, vault):
        token = vault.encrypt({"k": "v"})
        other = CredentialVault("different-key")
        with pytest.raises(ValueError, match="decryption failed"):
            other.decrypt(token)

    def test_unicode_payload(self, vault):
        payload = {"نماد": "فولاد", "رمز": "رمزعبور۱۲۳"}
        token = vault.encrypt(payload)
        assert vault.decrypt(token) == payload

    def test_empty_master_key_rejected(self):
        with pytest.raises(ValueError):
            CredentialVault("")

    def test_generated_keys_are_unique(self):
        assert generate_master_key() != generate_master_key()

    def test_load_or_create_key_file(self, tmp_path, monkeypatch):
        from app.security.crypto import load_or_create_master_key
        # 1. env value wins
        assert load_or_create_master_key("env-key", tmp_path) == "env-key"
        # 2. auto-generate key file
        key = load_or_create_master_key("", tmp_path)
        assert key
        # 3. same key reloaded from file
        again = load_or_create_master_key("", tmp_path)
        assert again == key


class TestMasking:
    def test_mask_long_secret(self):
        assert mask_secret("abcd1234efgh") == "********efgh"

    def test_mask_short_secret(self):
        assert mask_secret("abc") == "***"

    def test_mask_empty(self):
        assert mask_secret("") == ""
        assert mask_secret(None) == ""
