"""免费链上异动与官方风险公告自动抓取器 (On-Chain & Announcement Monitor)。

通过公开 Telegram 链上监控频道网页预览 (t.me/s/<channel>) 与币安公告，
自动提取大额转入交易所、代币解锁、做市商充币及观察/下架标签异动。
"""

from __future__ import annotations

import asyncio
import html as html_lib
import re
import time
from typing import Any

import aiohttp


_INFLOW_KEYWORDS = (
    "to binance",
    "into binance",
    "binance deposit",
    "deposit to",
    "deposited",
    "转入币安",
    "充入币安",
    "转入交易所",
    "充币至",
)
_UNLOCK_KEYWORDS = (
    "unlock",
    "unlocked",
    "vesting",
    "大额解锁",
    "代币解锁",
    "解锁",
)
_MM_KEYWORDS = (
    "wintermute",
    "dwf labs",
    "jump trading",
    "gsr",
    "amber group",
    "做市商",
    "market maker",
)
_DELIST_KEYWORDS = (
    "delist",
    "monitoring tag",
    "观察标签",
    "下架",
    "移除",
)

_QUOTE_SUFFIXES = ("USDT", "USDC", "BUSD", "FDUSD")


def _extract_base_ticker(symbol: str) -> str:
    sym = str(symbol or "").strip().upper()
    for suf in _QUOTE_SUFFIXES:
        if sym.endswith(suf) and len(sym) > len(suf):
            sym = sym[: -len(suf)]
            break
    if sym.startswith("1000") and len(sym) > 4:
        sym = sym[4:]
    return sym


def _strip_html(raw: str) -> str:
    text = re.sub(r"<br\s*/?>", " ", raw or "", flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_onchain_messages(
    messages: list[dict[str, Any]],
    target_symbols: list[str],
) -> list[dict[str, Any]]:
    """从原始快讯/公告列表中匹配目标币种的链上抛压或风险异动。"""
    ticker_to_symbols: dict[str, list[str]] = {}
    for s in target_symbols or []:
        sym = str(s or "").strip().upper()
        base = _extract_base_ticker(sym)
        if len(base) >= 2:
            ticker_to_symbols.setdefault(base, []).append(sym)

    if not ticker_to_symbols:
        return []

    alerts: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    now_ts = time.time()

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        raw_text = str(msg.get("text") or msg.get("title") or "").strip()
        if not raw_text:
            continue
        lower = raw_text.lower()

        alert_type = None
        severity = "medium"
        if any(k in lower for k in _INFLOW_KEYWORDS):
            alert_type = "exchange_inflow"
            severity = "high"
        elif any(k in lower for k in _MM_KEYWORDS) and any(
            w in lower for w in ("transfer", "deposit", "send", "转入", "转出", "充")
        ):
            alert_type = "mm_deposit"
            severity = "high"
        elif any(k in lower for k in _UNLOCK_KEYWORDS):
            alert_type = "token_unlock"
            severity = "medium"
        elif any(k in lower for k in _DELIST_KEYWORDS):
            alert_type = "exchange_inflow"
            severity = "high"

        if not alert_type:
            continue

        matched_bases: list[str] = []
        for base in ticker_to_symbols:
            pattern = rf"(?<![A-Z0-9])\$?{re.escape(base)}(?:USDT)?(?![A-Z0-9])"
            if re.search(pattern, raw_text.upper()):
                matched_bases.append(base)

        if not matched_bases:
            continue

        source = str(msg.get("source") or "链上快讯")
        snippet = raw_text[:140] + ("..." if len(raw_text) > 140 else "")
        for base in matched_bases:
            for sym in ticker_to_symbols[base]:
                dedup_key = (sym, alert_type, snippet[:40])
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                alerts.append({
                    "symbol": sym,
                    "type": alert_type,
                    "severity": severity,
                    "summary": f"[{source}] {snippet}",
                    "source": source,
                    "url": str(msg.get("url") or ""),
                    "timestamp": float(msg.get("timestamp") or now_ts),
                })

    return alerts


async def fetch_public_telegram_messages(
    channel: str,
    *,
    proxy: str | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """抓取公开 Telegram 频道预览文本消息（失败优雅降级为空列表）。"""
    clean = str(channel or "").strip().lstrip("@")
    if not clean:
        return []
    url = f"https://t.me/s/{clean}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            kwargs: dict[str, Any] = {"headers": headers}
            if proxy:
                kwargs["proxy"] = proxy
            async with session.get(url, **kwargs) as resp:
                if resp.status != 200:
                    return []
                body = await resp.text()
    except Exception:
        return []

    blocks = re.findall(
        r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
        body,
        flags=re.DOTALL | re.IGNORECASE,
    )
    items: list[dict[str, Any]] = []
    for block in blocks[-max(1, int(limit)):]:
        clean_text = _strip_html(block)
        if clean_text:
            items.append({
                "source": f"TG:{clean}",
                "text": clean_text,
                "url": url,
                "timestamp": time.time(),
            })
    return items


class OnchainAlertFetcher:
    """整合多公开链上频道与币安公告的低频异动抓取器。"""

    def __init__(self, proxy: str | None = None, channels: list[str] | None = None):
        self.proxy = proxy or None
        self.channels = list(channels or ["lookonchain", "EmberCN"])

    def update_settings(self, *, proxy: str | None = None, channels: list[str] | None = None) -> None:
        if proxy is not None:
            self.proxy = proxy or None
        if channels is not None:
            self.channels = [str(c).strip().lstrip("@") for c in channels if str(c).strip()]

    async def collect_alerts(
        self,
        target_symbols: list[str],
        *,
        announcements: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        tasks = [
            fetch_public_telegram_messages(ch, proxy=self.proxy, limit=12)
            for ch in self.channels
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True) if tasks else []
        raw_messages: list[dict[str, Any]] = []
        for res in results:
            if isinstance(res, list):
                raw_messages.extend(res)
        for ann in announcements or []:
            if isinstance(ann, dict) and ann.get("title"):
                raw_messages.append({
                    "source": str(ann.get("source") or "币安公告"),
                    "text": str(ann.get("title")),
                    "url": str(ann.get("url") or ""),
                    "timestamp": time.time(),
                })
        return parse_onchain_messages(raw_messages, target_symbols)
