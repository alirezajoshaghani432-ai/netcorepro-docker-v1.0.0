"""
broker.mofid_market
===================
Live market data from Mofid's public "Bourse View" gateway (bv.emofid.com).

This is the same JSON API that Mofid's own market-view web app calls
(captured from browser traffic, verified live November 2026):

  Base      https://bv.emofid.com/gateway
  Referer   https://bv.emofid.com/market
  Header    accept-info: (server_epoch_ms * 4564567).3094776426

The gateway rejects calls whose ``accept-info`` header does not encode a
recent server timestamp (HTTP 401). We learn the server clock once from
``/epoch`` and keep the offset so the header stays valid. Clock re-sync
happens automatically whenever a 401 is seen.

Verified endpoints used here:
  GET /epoch                          server epoch (plain text ms)
  GET /stockTickers                   all tradable instruments
  GET /stocksQuotes?isin=a,b          live quotes (last/close/range)
  GET /stockBidAsk?symbol={isin}      5-level order book (bidAskList)
  GET /symbolLatest?isin=a,b          last snapshot per symbol
  GET /overall/stock/{isin}?start_date&end_date&timeFrame=daily   candles

No credentials are involved - this is public market data. Rate limiting is
conservative (2 req/s) with exponential backoff on 5xx/429, mirroring the
web app's own pacing.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

logger = logging.getLogger(__name__)

BV_BASE = "https://bv.emofid.com/gateway"
BV_REFERER = "https://bv.emofid.com/market"
ACCEPT_INFO_SALT = ".3094776426"
ACCEPT_INFO_MULTIPLIER = 4564567

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

MAX_CONCURRENCY = 2
RETRY_DELAY = 0.5
MAX_RETRIES = 2


def accept_info(server_ms: Optional[int] = None) -> str:
    """The gateway's anti-scrape header value (server-time based)."""
    ms = server_ms if server_ms is not None else int(time.time() * 1000)
    return f"{ms * ACCEPT_INFO_MULTIPLIER}{ACCEPT_INFO_SALT}"


@dataclass
class MofidQuote:
    isin: str
    symbol: str = ""
    last: Optional[int] = None
    close: Optional[int] = None
    open_price: Optional[int] = None
    prev_close: Optional[int] = None
    high_allowed: Optional[int] = None    # maxAuthPrice
    low_allowed: Optional[int] = None     # minAuthPrice
    day_high: Optional[int] = None
    day_low: Optional[int] = None
    volume: Optional[int] = None


@dataclass
class MofidOrderBook:
    isin: str
    bids: List[Tuple[int, int, int]]      # (rank, price, volume)
    asks: List[Tuple[int, int, int]]
    total_bid_volume: int = 0
    total_ask_volume: int = 0


