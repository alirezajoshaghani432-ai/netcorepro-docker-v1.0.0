"""
app.routes.api
==============
Aggregated REST API blueprint (``/api``) split by domain:

* helpers        - shared context/auth plumbing + error handlers
* auth           - login / logout / me / csrf / password / users
* overview       - summary, portfolio, capital ledger, notifications
* stocks         - symbol CRUD
* bot            - lifecycle, emergency stop, worker health
* orders         - manual orders, cancel/modify, history
* broker_network - broker connection tests, network monitoring, fixed IP
* reports_api    - exports, period/per-symbol/P&L reports, scenarios, audit
* settings_api   - settings, backups, system logs
"""
from __future__ import annotations

from app.routes.api.helpers import api, api_error, current_user, require_perm  # noqa: F401

# importing the modules registers their routes on the shared blueprint
from app.routes.api import (  # noqa: F401,E402
    auth,
    overview,
    stocks,
    bot,
    orders,
    broker_network,
    reports_api,
    settings_api,
)

__all__ = ["api", "current_user", "require_perm", "api_error"]
