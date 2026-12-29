"""市场简报专用的只读观察规则。信号不进入交易引擎或审批队列。"""
from __future__ import annotations

import math
import re

import numpy as np

from src.strategies.opportunity_detectors import detect_structure_reversal
from src.strategies.strategy import calc_atr, calc_rsi

HOUR_MS = 3_600_000
MIN_TURNOVER = 20_000_000
SCAN_LIMIT = 24


def liquid_market(tickers: list, now_ms: int) -> list[dict]:
    """只统计有近期成交的 USDT 标的；客户端在限流时可能返回旧缓存。"""
    quotes = {}
    for row in tickers:
        try:
            symbol = row["symbol"]
            price = float(row["lastPrice"])
            turnover = float(row["quoteVolume"])
            change = float(row["priceChangePercent"])
            age = now_ms - int(row["closeTime"])
            if (not re.fullmatch(r"[A-Z0-9]{2,20}USDT", symbol)
                    or not all(map(math.isfinite, (price, turnover, change)))
                    or price <= 0 or turnover < MIN_TURNOVER or not -60_000 <= age <= 300_000):
                continue
            quotes[symbol] = dict(symbol=symbol, price=price, change=round(change, 2), turnover=turnover)
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
    return sorted(quotes.values(), key=lambda q: -q["turnover"])


def scan_sample(quotes: list[dict], watchlist: list[str]) -> list[dict]:
    """自选、成交额和涨跌两侧均抽样，避免按涨幅截断只看到一侧。"""
    index = {q["symbol"]: q for q in quotes}
    watch = [s for s in watchlist if s in index][:6]
    movers = sorted(quotes, key=lambda q: q["change"])
    symbols = ["BTCUSDT", "ETHUSDT", *watch]
    for low, high, liquid in zip(movers, reversed(movers), quotes):
        symbols.extend([low["symbol"], high["symbol"], liquid["symbol"]])
    return [index[s] for s in dict.fromkeys(symbols) if s in index][:SCAN_LIMIT]


def evaluate_watch(quote: dict, klines: list, now_ms: int) -> dict | None:
    """最新 72 根连续、已收盘的 1h K 线；资料不完整与无信号分别处理。"""
    end = now_ms // HOUR_MS * HOUR_MS - 1
    rows = [bar for bar in klines if int(bar[6]) <= end][-72:]
    if len(rows) < 72 or any(int(bar[6]) != end - i * HOUR_MS for i, bar in enumerate(reversed(rows))):
        raise ValueError("1h K 线缺失或过期")
    data = np.asarray([bar[1:6] for bar in rows], dtype=float)
    op, hi, lo, close, volume = data.T
    if (not np.isfinite(data).all() or (lo <= 0).any() or (volume < 0).any()
            or (lo > np.minimum(op, close)).any() or (hi < np.maximum(op, close)).any()):
        raise ValueError("1h K 线异常")

    floor, ceiling = float(lo.min()), float(hi.max())
    width = ceiling - floor
    avg_vol = float(volume[-21:-1].mean())
    if width <= 0 or avg_vol <= 0 or volume[-1] <= 0:
        return None
    price = quote["price"]
    pct = (price - floor) / width
    low, high = float(lo[-3:].min()), float(hi[-3:].max())
    # 必须刚测试过区间边缘，且价格尚未越过局部极值、也未远离观察区。
    if low <= price and (low - floor) / width <= .2 and pct <= .4:
        long = True
    elif price <= high and (ceiling - high) / width <= .2 and pct >= .6:
        long = False
    else:
        return None

    side = "LONG" if long else "SHORT"
    atr = float(calc_atr(hi, lo, close)[-1])
    rsi = calc_rsi(close)
    reversal = detect_structure_reversal(close, hi, lo, volume, rsi, atr)
    evidence = []
    if reversal and reversal["side_en"] == side:
        evidence.append(reversal["entry_zone"].split("：")[-1])
    if (long and min(rsi[-3:]) <= 35) or (not long and max(rsi[-3:]) >= 65):
        evidence.append("RSI 触及弱势区" if long else "RSI 触及强势区")
    wick = np.minimum(op, close) - lo if long else hi - np.maximum(op, close)
    pivot = int(np.argmin(lo[-3:]) if long else np.argmax(hi[-3:])) - 3
    if wick[pivot] >= max(.35 * atr, .45 * (hi[pivot] - lo[pivot])) and wick[pivot] > 0:
        evidence.append("低位长下影" if long else "高位长上影")
    if not evidence or (long and close[-1] <= low) or (not long and close[-1] >= high):
        return None

    trigger = float(hi[-3:-1].max() if long else lo[-3:-1].min())
    ratio = float(volume[-1] / avg_vol)
    crossed = min(close[-1], price) > trigger if long else max(close[-1], price) < trigger
    confirmed = crossed and ratio >= 1.2
    return {
        **quote, "side": side, "stage": "CONFIRMED" if confirmed else "WATCH",
        "trigger": trigger, "invalid": low if long else high,
        "range_pct": round(pct * 100, 1), "rsi": round(float(rsi[-1]), 1),
        "volume_ratio": round(ratio, 2), "reason": " · ".join(evidence),
        "bar_close_ms": end,
    }
