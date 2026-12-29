"""构建相同口径的网页和邮件快照，仅依赖公开行情和资讯。"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from src.ai.news_fetcher import article_url
from src.strategies.reversal_watch import HOUR_MS, evaluate_watch, liquid_market, scan_sample

BEIJING = timezone(timedelta(hours=8))
LOG = logging.getLogger(__name__)
TOPICS = (
    ("风险事件", r"\bhack\w*|\bexploit\w*|bankrupt|delist|suspend|被盗|暂停|下架|清算"),
    ("宏观监管", r"\b(?:fed|sec|cpi|fomc|rates?)\b|regulat|美联储|利率|监管|通胀"),
    ("资金动向", r"\betfs?\b|inflows?|outflows?|whales?|liquidat|资金|巨鲸|爆仓"),
    ("项目进展", r"launch|upgrad|unlock|mainnet|listing|上线|升级|解锁"),
)
ALIASES = {
    "BTCUSDT": r"\bbitcoin\b|比特币", "ETHUSDT": r"\bethereum\b|以太坊",
    "SOLUSDT": r"\bsolana\b", "DOGEUSDT": r"\bdogecoin\b", "XRPUSDT": r"\bripple\b",
}


def _published(value) -> float:
    raw = str(value).strip()
    try:
        if raw.isdigit():
            return int(raw) / (1000 if len(raw) > 10 else 1)
        try:
            dt = parsedate_to_datetime(raw)
        except ValueError:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else 0
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def select_news(rows: list[dict], symbols: list[str], now: float) -> list[dict]:
    """只列有可靠时间的 24h 标题。先保留候选相关新闻，再补足时间线。"""
    matchers = {}
    for symbol in dict.fromkeys([*symbols, *ALIASES]):
        coin = re.escape(symbol[:-4])
        pattern = rf"(?<![A-Za-z0-9]){coin}(?:USDT)?(?![A-Za-z0-9])"
        matchers[symbol] = re.compile(pattern + ("|" + ALIASES[symbol] if symbol in ALIASES else ""), re.I)
    items, seen, urls = [], set(), set()
    for row in sorted(rows, key=lambda r: (bool(r.get("cached")), -_published(r.get("time")))):
        ts = _published(row.get("time"))
        title = " ".join(str(row.get("title") or "").split())[:300]
        key = re.sub(r"[\W_]+", "", title.casefold())
        url = article_url(row.get("url"))
        if (not 0 <= now - ts <= 86400 or not key or key in seen or (url and url in urls)):
            continue
        seen.add(key)
        urls.add(url)
        source = str(row.get("source") or "市场快讯")
        topic = next((name for name, expr in TOPICS if re.search(expr, title, re.I)),
                     "交易所公告" if source == "币安公告" else "市场动态")
        items.append({
            "title": title, "source": source, "url": url, "topic": topic,
            "time": datetime.fromtimestamp(ts, BEIJING).strftime("%m-%d %H:%M"),
            "symbols": [sym for sym, matcher in matchers.items() if matcher.search(title)][:4],
            "cached": bool(row.get("cached")),
        })
    relevant = [item for item in items if set(symbols).intersection(item["symbols"])][:4]
    chinese = [item for item in items if item["source"] == "PANews"][:3]
    chosen = []
    for item in relevant + chinese + items:
        if item not in chosen:
            chosen.append(item)
        if len(chosen) == 10:
            break
    return [item for item in items if item in chosen]


class MarketBrief:
    """对并发请求合并抓取；整点强制换批，避免拿上一个小时推送。"""

    def __init__(self, client, news_fetcher, symbols):
        self.client, self.news, self.symbols = client, news_fetcher, symbols
        self.lock = asyncio.Lock()
        self.cached = None
        self.last_good = None

    def _busy(self):
        client = self.client
        return client.is_rate_limited() or (
            getattr(client, "_used_weight_1m", 0) >= 1600
            and time.time() - getattr(client, "_used_weight_ts", 0) < 60
        )

    async def _market(self, now_ms):
        if self._busy():
            raise RuntimeError("rate limited")
        quotes = liquid_market(await self.client.get_all_tickers(), now_ms)
        if not quotes:
            raise ValueError("no recent quotes")
        sample = scan_sample(quotes, self.symbols)
        sem = asyncio.Semaphore(2)

        async def inspect(quote):
            async with sem:
                if self._busy():
                    raise RuntimeError("rate limited")
                rows = await self.client.get_klines(quote["symbol"], "1h", 76)
                return evaluate_watch(quote, rows, now_ms)

        rows = await asyncio.gather(*(inspect(q) for q in sample), return_exceptions=True)
        hits = [row for row in rows if isinstance(row, dict)]
        hits.sort(key=lambda item: (item["stage"] != "CONFIRMED", -item["volume_ratio"]))
        completed = sum(not isinstance(r, BaseException) for r in rows)
        return {
            "total": len(quotes), "scanned": completed, "requested": len(sample),
            "up": sum(q["change"] > 0 for q in quotes),
            "down": sum(q["change"] < 0 for q in quotes),
            "leaders": [q for q in sample if q["symbol"] in ("BTCUSDT", "ETHUSDT")],
            "gainer": max(quotes, key=lambda q: q["change"]),
            "loser": min(quotes, key=lambda q: q["change"]),
            "longs": [hit for hit in hits if hit["side"] == "LONG"][:4],
            "shorts": [hit for hit in hits if hit["side"] == "SHORT"][:4],
        }

    async def snapshot(self) -> dict:
        async with self.lock:
            now = time.time()
            if self.cached and int(now // 3600) == int(self.cached["ts"] // 3600):
                ttl = 300 if (self.cached["market"] or {}).get("scanned") else 60
                if 0 <= now - self.cached["ts"] < ttl:
                    return self.cached
            news = self.news
            now_ms = int(now * 1000)
            market, articles = await asyncio.gather(
                asyncio.wait_for(self._market(now_ms), timeout=20),
                asyncio.wait_for(news.fetch_all(), timeout=12),
                return_exceptions=True,
            )
            warnings = []
            stamp = datetime.fromtimestamp(now, BEIJING).strftime("%Y-%m-%d %H:%M")
            if isinstance(market, BaseException):
                LOG.warning("Market brief: market unavailable (%s)", type(market).__name__)
                if "Binance API Error 451" in str(market):
                    warnings.append("币安行情在当前地区不可用（HTTP 451），暂停信号判断")
                elif self._busy():
                    warnings.append("行情限流，暂停信号判断")
                else:
                    warnings.append("未取得新鲜行情，本轮暂停判断")
                market = None
            else:
                if market["scanned"] < market["requested"]:
                    warnings.append(f'仅取得 {market["scanned"]}/{market["requested"]} 个标的的完整小时线')
                if market["scanned"]:
                    self.last_good = (now, stamp, market)
            hits = market["longs"] + market["shorts"] if market else []
            raw = getattr(news, "brief_news", articles) if isinstance(articles, list) else []
            headlines = select_news(raw, [hit["symbol"] for hit in hits], now)
            sources = dict(getattr(news, "source_status", {})) if isinstance(articles, list) else {}
            if not headlines:
                warnings.append("资讯源暂不可用" if not raw else "近 24 小时暂无可核实时间的新闻")
            elif any(v != "ok" for v in sources.values()):
                warnings.append("本轮未更新：" + "、".join(k for k, v in sources.items() if v != "ok"))
            topics = Counter(h["topic"] for h in headlines)
            summary = []
            if market:
                summary.append(f'{market["total"]} 个活跃合约中，{market["up"]} 个上涨、{market["down"]} 个下跌。')
                if market["scanned"]:
                    confirmed = sum(hit["stage"] == "CONFIRMED" for hit in hits)
                    summary.append(f"本期入选 {len(hits)} 个观察标的，{confirmed} 个满足放量确认条件。")
            if topics:
                summary.append("要闻聚焦" + "、".join(f"{name}（{n} 条）" for name, n in topics.most_common(2)) + "。")
            previous = None
            if not market and self.last_good and now - self.last_good[0] < 3600:
                previous = {"time": self.last_good[1], "market": self.last_good[2]}
            self.cached = {
                "ts": now, "generated_at": stamp, "summary": "".join(summary),
                "bar_end": datetime.fromtimestamp((now_ms // HOUR_MS) * 3600, BEIJING).strftime("%m-%d %H:%M"),
                "market": market, "previous": previous, "news": headlines,
                "sources": sources, "warnings": warnings,
            }
            return self.cached
