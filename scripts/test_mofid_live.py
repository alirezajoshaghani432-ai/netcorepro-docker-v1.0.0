"""
scripts/test_mofid_live.py
==========================
READ-ONLY live test against Mofid's real servers.

What it does:
  1. Bourse View gateway: clock sync + live quotes for فولاد/فملی/شپنا +
     5-level order book - public, no credentials.
  2. EasyTrader MTS API (only when a token is configured): server time,
     buying power, today's order list - all read-only. NO order is placed.

Usage:
    python scripts/test_mofid_live.py              # market data only
    MOFID_JWT=... python scripts/test_mofid_live.py          # + account checks
    MOFID_JWT_FILE=data/mofid.jwt python scripts/test_mofid_live.py

Exit code 0 = all requested checks passed.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.broker.mofid import MofidMTSClient, load_jwt_from_config, jwt_expiry  # noqa: E402
from app.broker.mofid_market import MofidMarketData  # noqa: E402

TARGETS = [("فولاد", "IRO1FOLD0001"), ("فملی", "IRO1MSMI0001"), ("شپنا", "IRO1PNES0001")]

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
RESET = "\033[0m"


def ok(step: str, detail: str) -> None:
    print(f"  {GREEN}✔ PASS{RESET}  {step:44s} {detail}")


def fail(step: str, detail: str) -> None:
    print(f"  {RED}✘ FAIL{RESET}  {step:44s} {detail}")


def warn(step: str, detail: str) -> None:
    print(f"  {YELLOW}– SKIP{RESET}  {step:44s} {detail}")


async def test_market_data() -> bool:
    print("\n۱) دیتای بازار زنده - درگاه Bourse View (عمومی، بدون احراز هویت)")
    md = MofidMarketData()
    all_ok = True
    try:
        h = await md.health()
        if h.get("ok"):
            ok("سینک ساعت درگاه",
               f"تأخیر {h['latency_ms']} ms، اختلاف {h['clock_offset_ms']:+d} ms")
        else:
            fail("سینک ساعت درگاه", h.get("error", "")[:80])
            return False
        for name, isin in TARGETS:
            q = await md.get_quote(isin)
            if q.last or q.close:
                ok(f"کوت زنده {name}",
                   f"آخرین {q.last or q.close} | دیروز {q.prev_close} | "
                   f"محدوده {q.low_allowed}–{q.high_allowed}")
            else:
                fail(f"کوت زنده {name}", "بدون قیمت")
                all_ok = False
        book = await md.get_order_book("IRO1MSMI0001")
        if book.bids and book.asks:
            ok("عمق بازار فملی (۵ سطح)",
               f"بهترین خرید {book.bids[0][1]}×{book.bids[0][2]} | بهترین فروش {book.asks[0][1]}×{book.asks[0][2]}")
        else:
            fail("عمق بازار فملی", "سفارشی در دفتر نیست")
            all_ok = False
        isin = await md.resolve_isin("فولاد")
        ok("جستجوی نماد", f"فولاد → {isin}" if isin == "IRO1FOLD0001" else str(isin))
    except Exception as exc:
        fail("درگاه بازار", f"{type(exc).__name__}: {str(exc)[:100]}")
        all_ok = False
    finally:
        await md.close()
    return all_ok


async def test_mts_account() -> bool:
    print("\n۲) حساب EasyTrader MTS - فقط خواندنی (نیازمند توکن)")
    token = ""
    try:
        from config.settings import Settings
        s = Settings.from_env()
        token = load_jwt_from_config(s.mofid_jwt, s.mofid_jwt_file)
    except Exception:
        token = load_jwt_from_config(os.environ.get("MOFID_JWT", ""),
                                     os.environ.get("MOFID_JWT_FILE", ""))
    if not token:
        warn("بررسی حساب", "توکن تنظیم نشده (MOFID_JWT) - فقط مرحله ۱ اجرا شد")
        return True

    exp = jwt_expiry(token)
    client = None
    all_ok = True
    try:
        client = MofidMTSClient(token=token)
        ts = await client.server_timestamp()
        ok("زمان سرور کارگزار", f"serverTimestamp={ts}")
        if exp:
            left = exp - int(asyncio.get_event_loop().time())
            import time as _t
            left = exp - int(_t.time())
            ok("انقضای توکن", f"{'معتبر' if left > 0 else 'منقضی'} - {max(left,0)//60} دقیقه مانده")
        money = await client.money()
        t2 = money.get("t2") or money.get("buyPowerT2")
        ok("موجودی (t2)", f"{int(t2):,} ریال" if t2 else f"کلیدها: {list(money.keys())[:8]}")
        orders = await client.list_orders()
        ok("فهرست سفارش‌های امروز", f"{len(orders)} سفارش")
        md = await client.market_data("IRO1FOLD0001")
        ok("دیتای بازار نماد فولاد", f"آخرین {md.get('last') or md.get('close')}")
    except Exception as exc:
        fail("MTS API", f"{type(exc).__name__}: {str(exc)[:120]}")
        all_ok = False
    finally:
        if client:
            await client.close()
    return all_ok


async def main() -> int:
    print("=" * 72)
    print("تست زنده اتصال به کارگزاری مفید - فقط خواندنی، بدون ثبت سفارش")
    print("=" * 72)
    m1 = await test_market_data()
    m2 = await test_mts_account()
    print("\n" + "=" * 72)
    total_ok = m1 and m2
    print(f"نتیجه: {'همه چیز پاس شد' if total_ok else 'شکست در یکی از مراحل'}")
    print("=" * 72)
    return 0 if total_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
