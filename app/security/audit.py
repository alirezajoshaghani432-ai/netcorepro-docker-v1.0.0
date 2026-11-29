"""
security.audit
===============
Audit trail helper. Every security-relevant action (login, order submission,
credential change, bot control) is recorded with user, IP and timestamp.
Sensitive values must already be masked before being passed here.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


class AuditLogger:
    def __init__(self, db):
        self.db = db

    def record(self, username: Optional[str], action: str,
               details: Any = "", ip: str = "") -> None:
        try:
            self.db.add_audit(username or "system", action, details, ip)
        except Exception:  # auditing must never break the caller
            logger.exception("audit log write failed for action=%s", action)

    def sensitive(self, action: str, masked_value: str, username: str = "system") -> None:
        self.record(username, action, {"value": masked_value})
