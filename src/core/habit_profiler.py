"""个人交易习惯画像引擎 (TradingHabitProfiler)。

从本地/线上真实成交账单 (trades_*.json) 与当前活跃实盘持仓中，自动提炼用户的
多空倾向、常用杠杆、单笔仓位规模、真实波段止盈分布与宽幅回撤容忍度，用于动态
校准 AI 分析的止盈/止损参考位与持仓建议。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from src.paths import DATA_DIR


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    idx = min(n - 1, max(0, int(round((n - 1) * q))))
    return float(sorted_vals[idx])


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def default_habit_profile() -> dict[str, Any]:
    """大波段小仓全仓默认画像（在历史账本较少时作为稳健基准）。"""
    return {
        "style": "大波段埋伏 · 小仓全仓",
        "sample_trades": 0,
        "active_positions": 0,
        "short_bias_pct": 60.0,
        "long_bias_pct": 40.0,
        "typical_leverage_median": 8.0,
        "typical_leverage_range": [5, 20],
        "typical_notional_u": 20.0,
        "tp1_pct": 6.5,
        "tp2_pct": 14.5,
        "tp3_pct": 26.0,
        "stop_tolerance_pct": 7.5,
        "trailing_giveback_ratio": 0.32,
        "insights": [
            "按大波段目标校准：TP1 约 6.5% 锁利、TP2 约 14.5% 主波段、TP3 约 26% 趋势延伸",
            "小仓全仓风格：采用宽幅结构防守（约 7.5%），避免小周期毛刺扫损",
        ],
        "updated_at": time.time(),
    }


def _extract_move_pct(row: dict[str, Any]) -> float | None:
    pnl = float(row.get("pnl") or 0)
    ep = float(row.get("entry_price") or 0)
    xp = float(row.get("exit_price") or row.get("price") or 0)
    qty = float(row.get("qty") or 0)
    side = str(row.get("side") or "").upper()
    if ep > 0 and xp > 0:
        if side in ("LONG", "BUY", "多"):
            return (xp - ep) / ep * 100.0
        if side in ("SHORT", "SELL", "空"):
            return (ep - xp) / ep * 100.0
    if qty > 0 and xp > 0 and pnl != 0:
        return pnl / (qty * xp) * 100.0
    return None


class TradingHabitProfiler:
    """读取用户真实手动实盘成交与当前持仓，产出自适应止盈止损参数画像。"""

    def __init__(self, data_dir: Path | str | None = None, ttl_seconds: float = 60.0):
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self.ttl_seconds = float(ttl_seconds)
        self._cached_profile: dict[str, Any] | None = None
        self._cached_ts: float = 0.0

    def analyze(
        self,
        open_positions: list[dict[str, Any]] | None = None,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        now = time.time()
        if (
            not force
            and self._cached_profile is not None
            and (now - self._cached_ts) < self.ttl_seconds
            and open_positions is None
        ):
            return dict(self._cached_profile)

        manual_rows: list[dict[str, Any]] = []
        files = sorted(self.data_dir.glob("trades_*.json"))
        # 重点读取最近 20 个交易日文件，近期记录权重更高
        recent_files = files[-20:]
        for idx, path in enumerate(recent_files):
            try:
                rows = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(rows, list):
                continue
            recency_weight = 2 if idx >= max(0, len(recent_files) - 6) else 1
            for r in rows:
                if not isinstance(r, dict):
                    continue
                src = str(r.get("source") or "").lower()
                # 优先采用真实手动实盘成交记录，过滤纯模拟/纯自动脚本干扰
                if src == "binance" or src == "":
                    item = dict(r)
                    item["_weight"] = recency_weight
                    manual_rows.append(item)

        win_moves: list[float] = []
        loss_moves: list[float] = []
        leverages: list[float] = []
        notionals: list[float] = []
        long_cnt = 0
        short_cnt = 0

        for r in manual_rows:
            w = int(r.get("_weight") or 1)
            side = str(r.get("side") or "").upper()
            if side in ("LONG", "BUY", "多"):
                long_cnt += w
            elif side in ("SHORT", "SELL", "空"):
                short_cnt += w
            lev = float(r.get("leverage") or 0)
            if lev > 0:
                leverages.extend([lev] * w)
            qty = float(r.get("qty") or 0)
            px = float(r.get("price") or r.get("exit_price") or r.get("entry_price") or 0)
            if qty > 0 and px > 0:
                notionals.extend([qty * px] * w)

            if r.get("type") in ("close", "partial_close") or r.get("pnl") is not None:
                pnl = float(r.get("pnl") or 0)
                move = _extract_move_pct(r)
                if move is not None:
                    if pnl > 0 and 0.2 < move < 200:
                        win_moves.extend([move] * w)
                    elif pnl < 0 and -200 < move < -0.2:
                        loss_moves.extend([abs(move)] * w)

        # 融合当前实盘持仓（最直接反映用户当下的真实杠杆、多空偏好与拿单格局）
        pos_win_moves: list[float] = []
        pos_loss_moves: list[float] = []
        pos_list = list(open_positions or [])
        for p in pos_list:
            try:
                side = str(p.get("side") or "").upper()
                amt = float(p.get("qty") or p.get("positionAmt") or 0)
                if not side and amt != 0:
                    side = "LONG" if amt > 0 else "SHORT"
                ep = float(p.get("entry_price") or p.get("entryPrice") or 0)
                mp = float(p.get("mark_price") or p.get("markPrice") or 0)
                lev = float(p.get("leverage") or 0)
                notional = abs(amt) * (mp or ep)
                if side == "LONG":
                    long_cnt += 3
                elif side == "SHORT":
                    short_cnt += 3
                if lev > 0:
                    leverages.extend([lev] * 3)
                if notional > 0:
                    notionals.extend([notional] * 3)
                if ep > 0 and mp > 0:
                    mv = ((mp - ep) / ep * 100.0) if side == "LONG" else ((ep - mp) / ep * 100.0)
                    if mv >= 2.0:
                        pos_win_moves.append(mv)
                        win_moves.extend([mv] * 4)  # 当前拿在手里的浮盈格局权重最高
                    elif mv <= -2.0:
                        pos_loss_moves.append(abs(mv))
                        loss_moves.extend([abs(mv)] * 3)
            except (TypeError, ValueError):
                continue

        base = default_habit_profile()
        total_dir = long_cnt + short_cnt
        short_bias = round(short_cnt / total_dir * 100.0, 1) if total_dir > 0 else base["short_bias_pct"]
        long_bias = round(100.0 - short_bias, 1)

        lev_sorted = sorted(leverages)
        lev_med = round(_quantile(lev_sorted, 0.5), 1) if lev_sorted else base["typical_leverage_median"]
        lev_range = (
            [max(1, int(round(_quantile(lev_sorted, 0.15)))), min(125, int(round(_quantile(lev_sorted, 0.9))))]
            if len(lev_sorted) >= 2
            else base["typical_leverage_range"]
        )
        notional_sorted = sorted(notionals)
        notional_med = round(_quantile(notional_sorted, 0.5), 2) if notional_sorted else base["typical_notional_u"]

        # 校准三档波段止盈目标（避免被早期 1% 蚂蚁短线拉低，同时尊重近期和当前持仓大波段格局）
        win_sorted = sorted(win_moves)
        pos_win_sorted = sorted(pos_win_moves)
        if pos_win_sorted:
            # 当前有明显波段浮盈持仓时，以当前拿单格局与历史高分位联合锚定
            p50_cur = _quantile(pos_win_sorted, 0.5)
            p75_cur = _quantile(pos_win_sorted, 0.75)
            p90_all = _quantile(win_sorted, 0.90) if win_sorted else p75_cur
            tp1_pct = _clamp(max(5.0, p50_cur * 0.55), 5.0, 10.0)
            tp2_pct = _clamp(max(tp1_pct + 5.0, p50_cur * 1.15, p90_all * 1.1), 12.0, 22.0)
            tp3_pct = _clamp(max(tp2_pct + 8.0, p75_cur * 1.35), 22.0, 40.0)
        elif len(win_sorted) >= 5:
            p50 = _quantile(win_sorted, 0.5)
            p75 = _quantile(win_sorted, 0.75)
            p90 = _quantile(win_sorted, 0.90)
            tp1_pct = _clamp(max(4.5, p75 * 0.85, p50 * 1.5), 4.5, 9.5)
            tp2_pct = _clamp(max(tp1_pct + 5.0, p90 * 1.35), 11.0, 20.0)
            tp3_pct = _clamp(max(tp2_pct + 8.0, p90 * 2.2), 20.0, 36.0)
        else:
            tp1_pct, tp2_pct, tp3_pct = base["tp1_pct"], base["tp2_pct"], base["tp3_pct"]

        loss_sorted = sorted(loss_moves)
        if loss_sorted:
            stop_tol = _clamp(max(5.0, _quantile(loss_sorted, 0.70) * 0.65), 5.0, 12.0)
        else:
            stop_tol = base["stop_tolerance_pct"]

        # 识别风格标签
        if tp2_pct >= 12.0 and notional_med <= 80.0:
            style = "大波段埋伏 · 小仓多标的"
        elif tp2_pct >= 10.0:
            style = "中大波段趋势"
        else:
            style = "灵活波段交易"

        insights = [
            f"当前交易模式：{style}（常用杠杆 {lev_range[0]}×~{lev_range[1]}×，中位 {lev_med:g}×，单笔名义约 {notional_med:.1f} U）",
            f"多空偏好：做空占比 {short_bias:.0f}% / 做多占比 {long_bias:.0f}%",
            f"校准波段止盈阶梯：TP1 {tp1_pct:.1f}%（锁利）→ TP2 {tp2_pct:.1f}%（主波段）→ TP3 {tp3_pct:.1f}%（趋势延伸）",
            f"抗波动防守容忍度：约 {stop_tol:.1f}%（避开小周期毛刺扫损，浮盈超 5% 自动切换移动保盈）",
        ]

        profile = {
            "style": style,
            "sample_trades": len(manual_rows),
            "active_positions": len(pos_list),
            "short_bias_pct": short_bias,
            "long_bias_pct": long_bias,
            "typical_leverage_median": lev_med,
            "typical_leverage_range": lev_range,
            "typical_notional_u": notional_med,
            "tp1_pct": round(tp1_pct, 1),
            "tp2_pct": round(tp2_pct, 1),
            "tp3_pct": round(tp3_pct, 1),
            "stop_tolerance_pct": round(stop_tol, 1),
            "trailing_giveback_ratio": 0.32,
            "insights": insights,
            "updated_at": now,
        }
        self._cached_profile = dict(profile)
        self._cached_ts = now
        return profile
