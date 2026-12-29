"""主力出货与链上异动雷达 (Distribution & On-Chain Radar)。

将晦涩的合约微观数据（大户/散户多空比、OI 持仓量、主动买卖比、资金费率）
与链上大额转入告警转化为 0~100 出货风险分与通俗中文研判。
"""

from __future__ import annotations

from typing import Any


_ALERT_SEVERITY_POINTS: dict[str, int] = {
    "low": 15,
    "medium": 25,
    "high": 35,
    "critical": 35,
}

_DISTRIBUTION_ALERT_TYPES = {
    "exchange_inflow",
    "token_unlock",
    "mm_deposit",
    "whale_deposit",
}


def evaluate_distribution_risk(
    *,
    sentiment: dict[str, Any] | None = None,
    price_change_1h: float = 0.0,
    volume_surge: float = 1.0,
    upper_wick_ratio: float = 0.0,
    funding_rate: float | None = None,
    onchain_alerts: list[dict[str, Any]] | None = None,
    side: str = "LONG",
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """评估庄家派发/出货风险并返回红绿灯分级及中文诊断摘要。"""
    radar_cfg = (cfg or {}).get("distribution_radar") if isinstance((cfg or {}).get("distribution_radar"), dict) else (cfg or {})
    if radar_cfg.get("enabled") is False:
        return {
            "enabled": False,
            "score": 0,
            "level": "healthy",
            "traffic_light": "green",
            "label": "雷达已关闭",
            "signals": [],
            "human_summary": "主力出货雷达已关闭，按默认规则执行。",
            "recommended_action": "allow",
            "side": str(side or "LONG").upper(),
        }

    warning_score = int(radar_cfg.get("warning_score", 40))
    danger_score = int(radar_cfg.get("danger_score", 70))

    sent = sentiment if isinstance(sentiment, dict) else {}
    ls = sent.get("long_short") if isinstance(sent.get("long_short"), dict) else {}
    top = sent.get("top_trader") if isinstance(sent.get("top_trader"), dict) else {}
    oi = sent.get("open_interest") if isinstance(sent.get("open_interest"), dict) else {}
    taker = sent.get("taker_ratio") if isinstance(sent.get("taker_ratio"), dict) else {}

    score = 0
    signals: list[dict[str, Any]] = []

    # 1. 放量滞涨 / 长上影派发（最高 +25）
    vol_surge = float(volume_surge or 1.0)
    chg_1h = float(price_change_1h or 0.0)
    wick = float(upper_wick_ratio or 0.0)
    dim1_pts = 0
    if vol_surge >= 2.0 and -1.0 <= chg_1h < 1.0:
        dim1_pts += 15
        signals.append({
            "dimension": "volume_stall",
            "points": 15,
            "text": f"成交量放大至 {vol_surge:.1f}x 但 1h 涨幅仅 {chg_1h:+.2f}%（放量滞涨）",
        })
    if wick >= 0.45:
        wick_pts = 10
        dim1_pts += wick_pts
        signals.append({
            "dimension": "upper_wick",
            "points": wick_pts,
            "text": f"K 线出现长上影线（占比 {wick * 100:.0f}%），上方抛压密集",
        })
    score += min(25, dim1_pts)

    # 2. 价量与持仓量 OI 背离（最高 +20）
    if oi.get("available"):
        oi_1h = float(oi.get("change_1h_pct", 0.0) or 0.0)
        if chg_1h > 1.5 and oi_1h < -2.0:
            score += 20
            signals.append({
                "dimension": "oi_divergence",
                "points": 20,
                "text": f"价格上涨 {chg_1h:+.2f}% 但持仓量骤降 {oi_1h:+.2f}%（多头主力边拉边撤）",
            })
        elif abs(chg_1h) < 1.0 and oi_1h > 5.0:
            score += 18
            signals.append({
                "dimension": "oi_buildup_stall",
                "points": 18,
                "text": f"价格滞涨但持仓量激增 {oi_1h:+.2f}%（疑似高位合约开空对冲现货派发）",
            })

    # 3. 散户追多 vs 大户减多/翻空劈叉（最高 +25）
    if ls.get("available") and top.get("available"):
        ls_ratio = float(ls.get("ratio", 1.0) or 1.0)
        top_ratio = float(top.get("ratio", 1.0) or 1.0)
        top_chg = float(top.get("change_24h_pct", 0.0) or 0.0)
        if ls_ratio >= 1.5 and (top_ratio <= 0.95 or top_chg <= -5.0):
            score += 25
            signals.append({
                "dimension": "smart_retail_divergence",
                "points": 25,
                "text": (
                    f"散户多空比飙升至 {ls_ratio:.2f}，但大户持仓比回落至 {top_ratio:.2f}"
                    f"（24h 变化 {top_chg:+.1f}%），疑似散户接盘"
                ),
            })
        elif ls_ratio >= 1.8 and top_ratio < 1.1:
            score += 12
            signals.append({
                "dimension": "retail_crowding",
                "points": 12,
                "text": f"散户多头偏拥挤（{ls_ratio:.2f}），大户未同步加多",
            })

    # 4. 资金费率过热 + 主动卖盘压制（最高 +15）
    dim4_pts = 0
    if funding_rate is not None and float(funding_rate) >= 0.0005:
        dim4_pts += 8
        signals.append({
            "dimension": "funding_overheat",
            "points": 8,
            "text": f"资金费率发烫（{float(funding_rate) * 100:.4f}%），多头拥挤易遭收割",
        })
    if taker.get("available"):
        bs_ratio = float(taker.get("buy_sell_ratio", 1.0) or 1.0)
        if bs_ratio <= 0.85:
            dim4_pts += 7
            signals.append({
                "dimension": "taker_sell_pressure",
                "points": 7,
                "text": f"15m 主动买卖比降至 {bs_ratio:.2f}，主动抛盘占优",
            })
    score += min(15, dim4_pts)

    # 5. 链上大额转入交易所 / 解锁做市商异动（最高 +35）
    chain_pts = 0
    for alert in onchain_alerts or []:
        if not isinstance(alert, dict):
            continue
        alert_type = str(alert.get("type") or "").strip().lower()
        if alert_type not in _DISTRIBUTION_ALERT_TYPES:
            continue
        severity = str(alert.get("severity") or "medium").strip().lower()
        pts = int(alert.get("points") or _ALERT_SEVERITY_POINTS.get(severity, 25))
        chain_pts = min(35, chain_pts + max(5, pts))
        desc = str(alert.get("summary") or alert.get("detail") or f"链上异动 ({alert_type})")
        signals.append({
            "dimension": "onchain_inflow",
            "points": pts,
            "text": desc,
        })
    score += chain_pts

    score = max(0, min(100, int(score)))
    side_norm = str(side or "LONG").upper()

    if score >= danger_score:
        level = "danger"
        traffic_light = "red"
        label = "高危出货"
        recommended_action = "block_open_and_reduce" if side_norm == "LONG" else "caution_volatility"
    elif score >= warning_score:
        level = "warning"
        traffic_light = "yellow"
        label = "派发预警"
        recommended_action = "block_add_and_warn" if side_norm == "LONG" else "allow"
    else:
        level = "healthy"
        traffic_light = "green"
        label = "筹码健康"
        recommended_action = "allow"

    if not signals:
        human_summary = "筹码与盘口结构健康，暂未检测到明显庄家派发或链上抛压异动。"
    else:
        prioritized = sorted(signals, key=lambda s: int(s.get("points", 0)), reverse=True)
        top_reasons = "；".join(s["text"] for s in prioritized[:3])
        if level == "danger":
            human_summary = f"🔴 高危出货预警（{score}分）：{top_reasons}。建议禁止开多/加多，已有仓位优先减仓落袋。"
        elif level == "warning":
            human_summary = f"🟡 派发预警（{score}分）：{top_reasons}。建议暂停自动加仓，转由人工审慎拍板。"
        else:
            human_summary = f"🟢 筹码整体健康（{score}分），轻度提示：{top_reasons}。"

    return {
        "enabled": True,
        "score": score,
        "level": level,
        "traffic_light": traffic_light,
        "label": label,
        "signals": signals,
        "human_summary": human_summary,
        "recommended_action": recommended_action,
        "side": side_norm,
    }


class DistributionRadar:
    """主力出货与链上异动雷达包装器。"""

    def __init__(self, cfg: dict[str, Any] | None = None):
        self.cfg = cfg or {}

    def update_config(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg or {}

    def evaluate(
        self,
        *,
        sentiment: dict[str, Any] | None = None,
        price_change_1h: float = 0.0,
        volume_surge: float = 1.0,
        upper_wick_ratio: float = 0.0,
        funding_rate: float | None = None,
        onchain_alerts: list[dict[str, Any]] | None = None,
        side: str = "LONG",
    ) -> dict[str, Any]:
        return evaluate_distribution_risk(
            sentiment=sentiment,
            price_change_1h=price_change_1h,
            volume_surge=volume_surge,
            upper_wick_ratio=upper_wick_ratio,
            funding_rate=funding_rate,
            onchain_alerts=onchain_alerts,
            side=side,
            cfg=self.cfg,
        )
