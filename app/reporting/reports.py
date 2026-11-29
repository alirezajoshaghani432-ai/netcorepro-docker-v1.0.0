"""
reporting.reports
=================
Reporting & analytics with CSV / Excel export.

Report content per the requirements: order timestamps, symbol, side, prices,
quantities, executed quantities, average execution price, fees, realized
P&L, remaining open quantity, API response time, network latency, failures
and cancellation history.
"""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.database.db import Database

logger = logging.getLogger(__name__)

ORDERS_HEADERS = [
    "شناسه", "نماد", "سمت", "نوع سفارش", "قیمت درخواستی", "تعداد درخواستی",
    "تعداد اجراشده", "میانگین قیمت اجرا", "مبلغ کارمزد", "سود/زیان محقق",
    "تعداد بازمانده", "وضعیت", "زمان پاسخ API (ms)", "حالت",
    "زمان ثبت", "آخرین به‌روزرسانی", "خطا",
]

TRADES_HEADERS = ["شناسه", "شناسه سفارش", "نماد", "سمت", "قیمت", "تعداد", "کارمزد", "زمان اجرا"]

AUDIT_HEADERS = ["شناسه", "کاربر", "عملیات", "جزئیات", "IP", "زمان"]


def _pnl_for_order(row: dict, trades: List[dict]) -> float:
    """Realized P&L of the order's executed part vs. config price (FIFO-free simple model)."""
    if row["side"] == "buy":
        avg_exec = row.get("avg_fill_price") or 0
        return round((avg_exec - row["price"]) * (row.get("filled_quantity") or 0), 0)
    avg_exec = row.get("avg_fill_price") or 0
    return round((row["price"] - avg_exec) * (row.get("filled_quantity") or 0), 0)


