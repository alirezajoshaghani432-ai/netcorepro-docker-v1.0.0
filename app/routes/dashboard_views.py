"""
app.routes.dashboard_views
==========================
Server-rendered dashboard pages (Persian RTL, sidebar navigation).

Every page requires an authenticated session; unauthenticated users are
redirected to /login. Role checks happen in the REST layer per action.
"""
from __future__ import annotations

from flask import Blueprint, redirect, render_template, request

from app.routes.api.helpers import current_user

pages = Blueprint("pages", __name__)

# (endpoint, template, Persian title)
PAGES = [
    ("dashboard", "pages/dashboard.html", "نمای کلی"),
    ("stocks", "pages/stocks.html", "مدیریت نمادها"),
    ("orders", "pages/orders.html", "مدیریت سفارش‌ها"),
    ("engine", "pages/engine.html", "موتور معاملاتی"),
    ("capital", "pages/capital.html", "مدیریت سرمایه"),
    ("portfolio", "pages/portfolio.html", "سبد سهام"),
    ("broker", "pages/broker.html", "اتصال بروکر"),
    ("network", "pages/network.html", "پایش شبکه"),
    ("history", "pages/history.html", "تاریخچه معاملات"),
    ("pnl", "pages/pnl.html", "سود و زیان"),
    ("reports", "pages/reports.html", "گزارش‌ها"),
    ("security", "pages/security.html", "امنیت"),
    ("settings", "pages/settings.html", "تنظیمات برنامه"),
    ("logs", "pages/logs.html", "لاگ‌های سیستم"),
]


@pages.route("/")
def index():
    user = current_user()
    if not user:
        return redirect("/login")
    return redirect("/dashboard")


def _register_page_routes():
    for endpoint, template, _title in PAGES:
        def _make_view(tpl):
            def view():
                user = current_user()
                if not user:
                    return redirect("/login")
                return render_template(tpl, username=user["username"], role=user["role"])
            return view

        pages.add_url_rule(f"/{endpoint}", endpoint, _make_view(template))


_register_page_routes()


@pages.route("/login", methods=["GET"])
def login_page():
    return render_template("login.html")


@pages.route("/health")
def health():
    return {"status": "ok"}
