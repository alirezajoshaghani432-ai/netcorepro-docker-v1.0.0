# Tehran Stock Exchange Automated Trading Bot

A production-oriented, modular automated trading application for the Tehran
Stock Exchange (TSE) with a professional Persian (RTL) web dashboard,
multi-symbol order execution, capital & risk management, broker integration
framework, a full simulation environment, and an automated test suite.

> **Integration status (Nov 2026)**
> The Mofid adapter implements the **complete EasyTrader MTS protocol**
> (the same API Mofid's online-trading web app uses) and is fully tested:
> 32 protocol tests against a faithful fake MTS server + read-only live
> probes against Mofid's real servers (clock sync, live quotes, 5-level
> order book for فولاد/فملی/شپنا). Real order placement needs the Bearer
> JWT of **your own** EasyTrader session - see `docs/MOFID_INTEGRATION.md`.
> The default remains the fully functional `simulator`; real trading
> activates only via explicit `BROKER_PROVIDER=mofid` + token.

---

## 1. Feature Overview

| Area | Capabilities |
|---|---|
| **Architecture** | Python 3.12+, modular `app/` package, asyncio engine + threaded Flask dashboard, **SQLAlchemy 2.x ORM**, SQLite (WAL) by default and **PostgreSQL for production** (via `DATABASE_URL`), **Alembic migrations**, Windows/Linux/Docker |
| **Multi-stock** | Unlimited symbols, each with independent price, quantity, allocation, execution time, strategy, modification budget, price band, priority, enable/disable |
| **Execution engine** | Per-symbol independent workers, precise submission timing, status monitoring, partial fills, duplicate prevention, modify/cancel, retry with backoff, emergency stop, restart recovery (simulation auto-resumes; live requires re-confirmation) |
| **Capital management** | Buying-power pre-flight checks (never overspends), per-stock reservation, commissions, global investment ceiling, max-loss restriction, daily order cap |
| **Broker layer** | `BrokerAdapter` ABC, `GenericBrokerAdapter` (config-driven for any documented API), Mofid adapter (official-API shape), full simulator, async token-bucket rate limiter |
| **Strategies** | Per-symbol strategy framework: scheduled, manual, price-condition, volume-condition, time-window |
| **Dashboard** | Persian RTL UI (Vazirmatn, offline assets), **14 pages with sidebar navigation**, dark/light themes, Jalali (Shamsi) dates, Persian number formatting, **Flask-SocketIO realtime updates** with polling fallback, notification center, responsive layout, RBAC |
| **Security** | Fernet-encrypted credentials, PBKDF2 password hashing, HttpOnly session cookies, **CSRF double-submit protection**, role-based access (admin/operator/viewer), audit trail, user management, database backups |
| **Network** | Public-IP verification vs. configured static IP, DNS/internet/broker diagnostics, latency chart, watchdog with auto-reconnect |
| **Reporting** | Daily/weekly/monthly reports, per-symbol performance, realized P&L (FIFO lot matching) & fees, orders/trades/audit exports, CSV + Excel (RTL styled) |
| **Simulation** | 11 automated end-to-end scenarios (3 simultaneous orders, partial fills, cancellation, modification, disconnection, timeout, duplicates, insufficient balance, emergency stop, restart recovery) |
| **Tests & CI** | pytest suite (unit / integration / scenarios) + **GitHub Actions workflow**: pytest on Linux & Windows, alembic upgrade/downgrade check, docker build |

---

## 2. Project Structure

```
tehran_trading_bot/
├── main.py                    # entry point (engine loop + dashboard thread)
├── app/
│   ├── routes/                # dashboard page views + api/ blueprints (auth, stocks,
│   │                          #   bot, orders, broker_network, reports, settings)
│   ├── models/                # SQLAlchemy 2.x ORM models (single schema source)
│   ├── services/              # app factory (Flask-SocketIO), event bus, CSRF
│   ├── dashboard/             # templates/ + static/ (offline Bootstrap RTL,
│   │                          #   Vazirmatn, Chart.js, socket.io client)
│   ├── broker/                # base ABC, generic.py, mofid.py, simulator.py, rate_limiter
│   ├── engine/                # engine.py, order_manager.py, models.py (order lifecycle)
│   ├── strategies/            # scheduled / manual / price / volume / time conditions
│   ├── capital/               # allocation, commissions, pre-flight guards
│   ├── portfolio/             # positions, valuation, P&L analytics
│   ├── network/               # IP/latency/diagnostics + watchdog
│   ├── security/              # crypto vault, auth/RBAC/sessions, audit
│   ├── database/              # SQLAlchemy facade (SQLite WAL / PostgreSQL)
│   ├── reporting/             # period & FIFO P&L reports, CSV/Excel export
│   └── simulator/scenarios.py # 11 end-to-end simulation scenarios
├── tests/                     # unit/ + integration/ + scenarios/
├── config/settings.py         # env-driven configuration, logging setup
├── migrations/                # Alembic migrations (0001 schema, 0002 strategy)
├── scripts/                   # install/run/init_db/backup/recover (Windows & Linux)
├── docker/                    # gunicorn config + container notes
├── .github/workflows/ci.yml   # pytest + migrations + docker build
├── Dockerfile / docker-compose.yml
├── alembic.ini / pytest.ini / requirements.txt / .env.example
├── README.md / INSTALL.md (Persian) / LICENSE / docs/
└── logs/, backups/, data/     # runtime artifacts (auto-created)
```

