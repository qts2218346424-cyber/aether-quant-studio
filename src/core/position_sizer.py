"""统一以损定仓 (R-Multiple) 仓位管理与组合风险热力引擎 v3.0。"""

from __future__ import annotations

import copy
import math
from typing import Any

RISK_PRESETS: dict[str, dict[str, Any]] = {
    "conservative": {
        "name": "conservative",
        "label": "稳健防守",
        "description": "低回撤主流波段：单笔风险 0.75R，组合热力上限 2.5%，最高 3x 杠杆",
        "risk_per_trade_pct": 0.75,
        "max_portfolio_heat_pct": 2.5,
        "max_leverage": 3,
        "max_same_direction": 2,
        "max_positions": 3,
        "max_daily_loss_pct": 3.0,
        "max_entry_margin_pct": 20.0,
    },
    "balanced": {
        "name": "balanced",
        "label": "均衡波段",
        "description": "默认推荐配置：单笔风险 1.25R，组合热力上限 4.0%，最高 5x 杠杆",
        "risk_per_trade_pct": 1.25,
        "max_portfolio_heat_pct": 4.0,
        "max_leverage": 5,
        "max_same_direction": 2,
        "max_positions": 3,
        "max_daily_loss_pct": 5.0,
        "max_entry_margin_pct": 25.0,
    },
    "active": {
        "name": "active",
        "label": "进取波段",
        "description": "高弹性进阶配置：单笔风险 2.0R，组合热力上限 6.0%，最高 8x 杠杆",
        "risk_per_trade_pct": 2.0,
        "max_portfolio_heat_pct": 6.0,
        "max_leverage": 8,
        "max_same_direction": 3,
        "max_positions": 4,
        "max_daily_loss_pct": 7.5,
        "max_entry_margin_pct": 30.0,
    },
}


def get_risk_preset(preset_name: str | None) -> dict[str, Any]:
    key = str(preset_name or "balanced").strip().lower()
    if key not in RISK_PRESETS:
        key = "balanced"
    return copy.deepcopy(RISK_PRESETS[key])


def compute_portfolio_heat(
    balance: float,
    open_positions: list[dict[str, Any]] | None,
    tp_state: dict[str, dict[str, Any]] | None = None,
    default_stop_pct: float = 2.0,
) -> dict[str, Any]:
    """统计当前活跃持仓的总组合止损热力 (Portfolio Heat) 与多空净敞口。"""
    bal = max(0.0, float(balance or 0.0))
    tp_map = tp_state or {}
    long_count = 0
    short_count = 0
    long_notional = 0.0
    short_notional = 0.0
    total_heat_u = 0.0
    positions_risk: list[dict[str, Any]] = []

    for pos in open_positions or []:
        try:
            amt = float(pos.get("positionAmt", 0) or 0)
        except (TypeError, ValueError):
            continue
        if abs(amt) <= 1e-8:
            continue

        sym = str(pos.get("symbol") or "").upper()
        entry = float(pos.get("entryPrice") or pos.get("markPrice") or 0)
        mark = float(pos.get("markPrice") or entry or 0)
        notional = abs(amt) * (mark if mark > 0 else entry)
        side = "LONG" if amt > 0 else "SHORT"
        if side == "LONG":
            long_count += 1
            long_notional += notional
        else:
            short_count += 1
            short_notional += notional

        st = tp_map.get(sym, {}) if isinstance(tp_map, dict) else {}
        sl_price = st.get("stop_price") or st.get("sl") or pos.get("sl")
        has_stop = False
        risk_u = 0.0
        stop_dist_pct = default_stop_pct

        if sl_price and entry > 0:
            try:
                sl_f = float(sl_price)
                if sl_f > 0:
                    has_stop = True
                    # 若当前止损已锁在保本之上，剩余止损热力视为 0
                    if side == "LONG" and sl_f >= entry:
                        risk_u = 0.0
                        stop_dist_pct = 0.0
                    elif side == "SHORT" and sl_f <= entry:
                        risk_u = 0.0
                        stop_dist_pct = 0.0
                    else:
                        risk_u = abs(amt) * abs(entry - sl_f)
                        stop_dist_pct = abs(entry - sl_f) / entry * 100.0
            except (TypeError, ValueError):
                pass

        if not has_stop:
            risk_u = notional * (default_stop_pct / 100.0)

        total_heat_u += risk_u
        positions_risk.append({
            "symbol": sym,
            "side": side,
            "notional": round(notional, 2),
            "entry_price": entry,
            "stop_price": float(sl_price) if has_stop else None,
            "has_stop_protection": has_stop,
            "stop_dist_pct": round(stop_dist_pct, 2),
            "risk_u": round(risk_u, 2),
            "risk_pct": round(risk_u / bal * 100.0, 2) if bal > 0 else 0.0,
        })

    net_exposure = long_notional - short_notional
    total_heat_pct = (total_heat_u / bal * 100.0) if bal > 0 else 0.0

    return {
        "balance": round(bal, 2),
        "active_count": long_count + short_count,
        "long_count": long_count,
        "short_count": short_count,
        "long_notional": round(long_notional, 2),
        "short_notional": round(short_notional, 2),
        "net_exposure_notional": round(net_exposure, 2),
        "net_exposure_multiple": round(net_exposure / bal, 2) if bal > 0 else 0.0,
        "total_heat_u": round(total_heat_u, 2),
        "total_heat_pct": round(total_heat_pct, 2),
        "positions_risk": positions_risk,
    }


