"""选币雷达引擎 v3.0 — 大盘 Regime 定调 + 标的池分层 + 相对强度 RS + 防追高评估。"""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from datetime import datetime
from typing import Any

import numpy as np

from strategy import calc_atr, calc_ema, detect_main_force_intent
from src.strategies.opportunity_detectors import (
    SETUP_TYPES,
    TIER_MIN_ATR_PCT,
    TickerAnomalyTracker,
    detect_best_opportunity,
)

CORE_TIER1_SYMBOLS: frozenset[str] = frozenset({
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "SUIUSDT",
})

TIER_LABELS: dict[str, str] = {
    "TIER_1_CORE": "核心主流",
    "TIER_2_LIQUID": "高流波段",
    "TIER_3_ALT": "活跃弹性",
}

REGIME_LABELS: dict[str, str] = {
    "BULL_TREND": "多头趋势",
    "BEAR_TREND": "空头趋势",
    "RANGE_CHOP": "震荡拉锯",
    "HIGH_VOL_SHOCK": "高波动异动",
    "UNKNOWN": "数据待同步",
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _extract_ohlc(klines: list[Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if not klines:
        empty = np.array([], dtype=float)
        return empty, empty, empty, empty
    if isinstance(klines[0], dict):
        opens = np.array([_safe_float(k.get("open", k.get("close", 0))) for k in klines], dtype=float)
        highs = np.array([_safe_float(k.get("high", k.get("close", 0))) for k in klines], dtype=float)
        lows = np.array([_safe_float(k.get("low", k.get("close", 0))) for k in klines], dtype=float)
        closes = np.array([_safe_float(k.get("close", 0)) for k in klines], dtype=float)
        return opens, highs, lows, closes
    opens = np.array([_safe_float(k[1]) for k in klines], dtype=float)
    highs = np.array([_safe_float(k[2]) for k in klines], dtype=float)
    lows = np.array([_safe_float(k[3]) for k in klines], dtype=float)
    closes = np.array([_safe_float(k[4]) for k in klines], dtype=float)
    return opens, highs, lows, closes


def classify_symbol_tier(
    symbol: str,
    quote_volume_24h: float,
    core_symbols: set[str] | frozenset[str] | None = None,
) -> str:
    """将合约按流动性与主流地位划分为 TIER_1_CORE / TIER_2_LIQUID / TIER_3_ALT。"""
    sym = str(symbol or "").upper().strip()
    cores = core_symbols if core_symbols is not None else CORE_TIER1_SYMBOLS
    qv = _safe_float(quote_volume_24h, 0.0)
    if sym in cores or qv >= 200_000_000:
        return "TIER_1_CORE"
    if qv >= 50_000_000:
        return "TIER_2_LIQUID"
    return "TIER_3_ALT"


def evaluate_market_regime(
    btc_klines_1h: list[Any] | None,
    btc_klines_4h: list[Any] | None = None,
    eth_klines_1h: list[Any] | None = None,
) -> dict[str, Any]:
    """根据 BTC 1H / 4H 与 ETH 1H 闭合 K 线评估当前市场所处的宏观 Regime。"""
    now_str = datetime.now().strftime("%H:%M:%S")
    if not btc_klines_1h or len(btc_klines_1h) < 60:
        return {
            "regime": "UNKNOWN",
            "label": REGIME_LABELS["UNKNOWN"],
            "btc_price": 0.0,
            "btc_change_4h": 0.0,
            "btc_atr_pct": 0.0,
            "eth_change_4h": 0.0,
            "allow_long": True,
            "allow_short": True,
            "long_bias": 0.0,
            "short_bias": 0.0,
            "size_multiplier": 0.8,
            "min_score_delta": 5.0,
            "summary": "大盘基准 K 线样本不足，暂按保守中性参数扫描。",
            "updated_at": now_str,
        }

    _, highs, lows, closes = _extract_ohlc(btc_klines_1h)
    btc_price = float(closes[-1]) if len(closes) else 0.0
    if btc_price <= 0:
        return {
            "regime": "UNKNOWN",
            "label": REGIME_LABELS["UNKNOWN"],
            "btc_price": 0.0,
            "btc_change_4h": 0.0,
            "btc_atr_pct": 0.0,
            "eth_change_4h": 0.0,
            "allow_long": True,
            "allow_short": True,
            "long_bias": 0.0,
            "short_bias": 0.0,
            "size_multiplier": 0.8,
            "min_score_delta": 5.0,
            "summary": "BTC 现价异常，暂按保守中性参数扫描。",
            "updated_at": now_str,
        }

    ema21 = calc_ema(closes, 21)
    ema55 = calc_ema(closes, 55)
    atr_arr = calc_atr(highs, lows, closes, 14)
    atr_now = float(atr_arr[-1]) if not np.isnan(atr_arr[-1]) else 0.0
    btc_atr_pct = (atr_now / btc_price * 100.0) if btc_price > 0 else 0.0

    ema21_now = float(ema21[-1])
    ema21_prev = float(ema21[-5]) if len(ema21) >= 6 else float(ema21[0])
    ema55_now = float(ema55[-1])
    ema21_slope_pct = ((ema21_now - ema21_prev) / ema21_prev * 100.0) if ema21_prev > 0 else 0.0

    btc_change_4h = ((btc_price - float(closes[-5])) / float(closes[-5]) * 100.0) if len(closes) >= 5 and closes[-5] > 0 else 0.0
    btc_change_24h = ((btc_price - float(closes[-25])) / float(closes[-25]) * 100.0) if len(closes) >= 25 and closes[-25] > 0 else 0.0

    # 近 3 根 1H K 线最大单根振幅（用于识别剧烈插针/异动）
    recent_ranges = [
        (float(highs[i]) - float(lows[i])) / float(closes[i]) * 100.0
        for i in range(max(0, len(closes) - 3), len(closes))
        if closes[i] > 0
    ]
    max_recent_bar_pct = max(recent_ranges) if recent_ranges else 0.0

    # 4H 高周期共振确认
    htf_dir = 0
    if btc_klines_4h and len(btc_klines_4h) >= 55:
        _, _, _, c4 = _extract_ohlc(btc_klines_4h)
        e21_4 = float(calc_ema(c4, 21)[-1])
        e55_4 = float(calc_ema(c4, 55)[-1])
        if float(c4[-1]) > e21_4 > e55_4:
            htf_dir = 1
        elif float(c4[-1]) < e21_4 < e55_4:
            htf_dir = -1

    eth_change_4h = 0.0
    if eth_klines_1h and len(eth_klines_1h) >= 5:
        _, _, _, ec = _extract_ohlc(eth_klines_1h)
        if ec[-5] > 0:
            eth_change_4h = (float(ec[-1]) - float(ec[-5])) / float(ec[-5]) * 100.0

    # 1. 剧烈高波动插针优先识别
    if btc_atr_pct >= 2.2 or max_recent_bar_pct >= 3.8 or abs(btc_change_4h) >= 5.0:
        regime = "HIGH_VOL_SHOCK"
        allow_long = btc_change_4h >= -2.5
        allow_short = btc_change_4h <= 2.5
        long_bias = -6.0
        short_bias = -6.0
        size_multiplier = 0.5
        min_score_delta = 12.0
        summary = (
            f"BTC 1H ATR {btc_atr_pct:.2f}% / 近3根最大振幅 {max_recent_bar_pct:.2f}%，"
            "盘面处于高波动异动期：仓位减半 (0.5x)，提高入场门槛防插针。"
        )
    # 2. 多头趋势
    elif (
        btc_price > ema21_now
        and ema21_now > ema55_now
        and ema21_slope_pct >= 0.12
        and htf_dir >= 0
    ):
        regime = "BULL_TREND"
        allow_long = True
        allow_short = False
        long_bias = 10.0
        short_bias = -15.0
        size_multiplier = 1.0
        min_score_delta = 0.0
        summary = (
            f"BTC 处于 1H 多头趋势（现价 {btc_price:,.1f} > EMA21 > EMA55，4H {btc_change_4h:+.2f}%）："
            "优先顺势做多领涨强势标的，严格限制逆势空单。"
        )
    # 3. 空头趋势
    elif (
        btc_price < ema21_now
        and ema21_now < ema55_now
        and ema21_slope_pct <= -0.12
        and htf_dir <= 0
    ):
        regime = "BEAR_TREND"
        allow_long = False
        allow_short = True
        long_bias = -15.0
        short_bias = 10.0
        size_multiplier = 1.0
        min_score_delta = 0.0
        summary = (
            f"BTC 处于 1H 空头趋势（现价 {btc_price:,.1f} < EMA21 < EMA55，4H {btc_change_4h:+.2f}%）："
            "优先顺势做空弱势破位标的，严禁盲目左侧接飞刀。"
        )
    # 4. 震荡拉锯
    else:
        regime = "RANGE_CHOP"
        allow_long = True
        allow_short = True
        long_bias = 0.0
        short_bias = 0.0
        size_multiplier = 0.7
        min_score_delta = 8.0
        summary = (
            f"BTC 1H 均线缠绕震荡（4H {btc_change_4h:+.2f}%，ATR {btc_atr_pct:.2f}%）："
            "收缩仓位至 0.7x，提高门槛仅做高盈亏比结构位。"
        )

    return {
        "regime": regime,
        "label": REGIME_LABELS[regime],
        "btc_price": round(btc_price, 2),
        "btc_change_4h": round(btc_change_4h, 2),
        "btc_change_24h": round(btc_change_24h, 2),
        "btc_atr_pct": round(btc_atr_pct, 2),
        "eth_change_4h": round(eth_change_4h, 2),
        "allow_long": allow_long,
        "allow_short": allow_short,
        "long_bias": long_bias,
        "short_bias": short_bias,
        "size_multiplier": size_multiplier,
        "min_score_delta": min_score_delta,
        "summary": summary,
        "updated_at": now_str,
    }


def compute_relative_strength(
    sym_closes: np.ndarray | list[float],
    btc_closes: np.ndarray | list[float] | None,
    change_24h: float = 0.0,
    btc_change_24h: float = 0.0,
    bars_per_hour: int = 4,
) -> dict[str, Any]:
    """计算标的相对于 BTC 的多周期超额强弱 (1H / 4H / 24H)。"""
    sym_arr = np.asarray(sym_closes, dtype=float) if sym_closes is not None else np.array([], dtype=float)
    btc_arr = np.asarray(btc_closes, dtype=float) if btc_closes is not None else np.array([], dtype=float)

    def _ret(arr: np.ndarray, lookback: int) -> float:
        if len(arr) <= lookback or lookback <= 0:
            return 0.0
        base = float(arr[-1 - lookback])
        if base <= 0:
            return 0.0
        return (float(arr[-1]) - base) / base * 100.0

    b1 = max(1, int(bars_per_hour))
    b4 = max(4, int(bars_per_hour * 4))

    sym_1h = _ret(sym_arr, b1)
    sym_4h = _ret(sym_arr, b4)
    btc_1h = _ret(btc_arr, b1) if len(btc_arr) > b1 else 0.0
    btc_4h = _ret(btc_arr, b4) if len(btc_arr) > b4 else 0.0

    diff_1h = sym_1h - btc_1h
    diff_4h = sym_4h - btc_4h
    diff_24h = _safe_float(change_24h) - _safe_float(btc_change_24h)

    rs_vs_btc = round(diff_4h * 0.50 + diff_24h * 0.30 + diff_1h * 0.20, 2)
    rs_score = round(max(-100.0, min(100.0, rs_vs_btc * 12.0)), 1)

    if rs_vs_btc >= 1.5:
        rs_label = "领涨强势"
    elif rs_vs_btc <= -1.5:
        rs_label = "明显弱于大盘"
    else:
        rs_label = "跟随大盘"

    return {
        "rs_vs_btc": rs_vs_btc,
        "rs_score": rs_score,
        "rs_label": rs_label,
        "diff_1h": round(diff_1h, 2),
        "diff_4h": round(diff_4h, 2),
        "diff_24h": round(diff_24h, 2),
    }


def evaluate_chase_risk(
    closes: np.ndarray | list[float],
    ema21: float,
    atr: float,
    direction: str,
) -> dict[str, Any]:
    """评估当前价格相对 EMA21 的乖离度与短期爆发幅度，识别追高/追空过热风险。"""
    arr = np.asarray(closes, dtype=float)
    if len(arr) < 4 or arr[-1] <= 0 or atr <= 0 or ema21 <= 0:
        return {
            "chase_risk": "LOW",
            "dist_ema21_atr": 0.0,
            "recent_3bar_pct": 0.0,
            "entry_zone": "结构正常，可按计划挂单",
            "score_adjustment": 0.0,
        }

    price = float(arr[-1])
    atr_pct = atr / price * 100.0
    side_sign = 1.0 if str(direction).upper() == "LONG" else -1.0
    dist_ema21_atr = ((price - float(ema21)) / float(atr)) * side_sign

    base3 = float(arr[-4]) if arr[-4] > 0 else price
    recent_3bar_move = ((price - base3) / base3 * 100.0) * side_sign

    if dist_ema21_atr > 2.2 or recent_3bar_move > max(3.2 * atr_pct, 4.5):
        chase_risk = "HIGH"
        adj = -18.0
        zone = "短期拉升过远，严禁现价追单，建议等回踩 EMA21 附近"
    elif dist_ema21_atr > 1.5 or recent_3bar_move > max(2.2 * atr_pct, 3.0):
        chase_risk = "MEDIUM"
        adj = -8.0
        zone = "已有一定乖离，建议小仓或挂限价回调单"
    elif 0.0 <= dist_ema21_atr <= 1.2:
        chase_risk = "LOW"
        adj = 8.0
        zone = "处于健康回踩/贴近均线启动区，盈亏比友好"
    else:
        chase_risk = "LOW"
        adj = 0.0
        zone = "结构正常，按计划止损入场"

    return {
        "chase_risk": chase_risk,
        "dist_ema21_atr": round(dist_ema21_atr, 2),
        "recent_3bar_pct": round(recent_3bar_move, 2),
        "entry_zone": zone,
        "score_adjustment": adj,
    }


class MarketSelector:
    """v3.0 选币雷达引擎：大盘定调 -> 流动性分层 -> 5 维标准评分 -> READY/WATCH/AVOID 分级。"""

    WEIGHTS: dict[str, float] = {
        "regime_fit": 0.20,
        "trend_structure": 0.30,
        "relative_strength": 0.20,
        "entry_quality": 0.15,
        "flow_smart_money": 0.15,
    }

    def __init__(self, cfg: dict[str, Any] | None = None):
        self.cfg = cfg or {}
        self._regime_cache: dict[str, Any] | None = None
        self._anomaly_tracker = TickerAnomalyTracker()

    def update_config(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg or {}

    def score_candidate(
        self,
        *,
        direction: str,
        tech_score: float,
        htf_aligned: bool,
        regime: dict[str, Any],
        rs_info: dict[str, Any],
        chase_info: dict[str, Any],
        smart_money: dict[str, Any] | None = None,
        intent_info: dict[str, Any] | None = None,
        min_ready_score: float = 62.0,
        setup_type: str = "",
    ) -> dict[str, Any]:
        """计算 0~100 五维加权选币分及 READY / WATCH / AVOID 可执行级别。"""
        side = "LONG" if str(direction).upper() == "LONG" else "SHORT"
        dir_sign = 1.0 if side == "LONG" else -1.0
        is_overextended_short = setup_type == "OVEREXTENDED_SHORT" and side == "SHORT"

        # 1. 大盘契合度 (0~100)：允许「高位滞涨空」在大盘多头趋势中挖掘超买见顶做空
        r_name = regime.get("regime", "UNKNOWN")
        allow_dir = regime.get("allow_long", True) if side == "LONG" else regime.get("allow_short", True)
        if is_overextended_short:
            allow_dir = True
            regime_fit = 76.0 if r_name == "BULL_TREND" else 88.0
        elif r_name == "BULL_TREND":
            regime_fit = 92.0 if side == "LONG" else 22.0
        elif r_name == "BEAR_TREND":
            regime_fit = 92.0 if side == "SHORT" else 22.0
        elif r_name == "HIGH_VOL_SHOCK":
            regime_fit = 56.0 if allow_dir else 28.0
        elif r_name == "RANGE_CHOP":
            regime_fit = 66.0
        else:
            regime_fit = 60.0

        # 2. 技术与趋势结构 (0~100)
        aligned_tech = max(0.0, min(100.0, abs(_safe_float(tech_score)) * 1.15))
        if htf_aligned:
            aligned_tech = min(100.0, aligned_tech + 12.0)
        trend_structure = round(aligned_tech, 1)

        # 3. 相对 BTC 强度 (0~100): 做多奖领涨；高位滞涨空看重超额涨幅过热
        if is_overextended_short:
            relative_strength = round(max(55.0, min(95.0, 62.0 + max(0.0, _safe_float(rs_info.get("rs_vs_btc"), 0.0)) * 5.0)), 1)
        else:
            directional_rs = _safe_float(rs_info.get("rs_vs_btc"), 0.0) * dir_sign
            relative_strength = round(max(10.0, min(100.0, 55.0 + directional_rs * 9.0)), 1)

        # 4. 入场位置健康度 (0~100): 高位滞涨空偏离越大反抽挂空盈亏比越好
        chase_risk = chase_info.get("chase_risk", "LOW")
        if is_overextended_short:
            entry_quality = 84.0
        elif chase_risk == "LOW":
            entry_quality = 82.0 + (8.0 if chase_info.get("score_adjustment", 0) > 0 else 0.0)
        elif chase_risk == "MEDIUM":
            entry_quality = 58.0
        else:
            entry_quality = 24.0

        if intent_info:
            intent = intent_info.get("intent")
            conf = _safe_float(intent_info.get("confidence"), 0.0)
            if conf >= 55:
                if side == "LONG" and intent in ("洗盘", "吸筹"):
                    entry_quality = min(100.0, entry_quality + 10.0)
                elif side == "LONG" and intent == "出货":
                    entry_quality = max(10.0, entry_quality - 25.0)
                elif side == "SHORT" and intent == "出货":
                    entry_quality = min(100.0, entry_quality + 10.0)
                elif side == "SHORT" and intent in ("洗盘", "吸筹"):
                    entry_quality = max(10.0, entry_quality - 25.0)
        entry_quality = round(max(0.0, min(100.0, entry_quality)), 1)

        # 5. 聪明钱与资金流 (0~100)
        if smart_money and _safe_float(smart_money.get("data_quality"), 0.0) > 0:
            sm_dir_score = _safe_float(smart_money.get("score"), 0.0) * dir_sign
            flow_smart_money = round(max(10.0, min(100.0, 55.0 + sm_dir_score * 0.9)), 1)
        else:
            flow_smart_money = 55.0

        breakdown = {
            "regime_fit": round(regime_fit, 1),
            "trend_structure": round(trend_structure, 1),
            "relative_strength": round(relative_strength, 1),
            "entry_quality": round(entry_quality, 1),
            "flow_smart_money": round(flow_smart_money, 1),
        }

        selection_score = round(
            breakdown["regime_fit"] * self.WEIGHTS["regime_fit"]
            + breakdown["trend_structure"] * self.WEIGHTS["trend_structure"]
            + breakdown["relative_strength"] * self.WEIGHTS["relative_strength"]
            + breakdown["entry_quality"] * self.WEIGHTS["entry_quality"]
            + breakdown["flow_smart_money"] * self.WEIGHTS["flow_smart_money"],
            1,
        )

        ready_threshold = min_ready_score + _safe_float(regime.get("min_score_delta"), 0.0)
        if not allow_dir and r_name in ("BULL_TREND", "BEAR_TREND") and not is_overextended_short:
            actionable = "AVOID"
        elif selection_score >= ready_threshold and (chase_risk != "HIGH" or is_overextended_short):
            actionable = "READY"
        elif selection_score >= 48.0:
            actionable = "WATCH"
        else:
            actionable = "AVOID"

        return {
            "selection_score": selection_score,
            "score_breakdown": breakdown,
            "actionable": actionable,
            "ready_threshold": round(ready_threshold, 1),
        }

    async def get_market_regime(self, client: Any, force: bool = False) -> dict[str, Any]:
        """获取并缓存当前 BTC/ETH 大盘 Regime。"""
        now = time.time()
        if not force and self._regime_cache and now - self._regime_cache["ts"] < 60:
            return self._regime_cache["data"]

        btc_1h: list[Any] = []
        btc_4h: list[Any] = []
        eth_1h: list[Any] = []
        try:
            res = await asyncio.gather(
                client.get_klines("BTCUSDT", "2h", 120),
                client.get_klines("BTCUSDT", "4h", 100),
                client.get_klines("ETHUSDT", "2h", 60),
                return_exceptions=True,
            )
            if not isinstance(res[0], Exception) and isinstance(res[0], list):
                btc_1h = res[0][:-1] if len(res[0]) > 1 else res[0]
            if not isinstance(res[1], Exception) and isinstance(res[1], list):
                btc_4h = res[1][:-1] if len(res[1]) > 1 else res[1]
            if not isinstance(res[2], Exception) and isinstance(res[2], list):
                eth_1h = res[2][:-1] if len(res[2]) > 1 else res[2]
        except Exception:
            pass

        regime = evaluate_market_regime(btc_1h, btc_4h, eth_1h)
        self._regime_cache = {"ts": now, "data": regime}
        return regime

    async def scan_market(
        self,
        trader: Any,
        *,
        limit: int = 8,
        tier_filter: str = "all",
        only_ready: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """执行完整 v3.0 选币扫描管线，返回兼容旧字段且带 5 维评分与 Regime 的结果。"""
        now = time.time()
        market_selection = trader._market_selection_cfg()
        if not trader.symbols and not market_selection.get("allow_all_symbols", False):
            return {
                "error": "尚未配置交易白名单，请在策略设置中填写合约代码",
                "items": [],
                "balance": 0,
                "market_regime": await self.get_market_regime(trader.client, force=force),
                "ts": datetime.now().strftime("%H:%M:%S"),
                "note": "自动交易只允许白名单品种，系统不会扫描全市场",
            }

        account_warning = None
        open_positions: list[dict[str, Any]] = []
        try:
            account = await trader.client.get_account()
            balance = float(account.get("availableBalance") or account["totalWalletBalance"])
            try:
                raw_pos = await trader.client.get_positions()
                open_positions = [p for p in (raw_pos or []) if abs(float(p.get("positionAmt", 0) or 0)) > 0]
            except Exception:
                open_positions = []
        except Exception as e:
            balance = 1000.0
            account_warning = f"实盘账户未就绪 ({e})，已启用 1000U 模拟基准测算推荐"

        try:
            tickers = await trader.client.get_all_tickers()
        except Exception as e:
            return {
                "error": f"获取行情失败: {e}",
                "items": [],
                "balance": round(balance, 2),
                "market_regime": await self.get_market_regime(trader.client, force=force),
            }

        regime = await self.get_market_regime(trader.client, force=force)

        # 获取与工作周期对应的 BTC 闭合 K 线用于相对强度计算
        btc_closes = np.array([], dtype=float)
        try:
            btc_iv_klines = trader._closed_kline_rows(
                await trader.client.get_klines("BTCUSDT", trader.interval, 120)
            )
            if len(btc_iv_klines) >= 20:
                btc_closes = np.array([float(k[4]) for k in btc_iv_klines], dtype=float)
        except Exception:
            pass

        btc_change_24h = _safe_float(regime.get("btc_change_24h"), 0.0)
        for t in tickers:
            if str(t.get("symbol", "")).upper() == "BTCUSDT":
                btc_change_24h = _safe_float(t.get("priceChangePercent"), btc_change_24h)
                break

        candidates = []
        tier_counts: Counter = Counter()
        allowed_symbols = set(trader.symbols)
        liquidity_cfg = trader._liquidity_cfg()

        for t in tickers:
            sym = str(t.get("symbol", "")).upper()
            if not sym.endswith("USDT"):
                continue
            if allowed_symbols and not market_selection.get("allow_all_symbols", False) and sym not in allowed_symbols:
                continue
            try:
                qv = float(t.get("quoteVolume", 0))
                price = float(t.get("lastPrice", 0))
                chg = float(t.get("priceChangePercent", 0))
                bid = float(t.get("bidPrice", 0) or 0)
                ask = float(t.get("askPrice", 0) or 0)
            except (ValueError, TypeError):
                continue
            if qv <= 0 or price <= 0:
                continue
            if market_selection.get("enabled", True) and price > float(market_selection.get("max_price", 250000.0)):
                continue
            if liquidity_cfg.get("enabled", True):
                min_volume = float(liquidity_cfg.get("min_quote_volume_24h", 3_000_000))
                if qv < min_volume:
                    continue
                if bid > 0 and ask >= bid:
                    spread_bps = (ask - bid) / ((ask + bid) / 2) * 10000
                    if spread_bps > float(liquidity_cfg.get("max_spread_bps", 8)):
                        continue

            tier = classify_symbol_tier(sym, qv)
            tier_counts[tier] += 1
            if tier_filter != "all" and tier != tier_filter:
                continue
            candidates.append((sym, qv, price, chg, tier, t))

        # 全市场 300+ 合约零额外权重异动初筛快照
        anomaly_scores = self._anomaly_tracker.record_and_score(
            tickers, btc_change_24h=btc_change_24h
        )

        # 主流币与刚启动/温和领涨标的均衡抽样（不再用 24h 暴涨末班车霸榜）
        tier_rank = {"TIER_1_CORE": 3, "TIER_2_LIQUID": 2, "TIER_3_ALT": 1}
        candidates.sort(
            key=lambda x: (
                tier_rank.get(x[4], 0) * 14.0
                + _safe_float((anomaly_scores.get(x[0]) or {}).get("pre_score"), 0.0)
            ),
            reverse=True,
        )
        raw_scan_limit = int(market_selection.get("candidate_scan_limit", 36))
        candidate_scan_limit = min(45, max(limit, raw_scan_limit))
        t1 = [c for c in candidates if c[4] == "TIER_1_CORE"][:15]
        t23 = [c for c in candidates if c[4] != "TIER_1_CORE"][:max(10, candidate_scan_limit - len(t1))]
        top = (t1 + t23)[:min(len(candidates), candidate_scan_limit)]
        scan_rejections: Counter = Counter()
        rate_limit_error: list[str] = []

        if getattr(trader.client, "is_rate_limited", None) and trader.client.is_rate_limited():
            rem = trader.client.rate_limit_remaining_sec()
            return {
                "error": f"币安行情 API 限流冷却中（预计约 {rem} 秒后自动恢复），请稍后再刷新扫描",
                "balance": round(balance, 2),
                "account_warning": account_warning,
                "market_regime": regime,
                "universe_mode": "ALL_MARKET" if market_selection.get("allow_all_symbols", False) or not allowed_symbols else "WHITELIST",
                "items": [],
                "summary": {
                    "scanned_count": len(top),
                    "matched_count": 0,
                    "ready_count": 0,
                    "watch_count": 0,
                    "tier_counts": dict(tier_counts),
                },
                "scanned_candidate_count": len(top),
                "rejected_execution_count": 0,
                "execution_rejections": [],
                "scan_rejections": {"rate_limited": len(top)},
                "ts": datetime.now().strftime("%H:%M:%S"),
            }

        bars_per_hour = trader._bars_per_hour()
        eval_sem = asyncio.Semaphore(4)

        async def eval_one(sym: str, price: float, chg: float, tier: str, ticker: dict[str, Any]):
            if rate_limit_error or (getattr(trader.client, "is_rate_limited", None) and trader.client.is_rate_limited()):
                scan_rejections["rate_limited"] += 1
                return None
            async with eval_sem:
                if rate_limit_error or (getattr(trader.client, "is_rate_limited", None) and trader.client.is_rate_limited()):
                    scan_rejections["rate_limited"] += 1
                    return None
                try:
                    max_allowed_price = float(market_selection.get("max_price", 250000.0))
                    if price > max_allowed_price:
                        scan_rejections["price_above_limit"] += 1
                        return None
                    klines = trader._closed_kline_rows(
                        await trader.client.get_klines(sym, trader.interval, 200)
                    )
                    if len(klines) < 60:
                        scan_rejections["insufficient_klines"] += 1
                        return None
                    closes = np.array([float(k[4]) for k in klines])
                    highs = np.array([float(k[2]) for k in klines])
                    lows = np.array([float(k[3]) for k in klines])
                    volumes = np.array([float(k[5]) for k in klines])
                    opens = np.array([float(k[1]) for k in klines])

                    htf_closes = None
                    try:
                        htf_klines = trader._closed_kline_rows(
                            await trader.client.get_klines(sym, trader.htf_interval, 100)
                        )
                        if len(htf_klines) >= 55:
                            htf_closes = np.array([float(k[4]) for k in htf_klines])
                    except Exception:
                        pass

                    result = trader.strategy.evaluate(closes, highs, lows, volumes, htf_closes=htf_closes)
                    technical_signal = trader._technical_recommendation_signal(result)
                    score = float(result["score"])
                    ind = result["indicators"]
                    atr = float(ind.get("atr") or 0)
                    if atr <= 0:
                        atr_arr = calc_atr(highs, lows, closes, 14)
                        atr = float(atr_arr[-1]) if len(atr_arr) and not np.isnan(atr_arr[-1]) else 0.0
                    atr_pct = atr / price * 100 if price else 0.0

                    # 动态分层 ATR 门槛（15m 下主流币 0.25% 即可参与，不再误杀 BTC/ETH/SOL）
                    vol_recent = float(np.mean(volumes[-3:]))
                    vol_base = float(np.mean(volumes[-50:])) if len(volumes) >= 50 else float(np.mean(volumes))
                    vol_surge = round(vol_recent / vol_base, 2) if vol_base > 0 else 1.0
                    if market_selection.get("enabled", True):
                        cfg_min_atr = float(market_selection.get("min_atr_pct", 0.45))
                        tier_min_atr = TIER_MIN_ATR_PCT.get(tier, 0.75)
                        effective_min_atr = min(cfg_min_atr, tier_min_atr)
                        max_atr_pct = float(market_selection.get("max_atr_pct", 0) or 0)
                        min_vol_surge = float(market_selection.get("min_vol_surge", 0.2))
                        if atr_pct < effective_min_atr:
                            scan_rejections["atr_below_minimum"] += 1
                            return None
                        if max_atr_pct > 0 and atr_pct > max_atr_pct:
                            scan_rejections["atr_above_maximum"] += 1
                            return None
                        if vol_surge < min_vol_surge:
                            scan_rejections["volume_surge_below_minimum"] += 1
                            return None

                    ema21_val = float(ind.get("ema21") or calc_ema(closes, 21)[-1])
                    sr_dict = {
                        "support": ind.get("sr_support"),
                        "resistance": ind.get("sr_resistance"),
                    }
                    rs_info = compute_relative_strength(
                        closes, btc_closes, change_24h=chg, btc_change_24h=btc_change_24h, bars_per_hour=bars_per_hour
                    )
                    best_setup, all_setups = detect_best_opportunity(
                        closes=closes,
                        highs=highs,
                        lows=lows,
                        volumes=volumes,
                        htf_closes=htf_closes,
                        atr=atr,
                        ema21=ema21_val,
                        sr=sr_dict,
                        rs_info=rs_info,
                        regime=regime,
                        opens=opens,
                        rsi_val=_safe_float(ind.get("rsi"), 50.0) if ind.get("rsi") is not None else None,
                        change_24h=chg,
                    )

                    # 解耦左右互搏：即使老策略因趋势/反转对冲返回 0，只要命中任一独立赛道即保留！
                    if technical_signal == 0 and best_setup is None:
                        scan_rejections["no_setup_matched"] += 1
                        return None

                    if best_setup is not None:
                        side_en = best_setup["side_en"]
                        setup_type = best_setup["setup_type"]
                        setup_label = best_setup["setup_label"]
                        setup_stage = best_setup["stage"]
                        trigger_price = best_setup["trigger_price"]
                        setup_reason = best_setup["reason"]
                        setup_entry_zone = best_setup["entry_zone"]
                        dir_sign = 1.0 if side_en == "LONG" else -1.0
                        # 使用赛道独立强度作为有效技术分，避开老策略内部打架
                        effective_score = max(
                            abs(score) if score * dir_sign > 0 else 0.0,
                            float(best_setup["strength"]) * (0.95 if setup_stage == "READY" else 0.80),
                        ) * dir_sign
                        if setup_type in ("TREND_PULLBACK", "OVEREXTENDED_SHORT"):
                            effective_score = max(-100.0, min(100.0, effective_score + 6.0 * dir_sign))
                        score = effective_score
                    else:
                        if score * technical_signal <= 0:
                            scan_rejections["technical_direction_conflict"] += 1
                            return None
                        side_en = "LONG" if technical_signal > 0 else "SHORT"
                        # 禁止老策略兜底分支在均线空头排列 + 高周期空头时逆势左侧抄底
                        if side_en == "LONG":
                            _e21 = float(calc_ema(closes, 21)[-1])
                            _e55 = float(calc_ema(closes, 55)[-1])
                            _htf_bear = (
                                htf_closes is not None
                                and len(htf_closes) >= 21
                                and float(htf_closes[-1]) < float(calc_ema(htf_closes, 21)[-1])
                            )
                            if _e21 < _e55 and _htf_bear:
                                scan_rejections["downtrend_knife_catch_blocked"] += 1
                                return None
                        setup_type = "MULTI_FACTOR"
                        setup_label = SETUP_TYPES["MULTI_FACTOR"]
                        setup_stage = "READY"
                        trigger_price = round(price, 8)
                        setup_reason = result["reason"]
                        setup_entry_zone = ""

                    intent_info = detect_main_force_intent(closes, highs, lows, volumes, opens, atr)
                    intent = intent_info["intent"]
                    intent_conf = intent_info["confidence"]
                    if intent == "出货":
                        if score > 0:
                            score -= 12
                            result["factors"].append(f"疑似主力出货({intent_conf}%),压制做多(-12)")
                        else:
                            score -= 10
                            result["factors"].append(f"主力出货迹象({intent_conf}%),顺势空加重(-10)")
                    elif intent in ("洗盘", "吸筹"):
                        if score > 0:
                            score += 10
                            result["factors"].append(f"主力{intent}蓄势({intent_conf}%),顺势多加重(+10)")
                        else:
                            score += 12
                            result["factors"].append(f"疑似主力{intent}({intent_conf}%),压制做空(+12)")

                    chase_info = evaluate_chase_risk(closes, ema21_val, atr, side_en)
                    if setup_entry_zone:
                        chase_info = dict(chase_info)
                        chase_info["entry_zone"] = setup_entry_zone
                    htf_aligned = bool(
                        htf_closes is not None
                        and (
                            (side_en == "LONG" and float(htf_closes[-1]) >= float(calc_ema(htf_closes, 21)[-1]))
                            or (side_en == "SHORT" and float(htf_closes[-1]) <= float(calc_ema(htf_closes, 21)[-1]))
                        )
                    )

                    prelim_grade = self.score_candidate(
                        direction=side_en,
                        tech_score=score,
                        htf_aligned=htf_aligned,
                        regime=regime,
                        rs_info=rs_info,
                        chase_info=chase_info,
                        smart_money=None,
                        intent_info=intent_info,
                        setup_type=setup_type,
                    )

                    price_change_1h = trader._series_change(closes, bars_per_hour)
                    sr_support = ind.get("sr_support")
                    sr_resistance = ind.get("sr_resistance")

                    lev, margin, qty, risk_u, risk_pct, sl, tp1, tp2, tp3 = trader._calc_recommendation(
                        balance, price, atr_pct, side_en
                    )
                    atr_price = price * atr_pct / 100 if price else 0
                    if side_en == "LONG":
                        if sr_support and 0 < price - sr_support <= atr_price * 1.6:
                            sl = round(sr_support * 0.997, 8)
                        if sr_resistance and sr_resistance - price >= atr_price * 0.8:
                            tp1 = round(sr_resistance * 0.999, 8)
                    else:
                        if sr_resistance and 0 < sr_resistance - price <= atr_price * 1.6:
                            sl = round(sr_resistance * 1.003, 8)
                        if sr_support and price - sr_support >= atr_price * 0.8:
                            tp1 = round(sr_support * 1.001, 8)

                    quote_volume = float(ticker.get("quoteVolume", 0) or 0)
                    bid = float(ticker.get("bidPrice", 0) or 0)
                    ask = float(ticker.get("askPrice", 0) or 0)
                    spread_bps = ((ask - bid) / ((ask + bid) / 2) * 10000) if bid > 0 and ask >= bid else None

                    try:
                        _st, _mq, _xq, _mn = await trader.client._quantity_rule(sym)
                        if _xq > 0 and _mn > 0 and float(_xq) * price < float(_mn):
                            scan_rejections["notional_above_max_qty"] += 1
                            return None
                        _risk_cfg = trader.cfg.get("risk", {})
                        _max_mult = float(_risk_cfg.get("max_position_notional_multiple", 6))
                        if float(_mn) > balance * _max_mult:
                            scan_rejections["min_notional_above_cap"] += 1
                            return None
                    except Exception:
                        pass

                    anom = anomaly_scores.get(sym) or {}
                    return {
                        "symbol": sym,
                        "tier": tier,
                        "tier_label": TIER_LABELS.get(tier, tier),
                        "setup_type": setup_type,
                        "setup_label": setup_label,
                        "setup_stage": setup_stage,
                        "trigger_price": trigger_price,
                        "setup_reason": setup_reason,
                        "matched_setups": [s["setup_label"] for s in all_setups] if all_setups else [setup_label],
                        "short_ret_pct": anom.get("short_ret_pct", 0.0),
                        "vol_accel": anom.get("vol_accel", 1.0),
                        "side": "做多" if side_en == "LONG" else "做空",
                        "side_en": side_en,
                        "score": round(score, 1),
                        "abs_score": abs(round(score, 1)),
                        "hot_score": prelim_grade["selection_score"],
                        "selection_score": prelim_grade["selection_score"],
                        "score_breakdown": prelim_grade["score_breakdown"],
                        "actionable": prelim_grade["actionable"],
                        "rs_vs_btc": rs_info["rs_vs_btc"],
                        "rs_score": rs_info["rs_score"],
                        "rs_label": rs_info["rs_label"],
                        "chase_risk": chase_info["chase_risk"],
                        "dist_ema21_atr": chase_info["dist_ema21_atr"],
                        "entry_zone": chase_info["entry_zone"],
                        "htf_aligned": htf_aligned,
                        "vol_surge": vol_surge,
                        "price_change_1h": round(price_change_1h, 2),
                        "price": price,
                        "rsi": ind.get("rsi"),
                        "atr_pct": round(atr_pct, 2),
                        "change_24h": round(chg, 2),
                        "support": sr_support,
                        "support_touches": ind.get("sr_support_touches", 0),
                        "resistance": sr_resistance,
                        "resistance_touches": ind.get("sr_resistance_touches", 0),
                        "intent": intent,
                        "intent_confidence": intent_conf,
                        "intent_reasons": intent_info["reasons"],
                        "_intent_info": intent_info,
                        "_chase_info": chase_info,
                        "_rs_info": rs_info,
                        "liquidity": {
                            "symbol": sym,
                            "allowed": True,
                            "quote_volume_24h": round(quote_volume, 2),
                            "spread_bps": round(spread_bps, 2) if spread_bps is not None else None,
                            "reason": "白名单及流动性通过",
                        },
                        "leverage": lev,
                        "margin": margin,
                        "qty": round(qty, 6),
                        "risk_u": risk_u,
                        "risk_pct": risk_pct,
                        "sl": sl,
                        "tp1": tp1,
                        "tp2": tp2,
                        "tp3": tp3,
                        "reason": setup_reason or result["reason"],
                        "factors": list(result["factors"]) + [f"赛道:{setup_label}({setup_stage})", f"大盘定调:{regime['label']}", f"相对BTC:{rs_info['rs_label']}({rs_info['rs_vs_btc']:+.2f}%)"],
                        "recent_closes": [round(float(v), 8) for v in closes[-30:]],
                    }
                except Exception as exc:
                    msg = str(exc)
                    if "418" in msg or "429" in msg or "RateLimited" in msg:
                        scan_rejections["rate_limited"] += 1
                        if not rate_limit_error:
                            rate_limit_error.append(msg[:180])
                    else:
                        scan_rejections["evaluation_error"] += 1
                    return None

        results = await asyncio.gather(*[eval_one(s, p, c, tier, t) for s, _, p, c, tier, t in top])
        eval_ok = [r for r in results if r]
        preliminary = [r for r in eval_ok if r["abs_score"] >= 12]
        scan_rejections["score_below_minimum"] += len(eval_ok) - len(preliminary)

        preliminary.sort(key=lambda x: x["selection_score"], reverse=True)
        smart_scan_limit = max(limit, int(trader._smart_money_cfg().get("scan_limit", 8)))
        preliminary = preliminary[:min(max(smart_scan_limit, 12), 16)]

        smart_semaphore = asyncio.Semaphore(4)

        async def enrich_smart(item: dict[str, Any]):
            async with smart_semaphore:
                fr = None
                try:
                    fr_data = await trader.client.get_funding_rate(item["symbol"])
                    if fr_data:
                        fr = float(fr_data[0]["fundingRate"])
                except Exception:
                    pass
                try:
                    derivatives = await trader.market_sentiment.get_derivatives(item["symbol"])
                    smart = trader.market_sentiment.score_smart_money(
                        derivatives,
                        price_change_1h=item.get("price_change_1h", 0),
                        price_change_24h=item.get("change_24h", 0),
                        volume_surge=item.get("vol_surge", 1),
                        funding_rate=fr,
                    )
                    smart.update({
                        "symbol": item["symbol"],
                        "long_short": derivatives.get("long_short", {}),
                        "top_trader_account": derivatives.get("top_trader_account", {}),
                        "top_trader": derivatives.get("top_trader", {}),
                        "open_interest": derivatives.get("open_interest", {}),
                        "funding_rate": fr,
                        "updated_at": datetime.now().strftime("%H:%M:%S"),
                    })
                    trader.latest_smart_money[item["symbol"]] = smart
                    trader._refine_intent_with_derivatives(item, smart)
                    direction = 1 if item["side_en"] == "LONG" else -1
                    decision = trader._smart_money_decision(direction, smart)
                    base_score = float(item["score"])
                    adjusted = round(max(-100.0, min(100.0, base_score + direction * float(decision.get("score_delta", 0)))), 1)
                    item["base_score"] = round(base_score, 1)
                    item["score"] = adjusted
                    item["abs_score"] = abs(adjusted)
                    item["smart_money"] = smart
                    item["smart_money_decision"] = decision
                    item["funding_rate"] = fr
                    item["factors"] = list(item.get("factors", [])) + [decision["reason"]]
                    if not decision.get("pass", True):
                        return None
                except Exception as e:
                    smart = {
                        "score": 0, "direction": "NEUTRAL", "label": "聪明钱数据暂缺",
                        "data_quality": 0, "components": [], "error": str(e),
                    }
                    item["smart_money"] = smart
                    item["smart_money_decision"] = {
                        "pass": True, "aligned": False, "score_delta": 0,
                        "reason": "聪明钱数据暂缺，沿用技术候选",
                    }
                    item["factors"] = list(item.get("factors", [])) + ["聪明钱数据暂缺，沿用技术候选"]

                final_grade = self.score_candidate(
                    direction=item["side_en"],
                    tech_score=item["score"],
                    htf_aligned=bool(item.get("htf_aligned")),
                    regime=regime,
                    rs_info=item.pop("_rs_info", {}),
                    chase_info=item.pop("_chase_info", {}),
                    smart_money=item.get("smart_money"),
                    intent_info=item.pop("_intent_info", {}),
                    setup_type=item.get("setup_type", ""),
                )
                item["selection_score"] = final_grade["selection_score"]
                item["score_breakdown"] = final_grade["score_breakdown"]
                item["actionable"] = final_grade["actionable"]
                item["hot_score"] = final_grade["selection_score"]
                return item

        enriched = await asyncio.gather(*[enrich_smart(item) for item in preliminary])
        items = [r for r in enriched if r and r["abs_score"] >= 15]
        if only_ready:
            items = [r for r in items if r.get("actionable") == "READY"]

        actionable_rank = {"READY": 3, "WATCH": 2, "AVOID": 1}
        setup_stage_rank = {"READY": 2, "SETUP": 1}
        items.sort(
            key=lambda x: (
                actionable_rank.get(x.get("actionable", "AVOID"), 0),
                1 if x.get("setup_type") in ("TREND_PULLBACK", "OVEREXTENDED_SHORT") else 0,
                setup_stage_rank.get(x.get("setup_stage", "SETUP"), 0),
                x["selection_score"],
            ),
            reverse=True,
        )
        items = items[:limit]

        leverage_semaphore = asyncio.Semaphore(3)
        regime_mult = _safe_float(regime.get("size_multiplier"), 1.0)

        async def make_executable(item: dict[str, Any]):
            async with leverage_semaphore:
                requested_leverage = int(item.get("leverage") or 5)
                try:
                    effective_leverage, max_leverage = await trader.client.clamp_leverage(
                        item["symbol"], requested_leverage
                    )
                    if hasattr(trader, "position_sizer") and trader.position_sizer is not None:
                        plan = trader.position_sizer.calculate_plan(
                            balance=balance,
                            entry_price=item["price"],
                            side=item["side_en"],
                            stop_price=item.get("sl"),
                            atr_pct=item.get("atr_pct"),
                            support=item.get("support"),
                            resistance=item.get("resistance"),
                            max_exchange_leverage=max_leverage,
                            regime_multiplier=regime_mult,
                            open_positions=open_positions,
                            tp_state=getattr(trader, "tp_state", {}),
                        )
                        lev = plan["leverage"]
                        desired_notional = max(5.0, plan["notional"])
                        qty = await trader.client.quantity_for_notional(item["symbol"], item["price"], desired_notional)
                        notional = qty * item["price"]
                        margin = notional / lev if lev else 0.0
                        sl = plan["sl"]
                        tp1 = plan["tp1"]
                        tp2 = plan["tp2"]
                        tp3 = plan["tp3"]
                        stop_dist_pct = abs(item["price"] - sl) / item["price"] * 100.0 if item["price"] > 0 else 1.0
                        risk_u = notional * stop_dist_pct / 100.0
                        plan_meta = {
                            "r_unit_u": round(risk_u, 2),
                            "breakeven_trigger": plan.get("breakeven_trigger"),
                            "liq_safety_ratio": plan.get("liq_safety_ratio"),
                            "est_liq_price": plan.get("est_liq_price"),
                            "preset": plan.get("preset"),
                        }
                    else:
                        lev, _, _, _, _, sl, tp1, tp2, tp3 = trader._calc_recommendation(
                            balance, item["price"], item["atr_pct"], item["side_en"],
                            max_leverage=effective_leverage,
                        )
                        desired_notional = max(5.0, balance * 0.1 * lev * regime_mult)
                        qty = await trader.client.quantity_for_notional(item["symbol"], item["price"], desired_notional)
                        notional = qty * item["price"]
                        margin = notional / lev if lev else 0.0
                        stop_pct = max(float(item["atr_pct"]), 0.4)
                        risk_u = notional * stop_pct / 100
                        plan_meta = {}

                    if margin > balance * 0.95:
                        return {
                            "_execution_rejected": True,
                            "symbol": item["symbol"],
                            "reason": (
                                f"minimum executable margin {margin:.2f}U exceeds "
                                f"the available balance {balance:.2f}U"
                            ),
                            "required_margin": round(margin, 4),
                            "available_balance": round(balance, 4),
                            "max_leverage": max_leverage,
                        }

                    item.update({
                        "requested_leverage": requested_leverage,
                        "max_leverage": max_leverage,
                        "leverage": lev,
                        "margin": round(margin, 2),
                        "qty": round(qty, 6),
                        "notional": round(notional, 4),
                        "risk_u": round(risk_u, 2),
                        "risk_pct": round(risk_u / balance * 100, 2) if balance else 0,
                        "sl": sl,
                        "tp1": tp1,
                        "tp2": tp2,
                        "tp3": tp3,
                        **plan_meta,
                    })
                    return item
                except Exception as exc:
                    return {
                        "_execution_rejected": True,
                        "symbol": item["symbol"],
                        "reason": str(exc)[:220],
                    }

        constrained = await asyncio.gather(*[make_executable(item) for item in items])
        execution_rejections = [item for item in constrained if item and item.get("_execution_rejected")]
        final_items = [item for item in constrained if item and not item.get("_execution_rejected")]

        ready_cnt = sum(1 for it in final_items if it.get("actionable") == "READY")
        watch_cnt = sum(1 for it in final_items if it.get("actionable") == "WATCH")
        setup_counts: Counter = Counter(it.get("setup_type", "MULTI_FACTOR") for it in final_items)

        universe_mode = "ALL_MARKET" if (market_selection.get("allow_all_symbols", False) or not allowed_symbols) else "WHITELIST"
        resp_payload = {
            "balance": round(balance, 2),
            "account_warning": account_warning,
            "market_regime": regime,
            "universe_mode": universe_mode,
            "items": final_items,
            "summary": {
                "scanned_count": len(top),
                "matched_count": len(final_items),
                "ready_count": ready_cnt,
                "watch_count": watch_cnt,
                "tier_counts": dict(tier_counts),
                "setup_counts": dict(setup_counts),
                "anomaly_tracked_count": len(anomaly_scores),
            },
            "scanned_candidate_count": len(top),
            "rejected_execution_count": len(execution_rejections),
            "execution_rejections": execution_rejections[:8],
            "scan_rejections": dict(scan_rejections),
            "ts": datetime.now().strftime("%H:%M:%S"),
            "note": (
                f"找机会引擎v4.0 · 大盘:{regime['label']}({regime['size_multiplier']}x) · "
                f"异动监控{len(anomaly_scores)}个合约 · 四赛道(趋势回踩/压缩突破/领涨龙头/结构反转)"
            ),
        }
        if not final_items and (rate_limit_error or scan_rejections.get("rate_limited", 0) > 0):
            rem = trader.client.rate_limit_remaining_sec() if hasattr(trader.client, "rate_limit_remaining_sec") else 60
            resp_payload["error"] = f"币安行情 API 限流冷却中（预计约 {rem} 秒后恢复），暂无法完成全市场扫描"
        elif not final_items and top and scan_rejections.get("evaluation_error", 0) >= len(top):
            resp_payload["error"] = f"全市场候选评估全部异常（evaluation_error={scan_rejections.get('evaluation_error', 0)}），请检查网络代理或行情接口状态"
        return resp_payload