---

## 3. Quick Start

### 3.1 Windows (desktop)

```bat
:: 1. Install Python 3.10+ from python.org (check "Add to PATH")
:: 2. In the project folder:
scripts\install.bat      :: creates venv + installs dependencies
scripts\run.bat          :: starts the bot + dashboard
:: 3. Open http://127.0.0.1:5000 and log in (see First Run below)
```

### 3.2 Linux (server)

```bash
cd tehran_trading_bot
scripts/install.sh          # venv + dependencies
scripts/run.sh              # start (use systemd service for production)
# dashboard: http://<server-ip>:5000
```

See `docs/LINUX_DEPLOYMENT.md` for systemd, reverse proxy and hardening.

### 3.3 First Run

1. `python main.py --init-demo` seeds three demo stocks
   (فولاد، فملی، شپنا) — optional but recommended.
2. Open `http://127.0.0.1:5000/login`.
3. Log in with `ADMIN_USERNAME` / `ADMIN_INITIAL_PASSWORD` from `.env`
   (default: `admin` / `ChangeMe!123`) — **change the password immediately**
   (admin → see `AuthService.change_password` via API or create operators).
4. The dashboard starts in **Simulation mode**. Use the control panel to
   START/STOP, submit manual orders, or run the 11-scenario test suite.

> The `SECURITY_MASTER_KEY` is auto-generated to `data/master.key` on first
> run. Back this file up — encrypted broker credentials depend on it.

---

## 4. Configuration (.env)

Copy `.env.example` → `.env` and adjust:

| Key | Purpose |
|---|---|
| `BROKER_PROVIDER` | `simulator` (default), `mofid`, or `generic` |
| `DATABASE_URL` | empty = SQLite; `postgresql+psycopg2://...` = production PostgreSQL |
| `MOFID_JWT` / `MOFID_JWT_FILE` | EasyTrader session token for the real Mofid adapter (see docs/MOFID_INTEGRATION.md) |
| `MOFID_API_BASE_URL`, `MOFID_WEB_ORIGIN` | EasyTrader MTS hosts (defaults ship correct; override only on broker notice) |
| `MOFID_USERNAME`, `MOFID_PASSWORD` | only consumed by the Playwright login helper (`python -m app.broker.mofid_login`) |
| `MOFID_ALLOW_OUTSIDE_WINDOW` / `MOFID_ENFORCE_MIN_NOTIONAL` | safety rails: 08:45–12:30 Tehran window + 5M Rial minimum (both enforced by default) |
| `MOFID_MARKET_DATA` | live quotes from the public Bourse View gateway (default on) |
| `GENERIC_BASE_URL`, `GENERIC_ENDPOINTS_JSON`, `GENERIC_FIELD_MAP_JSON` | generic adapter blocks, strictly from official API docs |
| `FIXED_PUBLIC_IP` | the static IP whitelisted by your broker (verified by the network monitor) |
| `MAX_TOTAL_INVESTMENT`, `MAX_LOSS_LIMIT`, `MAX_DAILY_ORDERS` | global risk rails |
| `COMMISSION_BUY_RATE` / `COMMISSION_SELL_RATE` | default 0.15% |
| `APP_HOST` | keep `127.0.0.1` locally; use a reverse proxy for remote access |

---

## 5. Going Live (Mofid / Generic)

The Mofid adapter (`app/broker/mofid.py`) implements the **complete EasyTrader
MTS protocol** — the same API Mofid's own online-trading web app calls
(order submit/modify/cancel, buying power, today's orders, symbol list,
market data) plus live public market data from the Bourse View gateway
(`app/broker/mofid_market.py`). Authentication uses the Bearer JWT of your
own logged-in EasyTrader session; `python -m app.broker.mofid_login`
harvests and stores it automatically (full guide: `docs/MOFID_INTEGRATION.md`).

The adapter is fully testable without credentials:

* `pytest tests/unit/test_broker_mofid.py tests/integration/test_mofid_e2e.py`
  — 32 protocol tests against a faithful fake MTS server (payload shapes,
  OMS error codes, order window, min notional, fills, WAF/401 handling);