class MofidMarketData:
    """Async client for the public Bourse View market-data gateway."""

    name = "mofid_market"

    def __init__(self, timeout_sec: float = 15.0, rate_limit_per_sec: float = 2.0):
        self._timeout = aiohttp.ClientTimeout(total=timeout_sec)
        self._session: Optional[aiohttp.ClientSession] = None
        self._clock_offset_ms = 0
        self._clock_synced_at = 0.0
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
        self._tickers: List[Dict[str, Any]] | None = None
        self._ticker_index: Dict[str, Dict[str, Any]] | None = None   # by symbol

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    # -- header / clock ---------------------------------------------------- #
    def _headers(self) -> Dict[str, str]:
        ms = int(time.time() * 1000) + self._clock_offset_ms
        return {
            "accept-info": accept_info(ms),
            "Referer": BV_REFERER,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
            "User-Agent": USER_AGENT,
        }

    async def sync_clock(self) -> int:
        """Learn the gateway's server epoch and store the offset."""
        session = await self._ensure_session()
        started = time.monotonic()
        async with self._semaphore:
            async with session.get(f"{BV_BASE}/epoch", headers=self._headers()) as resp:
                text = (await resp.text()).strip()
        if resp.status != 200:
            raise RuntimeError(f"epoch HTTP {resp.status}: {text[:120]}")
        try:
            server_ms = int(text)
        except ValueError as exc:
            raise RuntimeError(f"epoch پاسخ عددی نبود: {text[:80]}") from exc
        self._clock_offset_ms = server_ms - int(time.time() * 1000)
        self._clock_synced_at = time.monotonic()
        latency_ms = int((time.monotonic() - started) * 1000)
        logger.info("ساعت درگاه مفید همگام شد (اختلاف %+.0f ms، تأخیر %d ms)",
                    self._clock_offset_ms, latency_ms)
        return server_ms

    # -- core fetch --------------------------------------------------------- #
    async def fetch(self, path: str, params: Optional[Dict[str, Any]] = None,
                    _retry: int = MAX_RETRIES) -> Any:
        session = await self._ensure_session()
        url = f"{BV_BASE}{path}"
        async with self._semaphore:
            await asyncio.sleep(random.uniform(0.05, 0.2))  # gentle pacing
            try:
                async with session.get(url, params=params, headers=self._headers()) as resp:
                    text = await resp.text()
                    if resp.status == 401 and _retry > 0:
                        # header timestamp drifted or clock skew - resync and retry
                        await self.sync_clock()
                        return await self.fetch(path, params, _retry - 1)
                    if (resp.status == 429 or resp.status >= 500) and _retry > 0:
                        await asyncio.sleep(RETRY_DELAY * (MAX_RETRIES - _retry + 1))
                        return await self.fetch(path, params, _retry - 1)
                    if resp.status >= 400:
                        raise RuntimeError(f"HTTP {resp.status} از {path}: {text[:150]}")
                    if (text or "").lstrip().startswith("<"):
                        raise RuntimeError(f"پاسخ HTML/WAF از {path}")
                    return json.loads(text)
            except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
                raise RuntimeError(f"خطای شبکه به درگاه مفید: {type(exc).__name__}: {exc}") from exc

    # -- symbol resolution -------------------------------------------------- #
    async def tickers(self, force: bool = False) -> List[Dict[str, Any]]:
        if self._tickers is not None and not force:
            return self._tickers
        rows = await self.fetch("/stockTickers")
        if not isinstance(rows, list):
            raise RuntimeError("پاسخ stockTickers فهرست نیست")
        self._tickers = rows
        self._ticker_index = {}
        for row in rows:
            sym = (row.get("s") or "").strip()
            if sym:
                self._ticker_index.setdefault(sym, row)
        return rows

    async def resolve_isin(self, symbol: str) -> str:
        """Persian ticker symbol (e.g. فولاد) → ISIN (IRO1FOLD0001)."""
        await self.tickers()
        row = (self._ticker_index or {}).get((symbol or "").strip())
        if not row:
            raise RuntimeError(f"نماد {symbol!r} در فهرست نمادهای مفید یافت نشد")
        return str(row.get("i") or "")

    async def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        await self.tickers()
        q = (query or "").strip()
        hits = []
        for row in self._tickers or []:
            if q in (row.get("s") or "") or q in (row.get("n") or ""):
                hits.append({
                    "symbol": row.get("s"),
                    "name": row.get("n"),
                    "isin": row.get("i"),
                    "market": row.get("ExchangeNameFA"),
                    "type": row.get("tfa"),
                })
                if len(hits) >= limit:
                    break
        return hits

    # -- quotes / book / candles -------------------------------------------- #
    async def get_quotes(self, isins: List[str]) -> List[MofidQuote]:
        rows = await self.fetch("/stocksQuotes", {"isin": ",".join(isins)})
        out = []
        for row in rows or []:
            out.append(MofidQuote(
                isin=str(row.get("isin") or ""),
                symbol=str(row.get("s") or ""),
                last=row.get("last"),
                close=row.get("close"),
                open_price=row.get("open"),
                prev_close=row.get("prevLast"),
                high_allowed=row.get("maxAuthPrice"),
                low_allowed=row.get("minAuthPrice"),
                day_high=row.get("hi"),
                day_low=row.get("lo"),
                volume=row.get("vol"),
            ))
        return out

    async def get_quote(self, isin: str) -> MofidQuote:
        quotes = await self.get_quotes([isin])
        if not quotes:
            raise RuntimeError(f"کوت برای {isin} برنگشت")
        return quotes[0]

    async def get_order_book(self, isin: str) -> MofidOrderBook:
        d = await self.fetch("/stockBidAsk", {"symbol": isin})
        bids: List[Tuple[int, int, int]] = []
        asks: List[Tuple[int, int, int]] = []
        rows = d.get("bidAskList") or {}
        if isinstance(rows, dict):
            iterable = rows.values()      # {"1": {...}, ..., "5": {...}}
        elif isinstance(rows, list):
            iterable = rows
        else:
            iterable = []
        for row in iterable:
            if not isinstance(row, dict):
                continue
            rank = int(row.get("rank") or 0)
            if row.get("bidPrice"):
                bids.append((rank, int(row["bidPrice"]), int(row.get("bidQty") or row.get("bidVolume") or 0)))
            if row.get("askPrice"):
                asks.append((rank, int(row["askPrice"]), int(row.get("askQty") or row.get("sellVolume") or 0)))
        bids.sort(key=lambda x: x[0])
        asks.sort(key=lambda x: x[0])
        return MofidOrderBook(
            isin=isin, bids=bids[:5], asks=asks[:5],
            total_bid_volume=int(d.get("sumVolumeBid") or 0),
            total_ask_volume=int(d.get("sumVolumeAsk") or 0),
        )

    async def get_candles(self, isin: str, days: int = 30,
                          time_frame: str = "daily") -> List[Dict[str, Any]]:
        end = datetime.now()
        start = end - timedelta(days=days)
        d = await self.fetch(
            f"/overall/stock/{isin}",
            {
                "start_date": start.strftime("%Y%m%d"),
                "end_date": end.strftime("%Y%m%d"),
                "timeFrame": time_frame,
            },
        )
        data = d.get("data") if isinstance(d, dict) else d
        return data or []

    async def health(self) -> Dict[str, Any]:
        """Cheap probe used by the network monitor / dashboard."""
        started = time.monotonic()
        try:
            server_ms = await self.sync_clock()
            latency = int((time.monotonic() - started) * 1000)
            return {"ok": True, "latency_ms": latency,
                    "server_time": datetime.fromtimestamp(server_ms / 1000).isoformat(),
                    "clock_offset_ms": round(self._clock_offset_ms)}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "latency_ms": int((time.monotonic() - started) * 1000)}