class PositionSizer:
    """统一以损定仓 (R-Multiple) 仓位规划器。"""

    def __init__(self, cfg: dict[str, Any] | None = None):
        self.cfg = cfg or {}

    def update_config(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg or {}

    def resolve_settings(self, preset_name: str | None = None) -> dict[str, Any]:
        selected = preset_name or self.cfg.get("risk_preset") or "balanced"
        preset = get_risk_preset(selected)
        ps_cfg = self.cfg.get("position_sizing") if isinstance(self.cfg.get("position_sizing"), dict) else {}
        if not preset_name:
            for key in (
                "risk_per_trade_pct",
                "max_portfolio_heat_pct",
                "max_leverage",
                "max_same_direction",
                "max_positions",
                "max_daily_loss_pct",
                "max_entry_margin_pct",
            ):
                if key in ps_cfg and ps_cfg[key] is not None:
                    preset[key] = float(ps_cfg[key]) if "pct" in key else int(ps_cfg[key])
        return preset

    def calculate_plan(
        self,
        *,
        balance: float,
        entry_price: float,
        side: str,
        stop_price: float | None = None,
        atr_pct: float | None = None,
        support: float | None = None,
        resistance: float | None = None,
        risk_pct: float | None = None,
        max_exchange_leverage: int | float = 20,
        regime_multiplier: float = 1.0,
        open_positions: list[dict[str, Any]] | None = None,
        tp_state: dict[str, dict[str, Any]] | None = None,
        preset_name: str | None = None,
        min_notional: float = 5.0,
    ) -> dict[str, Any]:
        """先定结构止损 -> 再按 R 风险预算倒推仓位 -> 强平安全缓冲限杠杆 -> 生成 1R/1.5R/2.5R/4R 目标。"""
        try:
            bal = float(balance or 0.0)
            entry = float(entry_price or 0.0)
        except (TypeError, ValueError, OverflowError):
            bal = entry = 0.0
        side_norm = "LONG" if str(side).upper() in ("LONG", "BUY", "做多") else "SHORT"
        settings = self.resolve_settings(preset_name)

        sizing_inputs = (stop_price, atr_pct, support, resistance, risk_pct,
                         max_exchange_leverage, regime_multiplier, min_notional)
        try:
            optional_valid = all(v is None or (not isinstance(v, bool) and math.isfinite(float(v))
                                               and float(v) >= 0) for v in sizing_inputs)
        except (TypeError, ValueError, OverflowError):
            optional_valid = False
        required_present = all(v is not None for v in (max_exchange_leverage, regime_multiplier, min_notional))
        if not (optional_valid and required_present and math.isfinite(bal) and bal > 0 and math.isfinite(entry) and entry > 0):
            return {
                "allowed": False,
                "reason": "账户余额或入场价格无效",
                "preset": settings["name"],
                "side": side_norm,
                "leverage": 1,
                "margin": 0.0,
                "qty": 0.0,
                "notional": 0.0,
                "risk_u": 0.0,
                "risk_pct": 0.0,
                "sl": 0.0,
                "tp1": 0.0,
                "tp2": 0.0,
                "tp3": 0.0,
            }

        # 1. 确定结构止损价格，并将止损距离收敛在 [0.8%, 4.5%]
        sl = None
        if stop_price is not None and float(stop_price) > 0:
            sp = float(stop_price)
            if (side_norm == "LONG" and sp < entry) or (side_norm == "SHORT" and sp > entry):
                sl = sp

        if sl is None:
            atr_p = float(atr_pct or 1.2)
            raw_dist_pct = max(0.8, min(4.5, atr_p * 1.5))
            if side_norm == "LONG":
                sl = entry * (1.0 - raw_dist_pct / 100.0)
                if support and 0 < entry - float(support) <= entry * 0.045:
                    cand_sl = float(support) * 0.997
                    if entry - cand_sl >= entry * 0.008:
                        sl = cand_sl
            else:
                sl = entry * (1.0 + raw_dist_pct / 100.0)
                if resistance and 0 < float(resistance) - entry <= entry * 0.045:
                    cand_sl = float(resistance) * 1.003
                    if cand_sl - entry >= entry * 0.008:
                        sl = cand_sl

        stop_dist = abs(entry - sl)
        stop_dist_pct = (stop_dist / entry) * 100.0
        # 若结构止损极窄或极宽，进行安全边界钳位（仅在未显式指定 stop_price 时调整）
        if stop_price is None:
            if stop_dist_pct < 0.8:
                stop_dist_pct = 0.8
                sl = entry * (1.0 - 0.008) if side_norm == "LONG" else entry * (1.0 + 0.008)
            elif stop_dist_pct > 4.5:
                stop_dist_pct = 4.5
                sl = entry * (1.0 - 0.045) if side_norm == "LONG" else entry * (1.0 + 0.045)
            stop_dist = abs(entry - sl)

        # 2. 计算现有组合热力与同方向持仓约束
        heat = compute_portfolio_heat(bal, open_positions, tp_state=tp_state)
        max_same_dir = int(settings["max_same_direction"])
        same_dir_count = heat["long_count"] if side_norm == "LONG" else heat["short_count"]
        max_heat_pct = float(settings["max_portfolio_heat_pct"])
        max_heat_u = bal * (max_heat_pct / 100.0)
        remaining_heat_u = max(0.0, max_heat_u - heat["total_heat_u"])

        target_risk_pct = float(risk_pct if risk_pct is not None and float(risk_pct) > 0 else settings["risk_per_trade_pct"])
        reg_mult = max(0.25, min(1.2, float(regime_multiplier or 1.0)))
        desired_risk_u = bal * (target_risk_pct / 100.0) * reg_mult

        allowed = True
        block_reason = ""
        if same_dir_count >= max_same_dir:
            allowed = False
            block_reason = f"{side_norm} 同向持仓已达上限 ({same_dir_count}/{max_same_dir})"
        elif remaining_heat_u <= 1e-6:
            allowed = False
            block_reason = f"组合总止损热力已用满 ({heat['total_heat_pct']:.2f}% / {max_heat_pct:.2f}%)"

        risk_budget_u = min(desired_risk_u, remaining_heat_u) if allowed else 0.0

        # 3. 以损定仓倒推数量与名义价值
        qty = (risk_budget_u / stop_dist) if (stop_dist > 0 and risk_budget_u > 0) else 0.0
        notional = qty * entry

        # 若名义价值低于交易所最小下单额，校验提升至 min_notional 后风险是否仍可控
        if allowed and notional < min_notional and entry > 0:
            min_qty = min_notional / entry
            min_risk_u = min_qty * stop_dist
            if min_risk_u <= max(desired_risk_u * 1.25, remaining_heat_u) and min_risk_u <= remaining_heat_u * 1.05:
                qty = min_qty
                notional = min_notional
                risk_budget_u = min_risk_u
            else:
                allowed = False
                block_reason = (
                    f"最小下单额 {min_notional}U 对应止损风险 {min_risk_u:.2f}U，"
                    f"超出单笔/剩余热力预算 {remaining_heat_u:.2f}U"
                )

        # 4. 杠杆钳位：强平距离至少为 2.5 倍止损距离 + 预设上限 + 交易所上限
        lev_liq_cap = max(1, int(math.floor(100.0 / max(stop_dist_pct * 2.5 + 0.5, 1.0))))
        preset_lev_cap = int(settings["max_leverage"])
        exch_lev_cap = max(1, int(max_exchange_leverage or 20))
        hard_lev_cap = max(1, min(preset_lev_cap, exch_lev_cap, lev_liq_cap))

        max_margin_pct = float(settings["max_entry_margin_pct"])
        max_margin_u = bal * (max_margin_pct / 100.0)
        if max_margin_u > 0 and notional > 0:
            min_needed_lev = int(math.ceil(notional / max_margin_u))
        else:
            min_needed_lev = 1

        if min_needed_lev > hard_lev_cap and allowed:
            # 将名义价值按最高合规杠杆允许的最大保证金钳位，避免强平缓冲被击穿
            notional = max_margin_u * hard_lev_cap
            qty = notional / entry if entry > 0 else 0.0
            risk_budget_u = qty * stop_dist
            effective_leverage = hard_lev_cap
        else:
            effective_leverage = max(1, min(hard_lev_cap, max(2, min_needed_lev)))

        margin = (notional / effective_leverage) if effective_leverage > 0 else notional

        # 估算强平价与强平安全倍数（按维持保证金约 0.5% 估算）
        liq_dist_pct = max(1.0, (100.0 / effective_leverage) - 0.5) if effective_leverage > 0 else 99.0
        if side_norm == "LONG":
            est_liq_price = max(0.0, entry * (1.0 - liq_dist_pct / 100.0))
        else:
            est_liq_price = entry * (1.0 + liq_dist_pct / 100.0)
        liq_safety_ratio = round(liq_dist_pct / stop_dist_pct, 2) if stop_dist_pct > 0 else 99.0

        # 5. 标准化 R 倍数分批止盈与 1R 保本位
        if side_norm == "LONG":
            breakeven_trigger = entry + stop_dist * 1.0
            breakeven_sl = entry * 1.0015
            tp1 = entry + stop_dist * 1.5
            tp2 = entry + stop_dist * 2.5
            tp3 = entry + stop_dist * 4.0
        else:
            breakeven_trigger = entry - stop_dist * 1.0
            breakeven_sl = entry * 0.9985
            tp1 = entry - stop_dist * 1.5
            tp2 = entry - stop_dist * 2.5
            tp3 = entry - stop_dist * 4.0

        actual_risk_pct = (risk_budget_u / bal * 100.0) if bal > 0 else 0.0

        return {
            "allowed": allowed,
            "reason": block_reason or "以损定仓风控校验通过",
            "preset": settings["name"],
            "preset_label": settings["label"],
            "side": side_norm,
            "entry_price": round(entry, 8),
            "sl": round(sl, 8),
            "stop_dist_pct": round(stop_dist_pct, 3),
            "breakeven_trigger": round(breakeven_trigger, 8),
            "breakeven_sl": round(breakeven_sl, 8),
            "tp1": round(tp1, 8),
            "tp2": round(tp2, 8),
            "tp3": round(tp3, 8),
            "r_multiples": {"tp1": 1.5, "tp2": 2.5, "tp3": 4.0},
            "qty": round(qty, 6),
            "notional": round(notional, 4),
            "leverage": effective_leverage,
            "lev_liq_cap": lev_liq_cap,
            "margin": round(margin, 2),
            "risk_u": round(risk_budget_u, 2),
            "risk_pct": round(actual_risk_pct, 2),
            "est_liq_price": round(est_liq_price, 8),
            "liq_safety_ratio": liq_safety_ratio,
            "portfolio_heat": heat,
            "remaining_heat_u": round(remaining_heat_u, 2),
            "max_portfolio_heat_pct": max_heat_pct,
        }
