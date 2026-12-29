"""找机会引擎 v4.0 — 全市场异动快照漏斗 + 4 条独立机会赛道检测器。

核心理念：
1. 彻底解耦顺势与反转，避免在同一个 score 里左右互搏互相抵消。
2. 零额外 API 权重：复用全市场 ticker/24hr 快照做内存滚动对比，提前捞出刚启动标的。
3. 四条独立赛道并行检测，主打用户最看重的「🎯 趋势回踩接力」。
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Any

import numpy as np

from strategy import (
    calc_bollinger,
    calc_ema,
    calc_rsi,
    detect_bb_rejection,
    detect_rsi_divergence,
    detect_second_swing_reversal,
)

SETUP_TYPES: dict[str, str] = {
    "TREND_PULLBACK": "🎯 趋势回踩",
    "OVEREXTENDED_SHORT": "🔻 高位滞涨空",
    "SQUEEZE_BREAKOUT": "🚀 压缩突破",
    "RS_LEADER": "⚡ 领涨龙头",
    "STRUCTURE_REVERSAL": "🔄 结构反转",
    "MULTI_FACTOR": "📊 多因子共振",
}

# 按流动性层级动态设定 2H 最小 ATR%，防止误杀 BTC/ETH/SOL 等主流币
TIER_MIN_ATR_PCT: dict[str, float] = {
    "TIER_1_CORE": 0.45,
    "TIER_2_LIQUID": 0.70,
    "TIER_3_ALT": 1.00,
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


class TickerAnomalyTracker:
    """全市场 300+ 合约零额外权重瞬时异动快照器。"""

    def __init__(self, max_frames: int = 20, max_age_sec: float = 900.0):
        self.max_frames = max(4, int(max_frames))
        self.max_age_sec = float(max_age_sec)
        self._frames: deque[tuple[float, dict[str, tuple[float, float, float]]]] = deque(
            maxlen=self.max_frames
        )

    def _pick_reference_frame(
        self, now: float, min_age_sec: float = 60.0
    ) -> tuple[float, dict[str, tuple[float, float, float]]] | None:
        """优先选取距今 3~15 分钟的历史帧作为异动对比基准；否则退回最早一帧。"""
        if not self._frames:
            return None
        preferred: tuple[float, dict[str, tuple[float, float, float]]] | None = None
        for ts, snap in reversed(self._frames):
            age = now - ts
            if age >= min_age_sec:
                preferred = (ts, snap)
                if age >= 180.0:
                    return preferred
        if preferred is not None:
            return preferred
        oldest_ts, oldest_snap = self._frames[0]
        return (oldest_ts, oldest_snap) if now - oldest_ts >= 5.0 else None

    def record_and_score(
        self,
        tickers: list[dict[str, Any]],
        btc_change_24h: float = 0.0,
        now_ts: float | None = None,
    ) -> dict[str, dict[str, Any]]:
        """记录本帧全市场快照并计算每个 USDT 合约的初筛异动得分。"""
        now = float(now_ts if now_ts is not None else time.time())
        while self._frames and now - self._frames[0][0] > self.max_age_sec:
            self._frames.popleft()

        cur_snap: dict[str, tuple[float, float, float]] = {}
        for t in tickers or []:
            sym = str(t.get("symbol", "")).upper().strip()
            if not sym.endswith("USDT"):
                continue
            price = _safe_float(t.get("lastPrice", 0.0))
            qv = _safe_float(t.get("quoteVolume", 0.0))
            chg = _safe_float(t.get("priceChangePercent", 0.0))
            if price > 0 and qv > 0:
                cur_snap[sym] = (price, qv, chg)

        ref = self._pick_reference_frame(now)
        dt_sec = max(1.0, now - ref[0]) if ref is not None else 0.0
        ref_snap = ref[1] if ref is not None else {}

        scores: dict[str, dict[str, Any]] = {}
        for sym, (price, qv, chg) in cur_snap.items():
            rs_24h = chg - _safe_float(btc_change_24h, 0.0)
            short_ret_pct = 0.0
            vol_accel = 1.0

            prev = ref_snap.get(sym)
            if prev is not None and prev[0] > 0 and dt_sec >= 5.0:
                prev_price, prev_qv, _ = prev
                short_ret_pct = (price - prev_price) / prev_price * 100.0
                # 用滚动成交额增量估算近期成交速度相对 24h 均速的倍率
                delta_qv = qv - prev_qv
                if delta_qv > 0 and qv > 0:
                    avg_rate = qv / 86400.0
                    cur_rate = delta_qv / dt_sec
                    if avg_rate > 0:
                        vol_accel = max(0.2, min(8.0, cur_rate / avg_rate))

            # 基础流动性分（log 缩放，防止小币靠极端波动霸榜）
            liq_score = max(0.0, min(28.0, (math.log10(max(qv, 1.0)) - 6.0) * 9.0))

            # 双向趋势/异动初筛：
            # - 温和趋势 (1%~12%) 与大涨标的 (+10%~+80%) 均纳入深扫，以便大涨时挖掘高位滞涨做空！
            # - 连续大跌 (<-15%) 降低初筛分，避免满屏都是接飞刀候选。
            abs_chg = abs(chg)
            if 1.0 <= abs_chg <= 12.0:
                trend_zone_score = 18.0
            elif chg > 12.0:
                trend_zone_score = 14.0 if chg <= 80.0 else 6.0
            elif chg < -15.0:
                trend_zone_score = -12.0
            elif chg < -12.0:
                trend_zone_score = -4.0
            else:
                trend_zone_score = 6.0

            # 短期启动动量分（温和启动 0.35%~3.5% 加分，剧烈暴拉扣分防追高）
            abs_short = abs(short_ret_pct)
            if 0.35 <= abs_short <= 3.5:
                short_mom_score = 16.0
            elif abs_short > 6.0:
                short_mom_score = -8.0
            elif abs_short > 3.5:
                short_mom_score = 6.0
            else:
                short_mom_score = 0.0

            # 相对 BTC 强弱分
            rs_bonus = min(14.0, abs(rs_24h) * 2.2)

            # 成交额加速分
            vol_bonus = min(16.0, max(0.0, (vol_accel - 1.0) * 8.0))

            pre_score = round(
                liq_score + trend_zone_score + short_mom_score + rs_bonus + vol_bonus, 2
            )
            scores[sym] = {
                "short_ret_pct": round(short_ret_pct, 2),
                "vol_accel": round(vol_accel, 2),
                "rs_24h": round(rs_24h, 2),
                "pre_score": pre_score,
            }

        self._frames.append((now, cur_snap))
        return scores


def detect_trend_pullback(
    closes: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    htf_closes: np.ndarray | None,
    atr: float,
    sr: dict[str, Any] | None = None,
    regime: dict[str, Any] | None = None,
    opens: np.ndarray | None = None,
    rsi_val: float | None = None,
) -> dict[str, Any] | None:
    """主打赛道 🎯 趋势回踩接力：顺大势 + 回踩 EMA21/关键位 + 缩量企稳。"""
    n = len(closes)
    if n < 60 or atr <= 0:
        return None

    price = float(closes[-1])
    if price <= 0:
        return None

    ema21 = calc_ema(closes, 21)
    ema55 = calc_ema(closes, 55)
    e21_now = float(ema21[-1])
    e55_now = float(ema55[-1])
    e21_prev = float(ema21[-5]) if n >= 6 else float(ema21[0])
    e21_slope = (e21_now - e21_prev) / e21_prev * 100.0 if e21_prev > 0 else 0.0

    # 高周期 1H 方向（若数据充足）
    htf_dir = 0
    if htf_closes is not None and len(htf_closes) >= 55:
        he21 = float(calc_ema(htf_closes, 21)[-1])
        he55 = float(calc_ema(htf_closes, 55)[-1])
        h_last = float(htf_closes[-1])
        if h_last >= he55 and he21 >= he55:
            htf_dir = 1
        elif h_last <= he55 and he21 <= he55:
            htf_dir = -1

    # 判定趋势方向（HTF 与本周期不冲突）
    side_en: str | None = None
    if e21_now > e55_now and e21_slope >= -0.05 and htf_dir >= 0:
        side_en = "LONG"
    elif e21_now < e55_now and e21_slope <= 0.05 and htf_dir <= 0:
        side_en = "SHORT"
    else:
        return None

    # 若大盘明确单边趋势，避免推荐逆大盘回踩
    r_name = (regime or {}).get("regime", "UNKNOWN")
    if r_name == "BULL_TREND" and side_en == "SHORT":
        return None
    if r_name == "BEAR_TREND" and side_en == "LONG":
        return None

    side_sign = 1.0 if side_en == "LONG" else -1.0
    dist_ema21_atr = ((price - e21_now) / atr) * side_sign

    # 必须位于健康回踩区间（-0.6 ~ +1.1 ATR）或紧贴支撑/压力位（<= 1.0 ATR）
    in_ema_zone = -0.6 <= dist_ema21_atr <= 1.15
    near_sr = False
    if sr:
        if side_en == "LONG" and sr.get("support"):
            sup = _safe_float(sr["support"])
            near_sr = sup > 0 and -0.4 * atr <= price - sup <= 1.0 * atr
        elif side_en == "SHORT" and sr.get("resistance"):
            res = _safe_float(sr["resistance"])
            near_sr = res > 0 and -0.4 * atr <= res - price <= 1.0 * atr

    if not in_ema_zone and not near_sr:
        return None

    # 缩量回踩评估
    vol_recent = float(np.mean(volumes[-3:]))
    vol_base = float(np.mean(volumes[-23:-3])) if n >= 24 else float(np.mean(volumes))
    vol_ratio = vol_recent / vol_base if vol_base > 0 else 1.0
    shrink_pullback = vol_ratio <= 1.05

    # 企稳确认（K 线收阳/收阴或长下/上影线拒跌/拒涨）
    bar_o = float(opens[-1]) if opens is not None and len(opens) == n else float(closes[-2])
    bar_h = float(highs[-1])
    bar_l = float(lows[-1])
    bar_range = max(bar_h - bar_l, 1e-12)
    if side_en == "LONG":
        body_ok = price >= bar_o
        wick_ok = (min(price, bar_o) - bar_l) / bar_range >= 0.35
        rsi_ok = rsi_val is None or 36.0 <= rsi_val <= 60.0
        trigger_price = round(max(e21_now, float(highs[-2])) if not (body_ok or wick_ok) else price, 8)
    else:
        body_ok = price <= bar_o
        wick_ok = (bar_h - max(price, bar_o)) / bar_range >= 0.35
        rsi_ok = rsi_val is None or 40.0 <= rsi_val <= 64.0
        trigger_price = round(min(e21_now, float(lows[-2])) if not (body_ok or wick_ok) else price, 8)

    stabilized = bool(body_ok or wick_ok)

    # 评分计算（主打高胜率稳健区间）
    strength = 56.0
    if htf_dir == (1 if side_en == "LONG" else -1):
        strength += 10.0
    if -0.25 <= dist_ema21_atr <= 0.75:
        strength += 10.0
    elif in_ema_zone:
        strength += 5.0
    if near_sr:
        strength += 6.0
    if shrink_pullback:
        strength += 6.0
    if stabilized:
        strength += 8.0
    if rsi_ok:
        strength += 4.0
    strength = round(max(45.0, min(95.0, strength)), 1)

    stage = "READY" if (stabilized and (shrink_pullback or near_sr) and strength >= 68.0) else "SETUP"

    dir_cn = "多头" if side_en == "LONG" else "空头"
    htf_tag = "1H共振" if htf_dir != 0 else "本周期"
    vol_tag = "缩量洗盘" if shrink_pullback else "量能平稳"
    stab_tag = "已收企稳K线" if stabilized else "等待企稳确认"
    sr_tag = "贴近关键位" if near_sr else "贴近EMA21"
    entry_zone = (
        f"建议在 EMA21 ({e21_now:.6g}) 附近分批挂单接力，突破确认价 {trigger_price:.6g}"
        if stage == "SETUP"
        else f"已进入{dir_cn}理想回踩区 ({e21_now:.6g} 附近)，盈亏比友好"
    )
    reason = f"{htf_tag}{dir_cn}趋势，{vol_tag}+{sr_tag}({dist_ema21_atr:+.2f}ATR)，{stab_tag}"

    return {
        "setup_type": "TREND_PULLBACK",
        "setup_label": SETUP_TYPES["TREND_PULLBACK"],
        "side_en": side_en,
        "strength": strength,
        "stage": stage,
        "trigger_price": trigger_price,
        "entry_zone": entry_zone,
        "reason": reason,
        "priority_bonus": 10.0,
    }


def detect_squeeze_breakout(
    closes: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    atr: float,
) -> dict[str, Any] | None:
    """赛道 🚀 蓄势压缩突破：布林带低位收口后放量突破，或极度压缩待变盘。"""
    n = len(closes)
    if n < 50 or atr <= 0:
        return None

    bb_up, bb_mid, bb_low = calc_bollinger(closes, 20, 2)
    widths = np.divide(bb_up - bb_low, bb_mid, out=np.zeros_like(bb_mid), where=bb_mid != 0) * 100.0
    valid_w = widths[np.isfinite(widths) & (widths > 0)]
    if len(valid_w) < 30:
        return None

    recent_w = valid_w[-30:]
    cur_w = float(recent_w[-1])
    # 使用前一根或近3根最小宽度判定是否刚脱离低波动压缩期
    min_recent_w = float(np.min(recent_w[-4:]))
    pct_rank = float(np.sum(recent_w <= min_recent_w)) / len(recent_w)
    is_squeezed = pct_rank <= 0.35
    if not is_squeezed:
        return None

    price = float(closes[-1])
    prior_high = float(np.max(highs[-16:-1]))
    prior_low = float(np.min(lows[-16:-1]))
    vol_base = float(np.mean(volumes[-21:-1])) if n >= 22 else float(np.mean(volumes))
    vol_recent = float(np.mean(volumes[-2:]))
    vol_surge = vol_recent / vol_base if vol_base > 0 else 1.0

    # 已放量突破
    if price > prior_high + 0.08 * atr and vol_surge >= 1.35:
        strength = round(min(92.0, 68.0 + min(14.0, (vol_surge - 1.0) * 12.0) + (0.35 - pct_rank) * 20.0), 1)
        return {
            "setup_type": "SQUEEZE_BREAKOUT",
            "setup_label": SETUP_TYPES["SQUEEZE_BREAKOUT"],
            "side_en": "LONG",
            "strength": strength,
            "stage": "READY",
            "trigger_price": round(prior_high, 8),
            "entry_zone": f"已放量突破压缩箱体上沿 {prior_high:.6g}（放量 {vol_surge:.2f}x）",
            "reason": f"布林带收口({cur_w:.2f}%，低位分位{int(pct_rank*100)}%)后放量{vol_surge:.2f}x向上突破",
            "priority_bonus": 5.0,
        }
    if price < prior_low - 0.08 * atr and vol_surge >= 1.35:
        strength = round(min(92.0, 68.0 + min(14.0, (vol_surge - 1.0) * 12.0) + (0.35 - pct_rank) * 20.0), 1)
        return {
            "setup_type": "SQUEEZE_BREAKOUT",
            "setup_label": SETUP_TYPES["SQUEEZE_BREAKOUT"],
            "side_en": "SHORT",
            "strength": strength,
            "stage": "READY",
            "trigger_price": round(prior_low, 8),
            "entry_zone": f"已放量跌破压缩箱体下沿 {prior_low:.6g}（放量 {vol_surge:.2f}x）",
            "reason": f"布林带收口({cur_w:.2f}%，低位分位{int(pct_rank*100)}%)后放量{vol_surge:.2f}x向下破位",
            "priority_bonus": 5.0,
        }

    # 极度收口蓄势中（尚未突破）
    if pct_rank <= 0.22:
        mid = float(bb_mid[-1])
        side_en = "LONG" if price >= mid else "SHORT"
        trig = prior_high if side_en == "LONG" else prior_low
        return {
            "setup_type": "SQUEEZE_BREAKOUT",
            "setup_label": SETUP_TYPES["SQUEEZE_BREAKOUT"],
            "side_en": side_en,
            "strength": 58.0,
            "stage": "SETUP",
            "trigger_price": round(trig, 8),
            "entry_zone": f"变盘前夕，关注放量突破 {prior_high:.6g} / 跌破 {prior_low:.6g}",
            "reason": f"布林带极度压缩({cur_w:.2f}%)蓄势待变盘，等待方向突破",
            "priority_bonus": 5.0,
        }
    return None


def detect_rs_leader(
    closes: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    rs_info: dict[str, Any] | None,
    ema21: float,
    atr: float,
    regime: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """赛道 ⚡ 强势领涨/领跌龙头：相对 BTC 显著强弱且未过度追高。"""
    if not rs_info or len(closes) < 20 or atr <= 0 or ema21 <= 0:
        return None
    rs_val = _safe_float(rs_info.get("rs_vs_btc"), 0.0)
    if abs(rs_val) < 2.0:
        return None

    side_en = "LONG" if rs_val > 0 else "SHORT"
    r_name = (regime or {}).get("regime", "UNKNOWN")
    if r_name == "BULL_TREND" and side_en == "SHORT":
        return None
    if r_name == "BEAR_TREND" and side_en == "LONG":
        return None

    price = float(closes[-1])
    side_sign = 1.0 if side_en == "LONG" else -1.0
    dist_ema21_atr = ((price - ema21) / atr) * side_sign
    if dist_ema21_atr > 1.65 or dist_ema21_atr < -0.6:
        return None

    strength = round(min(88.0, 56.0 + min(22.0, abs(rs_val) * 3.5) + (8.0 if dist_ema21_atr <= 0.9 else 2.0)), 1)
    stage = "READY" if dist_ema21_atr <= 1.1 and strength >= 66.0 else "SETUP"
    label_dir = "领涨" if side_en == "LONG" else "领跌"
    return {
        "setup_type": "RS_LEADER",
        "setup_label": SETUP_TYPES["RS_LEADER"],
        "side_en": side_en,
        "strength": strength,
        "stage": stage,
        "trigger_price": round(price if stage == "READY" else ema21, 8),
        "entry_zone": f"相对BTC{label_dir}({rs_val:+.2f}%)，距EMA21 {dist_ema21_atr:+.2f}ATR 未追高",
        "reason": f"资金强于大盘({rs_val:+.2f}%)且乖离健康，适合顺势轮动",
        "priority_bonus": 4.0,
    }


def detect_overextended_short(
    closes: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    atr: float,
    ema21: float | None = None,
    opens: np.ndarray | None = None,
    rsi_arr: np.ndarray | None = None,
    rsi_val: float | None = None,
    change_24h: float = 0.0,
) -> dict[str, Any] | None:
    """赛道 🔻 高位滞涨空：专门在大涨后识别 2H/4H 过热与滞涨见顶做空机会。"""
    n = len(closes)
    if n < 30 or atr <= 0:
        return None
    price = float(closes[-1])
    if price <= 0:
        return None

    e21 = float(ema21) if ema21 and ema21 > 0 else float(calc_ema(closes, 21)[-1])
    atr_pct = atr / price * 100.0
    dist_ema21_atr = (price - e21) / atr if e21 > 0 else 0.0
    base6 = float(closes[-7]) if n >= 7 and closes[-7] > 0 else float(closes[0])
    recent_6_ret = (price - base6) / base6 * 100.0 if base6 > 0 else 0.0

    overextended = (
        dist_ema21_atr >= 1.4
        or recent_6_ret >= max(5.5, 2.4 * atr_pct)
        or _safe_float(change_24h, 0.0) >= 12.0
    )
    if not overextended:
        return None

    rsi = rsi_arr if rsi_arr is not None and len(rsi_arr) == n else calc_rsi(closes, 14)
    rsi_now = float(rsi_val) if rsi_val is not None else (float(rsi[-1]) if np.isfinite(rsi[-1]) else 50.0)
    bb_up, _, bb_low = calc_bollinger(closes, 20, 2)
    div = detect_rsi_divergence(closes, rsi)
    bb_rej = detect_bb_rejection(closes, highs, lows, bb_up, bb_low)

    bar_o = float(opens[-1]) if opens is not None and len(opens) == n else float(closes[-2])
    bar_h = float(highs[-1])
    bar_l = float(lows[-1])
    bar_range = max(bar_h - bar_l, 1e-12)
    upper_wick_ratio = (bar_h - max(price, bar_o)) / bar_range
    prev_mid = (float(opens[-2]) + float(closes[-2])) / 2.0 if opens is not None and len(opens) == n else float(closes[-2])

    vol_recent = float(np.mean(volumes[-2:]))
    vol_base = float(np.mean(volumes[-22:-2])) if n >= 24 else float(np.mean(volumes))
    vol_surge = vol_recent / vol_base if vol_base > 0 else 1.0
    body_ratio = abs(price - bar_o) / bar_range

    evidence: list[str] = []
    strong_hits = 0
    if rsi_now >= 66.0:
        evidence.append(f"RSI超买({rsi_now:.0f})")
        if rsi_now >= 72.0:
            strong_hits += 1
    if div < 0:
        evidence.append("RSI顶背离")
        strong_hits += 1
    if bb_rej < 0 or upper_wick_ratio >= 0.35:
        evidence.append("长上影/上轨拒涨" if upper_wick_ratio >= 0.35 else "布林上轨拒绝")
        strong_hits += 1
    if price < bar_o and price <= prev_mid:
        evidence.append("阴线回落吞没")
        strong_hits += 1
    if vol_surge >= 1.35 and (price <= bar_o or body_ratio <= 0.45):
        evidence.append(f"放量滞涨({vol_surge:.1f}x)")
        strong_hits += 1

    if len(evidence) < 2 and not (strong_hits >= 1 and rsi_now >= 68.0):
        return None

    # 推荐反抽压力位挂空（严格 >= 当前价），盈亏比优于市价盲空
    swing_high = float(np.max(highs[-5:]))
    target_limit = max(price, min(swing_high, price + 0.35 * atr))
    trigger_price = round(target_limit, 8)
    strength = round(min(94.0, 62.0 + len(evidence) * 7.5 + max(0.0, min(8.0, dist_ema21_atr * 2.5))), 1)
    has_reversal_bar = (price < bar_o) or (upper_wick_ratio >= 0.35) or (bb_rej < 0)
    stage = "READY" if (len(evidence) >= 2 and has_reversal_bar) else "SETUP"

    return {
        "setup_type": "OVEREXTENDED_SHORT",
        "setup_label": SETUP_TYPES["OVEREXTENDED_SHORT"],
        "side_en": "SHORT",
        "strength": strength,
        "stage": stage,
        "trigger_price": trigger_price,
        "entry_zone": (
            f"大涨后偏离EMA21(+{dist_ema21_atr:.1f}ATR)，建议在 {trigger_price:.6g} 附近挂限价空单"
            if stage == "SETUP"
            else f"高位滞涨确认，可在 {trigger_price:.6g} 附近分批挂空，止损前高上方"
        ),
        "reason": f"大涨偏离(+{dist_ema21_atr:.1f}ATR / 6K {recent_6_ret:+.1f}%) + {'、'.join(evidence)}",
        "priority_bonus": 9.0,
    }


def detect_structure_reversal(
    closes: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    rsi_arr: np.ndarray | None,
    atr: float,
    regime: dict[str, Any] | None = None,
    opens: np.ndarray | None = None,
) -> dict[str, Any] | None:
    """赛道 🔄 极端结构反转：
    - 做多严禁连续大跌左侧接飞刀（空头排列下必须满足 ≥2 项信号 + 右侧企稳阳线/长下影）。
    - 大涨超买见顶（RSI>=66 + 顶背离/上轨拒绝/双顶）允许逆多头大盘捕捉做空。
    """
    n = len(closes)
    if n < 60 or atr <= 0:
        return None

    rsi = rsi_arr if rsi_arr is not None and len(rsi_arr) == n else calc_rsi(closes, 14)
    rsi_now = float(rsi[-1]) if np.isfinite(rsi[-1]) else 50.0
    r_name = (regime or {}).get("regime", "UNKNOWN")

    extreme_rsi = rsi_now <= 32.0 or rsi_now >= 66.0
    if r_name not in ("RANGE_CHOP", "UNKNOWN", "HIGH_VOL_SHOCK") and not extreme_rsi:
        return None

    bb_up, _, bb_low = calc_bollinger(closes, 20, 2)
    div = detect_rsi_divergence(closes, rsi)
    bb_rej = detect_bb_rejection(closes, highs, lows, bb_up, bb_low)
    sw_pts, sw_info = detect_second_swing_reversal(closes, highs, lows, rsi, atr)

    long_hits: list[str] = []
    short_hits: list[str] = []
    if div > 0:
        long_hits.append("RSI看涨背离")
    elif div < 0:
        short_hits.append("RSI看跌背离")
    if bb_rej > 0:
        long_hits.append("布林下轨拒绝")
    elif bb_rej < 0:
        short_hits.append("布林上轨拒绝")
    if sw_pts > 0:
        long_hits.append(sw_info.get("pattern", "双底反转"))
    elif sw_pts < 0:
        short_hits.append(sw_info.get("pattern", "双顶反转"))

    # 右侧防接飞刀校验
    ema21 = calc_ema(closes, 21)
    ema55 = calc_ema(closes, 55)
    e21_now, e55_now = float(ema21[-1]), float(ema55[-1])
    e21_prev = float(ema21[-5]) if n >= 6 else float(ema21[0])
    e21_slope_pct = (e21_now - e21_prev) / e21_prev * 100.0 if e21_prev > 0 else 0.0
    in_steep_downtrend = e21_now < e55_now and e21_slope_pct < -0.15

    bar_o = float(opens[-1]) if opens is not None and len(opens) == n else float(closes[-2])
    bar_c = float(closes[-1])
    bar_h = float(highs[-1])
    bar_l = float(lows[-1])
    bar_range = max(bar_h - bar_l, 1e-12)
    lower_wick = (min(bar_c, bar_o) - bar_l) / bar_range
    right_side_stabilized = (
        (bar_c > bar_o and bar_l >= float(lows[-2]) * 0.998)
        or (lower_wick >= 0.40 and bar_c >= float(closes[-2]))
    )

    if len(long_hits) >= 1 and len(long_hits) > len(short_hits):
        if in_steep_downtrend and not right_side_stabilized:
            return None
        strength = round(min(86.0, 56.0 + len(long_hits) * 12.0 + (6.0 if rsi_now <= 34 else 0.0)), 1)
        return {
            "setup_type": "STRUCTURE_REVERSAL",
            "setup_label": SETUP_TYPES["STRUCTURE_REVERSAL"],
            "side_en": "LONG",
            "strength": strength,
            "stage": "READY" if (len(long_hits) >= 2 and right_side_stabilized) else "SETUP",
            "trigger_price": round(bar_c, 8),
            "entry_zone": f"右侧企稳共振：{' + '.join(long_hits)}",
            "reason": f"震荡/超卖企稳(RSI={rsi_now:.0f})触发 {' + '.join(long_hits)}",
            "priority_bonus": 0.0,
        }
    if len(short_hits) >= 1 and len(short_hits) > len(long_hits):
        strength = round(min(88.0, 58.0 + len(short_hits) * 12.0 + (8.0 if rsi_now >= 66 else 0.0)), 1)
        return {
            "setup_type": "STRUCTURE_REVERSAL",
            "setup_label": SETUP_TYPES["STRUCTURE_REVERSAL"],
            "side_en": "SHORT",
            "strength": strength,
            "stage": "READY" if len(short_hits) >= 2 or rsi_now >= 70.0 else "SETUP",
            "trigger_price": round(max(bar_c, min(bar_h, bar_c + 0.25 * atr)), 8),
            "entry_zone": f"顶部承压共振：{' + '.join(short_hits)}",
            "reason": f"超买/顶部承压(RSI={rsi_now:.0f})触发 {' + '.join(short_hits)}",
            "priority_bonus": 2.0 if rsi_now >= 66.0 else 0.0,
        }
    return None


def detect_best_opportunity(
    *,
    closes: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    htf_closes: np.ndarray | None,
    atr: float,
    ema21: float,
    sr: dict[str, Any] | None = None,
    rs_info: dict[str, Any] | None = None,
    regime: dict[str, Any] | None = None,
    opens: np.ndarray | None = None,
    rsi_val: float | None = None,
    rsi_arr: np.ndarray | None = None,
    change_24h: float = 0.0,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """并行运行 5 条独立机会赛道，返回 (best_setup, all_setups)。"""
    setups: list[dict[str, Any]] = []

    pb = detect_trend_pullback(
        closes, highs, lows, volumes, htf_closes, atr,
        sr=sr, regime=regime, opens=opens, rsi_val=rsi_val,
    )
    if pb:
        setups.append(pb)

    os_short = detect_overextended_short(
        closes, highs, lows, volumes, atr,
        ema21=ema21, opens=opens, rsi_arr=rsi_arr, rsi_val=rsi_val,
        change_24h=change_24h,
    )
    if os_short:
        setups.append(os_short)

    sq = detect_squeeze_breakout(closes, highs, lows, volumes, atr)
    if sq:
        setups.append(sq)

    rs_ld = detect_rs_leader(closes, highs, lows, volumes, rs_info, ema21, atr, regime=regime)
    if rs_ld:
        setups.append(rs_ld)

    rev = detect_structure_reversal(closes, highs, lows, volumes, rsi_arr, atr, regime=regime, opens=opens)
    if rev:
        setups.append(rev)

    if not setups:
        return None, []

    # 趋势回踩 (+10) 与高位滞涨空 (+9) 优先排名，兼顾顺势接力与大涨做空
    setups.sort(
        key=lambda s: (
            1 if s["stage"] == "READY" else 0,
            float(s["strength"]) + float(s.get("priority_bonus", 0.0)),
        ),
        reverse=True,
    )
    return setups[0], setups