class ReportService:
    def __init__(self, db: Database, export_dir: Path):
        self.db = db
        self.export_dir = Path(export_dir)
        self.export_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    # data assembly
    # ------------------------------------------------------------------ #
    def orders_report_rows(self, symbol: str | None = None) -> List[list]:
        orders = self.db.list_orders(symbol=symbol, limit=10000)
        trades = self.db.list_trades(limit=100000)
        trade_fee_by_order: dict = {}
        for t in trades:
            trade_fee_by_order[t["order_id"]] = trade_fee_by_order.get(t["order_id"], 0) + t["fee"]

        rows = []
        for o in orders:
            fee = trade_fee_by_order.get(o["id"], 0.0)
            pnl = _pnl_for_order(o, trades) if o["status"] in ("filled", "partial") else ""
            remaining = int(o["quantity"]) - int(o["filled_quantity"] or 0) \
                if o["status"] in ("submitted", "partial", "modifying") else 0
            rows.append([
                o["id"], o["symbol"], "خرید" if o["side"] == "buy" else "فروش",
                o["order_type"], o["price"], o["quantity"],
                o["filled_quantity"], o["avg_fill_price"], fee, pnl,
                remaining, o["status"], o["api_response_ms"], o["mode"],
                o["created_at"], o["updated_at"], o["error"] or "",
            ])
        return rows

    def trades_report_rows(self) -> List[list]:
        return [[t["id"], t["order_id"], t["symbol"],
                 "خرید" if t["side"] == "buy" else "فروش",
                 t["price"], t["quantity"], t["fee"], t["executed_at"]]
                for t in self.db.list_trades(limit=100000)]

    def audit_report_rows(self) -> List[list]:
        return [[a["id"], a["username"], a["action"], a["details"], a["ip"], a["created_at"]]
                for a in self.db.list_audit(limit=10000)]

    # ------------------------------------------------------------------ #
    # CSV export
    # ------------------------------------------------------------------ #
    def export_csv(self, kind: str = "orders", symbol: str | None = None) -> Path:
        if kind == "trades":
            headers, rows = TRADES_HEADERS, self.trades_report_rows()
        elif kind == "audit":
            headers, rows = AUDIT_HEADERS, self.audit_report_rows()
        else:
            headers, rows = ORDERS_HEADERS, self.orders_report_rows(symbol)

        path = self.export_dir / f"{kind}_report.csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:  # BOM for Excel
            writer = csv.writer(f)
            writer.writerow(headers)
            writer.writerows(rows)
        logger.info("CSV report written: %s (%d rows)", path, len(rows))
        return path

    # ------------------------------------------------------------------ #
    # Excel export
    # ------------------------------------------------------------------ #
    def export_xlsx(self, kind: str = "orders", symbol: str | None = None) -> Path:
        wb = Workbook()
        ws = wb.active
        ws.title = kind
        ws.sheet_view.rightToLeft = True

        if kind == "trades":
            headers, rows = TRADES_HEADERS, self.trades_report_rows()
        elif kind == "audit":
            headers, rows = AUDIT_HEADERS, self.audit_report_rows()
        else:
            headers, rows = ORDERS_HEADERS, self.orders_report_rows(symbol)

        header_fill = PatternFill("solid", fgColor="1F3A5F")
        header_font = Font(color="FFFFFF", bold=True, name="Vazirmatn")
        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 24

        for r, row in enumerate(rows, 2):
            for c, value in enumerate(row, 1):
                ws.cell(row=r, column=c, value=value)

        for col in range(1, len(headers) + 1):
            width = max(len(str(headers[col - 1])) + 4, 12)
            ws.column_dimensions[get_column_letter(col)].width = min(width, 28)
        ws.freeze_panes = "A2"

        path = self.export_dir / f"{kind}_report.xlsx"
        wb.save(path)
        logger.info("Excel report written: %s (%d rows)", path, len(rows))
        return path

    # ------------------------------------------------------------------ #
    # summary analytics for dashboard
    # ------------------------------------------------------------------ #
    def summary(self) -> dict:
        orders = self.db.list_orders(limit=100000)
        total = len(orders)
        filled = sum(1 for o in orders if o["status"] == "filled")
        partial = sum(1 for o in orders if o["status"] == "partial")
        failed = sum(1 for o in orders if o["status"] in ("failed", "rejected"))
        cancelled = sum(1 for o in orders if o["status"] == "cancelled")
        response_times = [o["api_response_ms"] for o in orders if o["api_response_ms"]]
        return {
            "total_orders": total,
            "filled": filled,
            "partial": partial,
            "failed": failed,
            "cancelled": cancelled,
            "avg_api_response_ms": round(sum(response_times) / len(response_times)) if response_times else 0,
            "success_rate_pct": round(filled / total * 100, 1) if total else 0.0,
        }

    # ------------------------------------------------------------------ #
    # periodic reports (daily / weekly / monthly)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _period_key(iso_ts: str, kind: str) -> str:
        day = (iso_ts or "")[:10]
        if kind == "monthly":
            return day[:7]
        if kind == "weekly":
            from datetime import date, timedelta
            d = date.fromisoformat(day)
            monday = d - timedelta(days=d.weekday())
            return monday.isoformat()
        return day

    def period_report(self, kind: str = "daily") -> dict:
        """Aggregate orders + trades into daily / weekly / monthly buckets."""
        if kind not in ("daily", "weekly", "monthly"):
            raise ValueError("period must be daily | weekly | monthly")
        orders = self.db.list_orders(limit=100000)
        buckets: dict = {}
        for o in orders:
            key = self._period_key(o["created_at"], kind)
            b = buckets.setdefault(key, {
                "period": key, "orders": 0, "submitted": 0, "filled": 0,
                "partial": 0, "failed": 0, "cancelled": 0, "buy_value": 0.0,
                "sell_value": 0.0, "avg_api_ms": 0.0, "_api_times": [],
            })
            b["orders"] += 1
            if o["status"] in ("submitted", "modifying"):
                b["submitted"] += 1
            elif o["status"] in ("filled", "partial", "cancelled", "failed", "rejected"):
                b[o["status"] if o["status"] != "rejected" else "failed"] += 1
            if o["side"] == "buy" and o["status"] in ("filled", "partial"):
                b["buy_value"] += (o["avg_fill_price"] or o["price"]) * (o["filled_quantity"] or 0)
            if o["side"] == "sell" and o["status"] in ("filled", "partial"):
                b["sell_value"] += (o["avg_fill_price"] or o["price"]) * (o["filled_quantity"] or 0)
            if o["api_response_ms"]:
                b["_api_times"].append(o["api_response_ms"])
        for b in buckets.values():
            times = b.pop("_api_times")
            b["avg_api_ms"] = round(sum(times) / len(times)) if times else 0.0

        report = sorted(buckets.values(), key=lambda x: x["period"], reverse=True)
        return {"kind": kind, "rows": report}

    # ------------------------------------------------------------------ #
    # per-symbol performance
    # ------------------------------------------------------------------ #
    def per_symbol_performance(self) -> dict:
        orders = self.db.list_orders(limit=100000)
        trades = self.db.list_trades(limit=100000)
        perf: dict = {}
        for o in orders:
            s = perf.setdefault(o["symbol"], {
                "symbol": o["symbol"], "orders": 0, "filled": 0, "partial": 0,
                "failed": 0, "cancelled": 0, "buy_qty": 0, "sell_qty": 0,
                "buy_value": 0.0, "sell_value": 0.0, "avg_api_ms": 0.0,
                "_api_times": [],
            })
            s["orders"] += 1
            if o["status"] == "filled":
                s["filled"] += 1
            elif o["status"] == "partial":
                s["partial"] += 1
            elif o["status"] in ("failed", "rejected"):
                s["failed"] += 1
            elif o["status"] == "cancelled":
                s["cancelled"] += 1
            if o["api_response_ms"]:
                s["_api_times"].append(o["api_response_ms"])
        for t in trades:
            s = perf.setdefault(t["symbol"], {
                "symbol": t["symbol"], "orders": 0, "filled": 0, "partial": 0,
                "failed": 0, "cancelled": 0, "buy_qty": 0, "sell_qty": 0,
                "buy_value": 0.0, "sell_value": 0.0, "avg_api_ms": 0.0,
                "_api_times": [],
            })
            if t["side"] == "buy":
                s["buy_qty"] += t["quantity"]
                s["buy_value"] += t["price"] * t["quantity"] + t["fee"]
            else:
                s["sell_qty"] += t["quantity"]
                s["sell_value"] += t["price"] * t["quantity"] - t["fee"]
        rows = []
        for s in perf.values():
            times = s.pop("_api_times")
            s["avg_api_ms"] = round(sum(times) / len(times)) if times else 0.0
            s["net_flow"] = round(s["sell_value"] - s["buy_value"], 0)
            rows.append(s)
        rows.sort(key=lambda x: -x["buy_value"])
        return {"rows": rows}

    # ------------------------------------------------------------------ #
    # realized P&L (FIFO lot matching) & fees
    # ------------------------------------------------------------------ #
    def pnl_report(self) -> dict:
        trades = sorted(self.db.list_trades(limit=100000), key=lambda t: t["id"])
        fees_total = sum(t["fee"] for t in trades)
        lots: dict = {}            # symbol -> list of [price, qty_remaining]
        realized: dict = {}        # symbol -> pnl
        realized_rows = []
        for t in trades:
            sym = t["symbol"]
            if t["side"] == "buy":
                lots.setdefault(sym, []).append([t["price"], t["quantity"], t["id"]])
            else:
                remaining = t["quantity"]
                pnl = 0.0
                queue = lots.setdefault(sym, [])
                while remaining > 0 and queue:
                    lot = queue[0]
                    matched = min(remaining, lot[1])
                    pnl += (t["price"] - lot[0]) * matched
                    lot[1] -= matched
                    remaining -= matched
                    if lot[1] <= 0:
                        queue.pop(0)
                pnl -= t["fee"]
                realized[sym] = realized.get(sym, 0.0) + pnl
                realized_rows.append({
                    "trade_id": t["id"], "symbol": sym, "quantity": t["quantity"],
                    "sell_price": t["price"], "realized_pnl": round(pnl, 0),
                    "executed_at": t["executed_at"],
                })
        # open lots = unrealized at cost basis (last known price unavailable here)
        open_lots = [
            {"symbol": sym, "quantity": qty, "avg_price": round(price, 0),
             "order_id": oid}
            for sym, queue in lots.items() for price, qty, oid in queue if qty > 0
        ]
        by_symbol = {
            sym: round(val, 0) for sym, val in realized.items()
        }
        return {
            "realized_total": round(sum(realized.values()), 0),
            "realized_by_symbol": by_symbol,
            "fees_total": round(fees_total, 0),
            "realized_rows": realized_rows,
            "open_lots": open_lots,
        }