* `python scripts/test_mofid_live.py` — read-only live probes: clock sync,
  real quotes for فولاد/فملی/شپنا, 5-level order book, and (with a token)
  server time, buying power and today's orders. Never places orders.

To trade for real:

1. Harvest the token (`python -m app.broker.mofid_login` or copy the
   `Authorization` header from DevTools) and set `MOFID_JWT_FILE`.
2. Set `BROKER_PROVIDER=mofid` in `.env` and restart.
3. Press **Test Broker Connection** on the dashboard's broker tab — real
   balance, order-window state and token lifetime are shown.
4. Start the engine inside the 08:45–12:30 Tehran order window.

Safety rails (window, min notional, submit interval ≥0.32 s, rate limit)
are enforced client-side; OMS error codes map to clear Persian messages.
The generic adapter (`app/broker/generic.py`) still drives any officially
documented REST API through `GENERIC_*` configuration - with no guessed
URLs. The engine refuses live mode if: confirmation missing, provider is
still `simulator`, or the max-loss limit is breached. After a restart,
live mode is never auto-resumed - an admin must explicitly re-confirm.

Regulations: the system respects broker rate limits (token bucket,
default 2 req/s), never bypasses IP whitelisting, and records every order
with timestamps and API response times.

---

## 6. Dashboard Guide

| Tab | Content |
|---|---|
| **نمای کلی (داشبورد)** | KPIs, capital composition chart, live workers, recent orders |
| **مدیریت نمادها** | stock CRUD with per-symbol config, strategy, enable/disable |
| **مدیریت سفارش‌ها** | manual buy/sell, cancel, modify, filters, live status updates |
| **موتور معاملاتی** | start/stop/emergency controls, worker health, 11-scenario runner |
| **مدیریت سرمایه** | allocation table, capital ledger, risk parameters |
| **سبد سهام** | positions, market value, unrealized/realized P&L, composition chart |
| **اتصال بروکر** | provider info, connection test, balance, live Mofid market table, token status, activation guide |
| **پایش شبکه** | connectivity, public IP vs fixed IP match, latency chart, diagnostics |
| **تاریخچه معاملات** | every executed fill with timestamp |
| **سود و زیان** | realized P&L (FIFO), fees, open lots, per-symbol chart |
| **گزارش‌ها** | daily/weekly/monthly tables, per-symbol performance, CSV/Excel export |
| **امنیت** | password change, user & role management, audit log, backups |
| **تنظیمات برنامه** | runtime settings, system info, safety mode explanation |
| **لاگ‌های سیستم** | live log viewer with auto-refresh |

RBAC: `viewer` = read-only, `operator` = bot control + simulation orders,
`admin` = everything incl. live trading, users, credentials, settings.

---

## 7. Running the Tests

```bash
python -m pytest tests/ -q          # 126 tests
```

Or run the end-to-end simulation suite from the dashboard
(**سناریوهای تست → اجرای کامل سناریوها**) or:

```python
import asyncio
from app.simulator.scenarios import run_all_scenarios
print(asyncio.run(run_all_scenarios()))
```

---

## 8. Windows Packaging (single .exe)

```bat
pip install pyinstaller
pyinstaller scripts/trading_bot.spec
:: output: dist\TehranTradingBot\TehranTradingBot.exe
```

The spec bundles the dashboard templates/static assets and the Vazirmatn
fonts. Distribute `dist\TehranTradingBot\` together with `.env`.

---

## 9. Backups & Recovery

* `Database.backup_to()` performs an online SQLite backup; the dashboard
  (امنیت page) exposes one-click backups, and `scripts/backup.sh` /
  `scripts/backup.ps1` implement scheduled backups with retention.
* Restore with `scripts/recover.sh <file>` / `scripts/recover.ps1 <file>`;
  the previous database is kept as `*.db.pre-recovery`.
* PostgreSQL deployments: use `pg_dump` / `psql` (scripts detect and
  delegate when `DATABASE_URL` points at PostgreSQL).
* After a restart, open orders are reloaded from the DB and the engine
  resumes simulation mode automatically; live mode requires explicit
  re-confirmation (`ExecutionEngine.resume_from_restart`).

---

## 10. Safety Design Notes

* **Never overspends**: every submission passes
  `CapitalManager.preflight_buy_check` (budget, allocation, total capital,
  daily cap).
* **Duplicate prevention**: one open order per symbol+side (in-memory lock
  + DB check), plus a per-day schedule mark.
* **Emergency stop**: blocks new submissions instantly; pending orders are
  rejected; clearing requires an explicit action.
* **No unauthorized access**: no invented endpoints, no IP spoofing, no
  rate-limit bypass. The broker layer fails fast and reports missing
  dependencies honestly.
