"""
security.crypto
===============
Credential encryption utilities.

Broker API keys / passwords are NEVER stored in plain text - neither in source
code nor in the database. Values are encrypted with Fernet (AES-128-CBC +
HMAC-SHA256) using a master key that lives outside the database (environment
variable or auto-generated key file with restricted permissions).
"""
from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

logger = logging.getLogger(__name__)

KEY_FILE_ENV = "SECURITY_MASTER_KEY_FILE"


def generate_master_key() -> str:
    """Generate a new random Fernet master key (base64 url-safe)."""
    return Fernet.generate_key().decode()


def _derive_fernet_key(master_secret: str) -> bytes:
    """Derive a 32-byte Fernet key from an arbitrary master secret."""
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32,
                     salt=b"tteb-static-salt-v1", iterations=480_000)
    return base64.urlsafe_b64encode(kdf.derive(master_secret.encode()))


def load_or_create_master_key(settings_master_key: str, project_root: Path) -> str:
    """
    Resolution order:
      1. SECURITY_MASTER_KEY env value
      2. key file referenced by SECURITY_MASTER_KEY_FILE (or default data/master.key)
      3. auto-generate a key file (development convenience) with 0600 perms
    """
    if settings_master_key:
        return settings_master_key

    key_file = Path(os.environ.get(KEY_FILE_ENV, project_root / "data" / "master.key"))
    if key_file.exists():
        return key_file.read_text().strip()

    key = generate_master_key()
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_text(key)
    try:
        os.chmod(key_file, 0o600)
    except OSError:  # pragma: no cover - Windows chmod is best-effort
        pass
    logger.warning(
        "SECURITY_MASTER_KEY was not set; generated a new key file at %s. "
        "Keep this file safe - encrypted credentials depend on it.", key_file
    )
    return key


class CredentialVault:
    """Encrypt/decrypt structured credentials (JSON blobs)."""

    def __init__(self, master_key: str):
        if not master_key:
            raise ValueError("Master key must not be empty")
        self._fernet = Fernet(_derive_fernet_key(master_key))

    def encrypt(self, payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, ensure_ascii=False).encode()
        return self._fernet.encrypt(raw).decode()

    def decrypt(self, token: str) -> dict[str, Any]:
        try:
            raw = self._fernet.decrypt(token.encode())
            return json.loads(raw.decode())
        except (InvalidToken, json.JSONDecodeError) as exc:
            logger.error("Failed to decrypt credential blob: %s", type(exc).__name__)
            raise ValueError("Credential decryption failed - wrong master key?") from exc


def mask_secret(value: Optional[str], visible_tail: int = 4) -> str:
    """Mask a secret for logging: 'abcd1234efgh' -> '****efgh'."""
    if not value:
        return ""
    if len(value) <= visible_tail:
        return "*" * len(value)
    return "*" * 8 + value[-visible_tail:]
