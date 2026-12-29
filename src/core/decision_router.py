"""AI + 规则 + 人工三模式按场景分级路由矩阵 (DecisionRouter)。"""

from __future__ import annotations

from typing import Any


ACTION_OPEN = "open"
ACTION_SCALE_IN = "scale_in"
ACTION_SCALE_OUT = "scale_out"
ACTION_RISK_GUARD = "risk_guard"

MODE_RULE_AUTO = "rule_auto"
MODE_AI_GATE = "ai_gate"
MODE_HUMAN_CONFIRM = "human_confirm"

_VALID_MODES = {MODE_RULE_AUTO, MODE_AI_GATE, MODE_HUMAN_CONFIRM}

_DEFAULT_ACTION_MODES: dict[str, str] = {
    ACTION_OPEN: MODE_AI_GATE,
    ACTION_SCALE_IN: MODE_HUMAN_CONFIRM,
    ACTION_SCALE_OUT: MODE_RULE_AUTO,
    ACTION_RISK_GUARD: MODE_RULE_AUTO,
}


def _extract_hybrid_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(cfg, dict):
        return {}
    if isinstance(cfg.get("hybrid_control"), dict):
        return cfg["hybrid_control"]
    return cfg


class DecisionRouter:
    """按交易动作场景、波动率档位与主力出货雷达路由决策轨道。"""

    def __init__(self, cfg: dict[str, Any] | None = None):
        self.cfg = cfg or {}

    def update_config(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg or {}

    def get_action_mode(self, action: str) -> str:
        act = str(action or ACTION_OPEN).strip().lower()
        if act == ACTION_RISK_GUARD:
            return MODE_RULE_AUTO
        h_cfg = _extract_hybrid_cfg(self.cfg)
        modes = h_cfg.get("action_modes") if isinstance(h_cfg.get("action_modes"), dict) else {}
        configured = str(modes.get(act) or _DEFAULT_ACTION_MODES.get(act, MODE_RULE_AUTO)).strip().lower()
        return configured if configured in _VALID_MODES else _DEFAULT_ACTION_MODES.get(act, MODE_RULE_AUTO)

    def route(
        self,
        *,
        action: str,
        side: str = "LONG",
        volatility_tier: dict[str, Any] | str | None = None,
        distribution_report: dict[str, Any] | None = None,
        ai_review: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """计算动作最终归属轨道：直接执行 / 转人工确认 / 拦截。"""
        act = str(action or ACTION_OPEN).strip().lower()
        side_norm = "LONG" if str(side).upper() in ("LONG", "BUY", "做多") else "SHORT"
        h_cfg = _extract_hybrid_cfg(self.cfg)
        radar_cfg = h_cfg.get("distribution_radar") if isinstance(h_cfg.get("distribution_radar"), dict) else {}

        # 0. 硬风控与保本止损：物理锁定为规则底座毫秒级执行
        if act == ACTION_RISK_GUARD:
            return {
                "action": act,
                "side": side_norm,
                "configured_mode": MODE_RULE_AUTO,
                "effective_mode": MODE_RULE_AUTO,
                "execute_now": True,
                "requires_approval": False,
                "blocked": False,
                "escalated": False,
                "ai_size_multiplier": 1.0,
                "reason": "硬风控/保本止损由规则底座强制立即执行",
            }

        configured_mode = self.get_action_mode(act)
        effective_mode = configured_mode
        escalated = False
        escalation_reasons: list[str] = []

        # 1. 主力出货雷达拦截与加速
        dist = distribution_report if isinstance(distribution_report, dict) else {}
        dist_level = str(dist.get("level") or "healthy").lower()
        block_long_danger = bool(radar_cfg.get("block_long_on_danger", True))
        escalate_add_warn = bool(radar_cfg.get("escalate_add_on_warning", True))

        if dist_level == "danger" and side_norm == "LONG":
            if act in (ACTION_OPEN, ACTION_SCALE_IN) and block_long_danger:
                return {
                    "action": act,
                    "side": side_norm,
                    "configured_mode": configured_mode,
                    "effective_mode": configured_mode,
                    "execute_now": False,
                    "requires_approval": False,
                    "blocked": True,
                    "escalated": False,
                    "ai_size_multiplier": 1.0,
                    "reason": f"主力雷达高危出货（{dist.get('score', 0)}分），禁止做多开仓/加仓",
                }
            if act == ACTION_SCALE_OUT:
                return {
                    "action": act,
                    "side": side_norm,
                    "configured_mode": configured_mode,
                    "effective_mode": MODE_RULE_AUTO,
                    "execute_now": True,
                    "requires_approval": False,
                    "blocked": False,
                    "escalated": False,
                    "ai_size_multiplier": 1.0,
                    "reason": f"主力雷达高危出货（{dist.get('score', 0)}分），加速由规则立即减仓",
                }

        if dist_level == "warning" and side_norm == "LONG" and act == ACTION_SCALE_IN and escalate_add_warn:
            if effective_mode != MODE_HUMAN_CONFIRM:
                effective_mode = MODE_HUMAN_CONFIRM
                escalated = True
                escalation_reasons.append(f"主力雷达派发预警（{dist.get('score', 0)}分）")

        # 2. 极端波动率升级人工
        if isinstance(volatility_tier, dict):
            tier_name = str(volatility_tier.get("tier") or "normal").lower()
            tier_escalate = bool(volatility_tier.get("escalate_to_human", tier_name == "extreme"))
        else:
            tier_name = str(volatility_tier or "normal").lower()
            tier_escalate = tier_name == "extreme"

        if tier_escalate and act in (ACTION_OPEN, ACTION_SCALE_IN):
            if effective_mode != MODE_HUMAN_CONFIRM:
                effective_mode = MODE_HUMAN_CONFIRM
                escalated = True
                escalation_reasons.append("极端妖币波动档自动升级人工确认")

        # 3. 根据配置模式与 AI 审核结论分流
        ai_mult = 1.0
        if configured_mode == MODE_AI_GATE:
            if not isinstance(ai_review, dict):
                return {
                    "action": act,
                    "side": side_norm,
                    "configured_mode": configured_mode,
                    "effective_mode": MODE_HUMAN_CONFIRM,
                    "execute_now": False,
                    "requires_approval": True,
                    "blocked": False,
                    "escalated": True,
                    "ai_size_multiplier": 1.0,
                    "reason": "AI 审核结果缺失或超时，降级转人工确认",
                }
            raw_mult = ai_review.get("size_multiplier", 1.0)
            try:
                ai_mult = max(0.5, min(1.2, float(raw_mult or 1.0)))
            except (TypeError, ValueError):
                ai_mult = 1.0

            if not ai_review.get("approved", False):
                if ai_review.get("needs_human_review", False):
                    return {
                        "action": act,
                        "side": side_norm,
                        "configured_mode": configured_mode,
                        "effective_mode": MODE_HUMAN_CONFIRM,
                        "execute_now": False,
                        "requires_approval": True,
                        "blocked": False,
                        "escalated": True,
                        "ai_size_multiplier": round(ai_mult, 3),
                        "reason": str(ai_review.get("reason") or "AI 判定边界形态，转人工复核"),
                    }
                return {
                    "action": act,
                    "side": side_norm,
                    "configured_mode": configured_mode,
                    "effective_mode": configured_mode,
                    "execute_now": False,
                    "requires_approval": False,
                    "blocked": True,
                    "escalated": False,
                    "ai_size_multiplier": round(ai_mult, 3),
                    "reason": str(ai_review.get("reason") or "AI 审核拦截该笔动作"),
                }

        if effective_mode == MODE_HUMAN_CONFIRM:
            reason = "；".join(escalation_reasons) if escalation_reasons else "当前场景配置为人工确认"
            return {
                "action": act,
                "side": side_norm,
                "configured_mode": configured_mode,
                "effective_mode": MODE_HUMAN_CONFIRM,
                "execute_now": False,
                "requires_approval": True,
                "blocked": False,
                "escalated": escalated,
                "ai_size_multiplier": round(ai_mult, 3),
                "reason": reason,
            }

        # rule_auto 或 ai_gate 审核通过
        reason = (
            str(ai_review.get("reason") or "AI 审核通过，允许执行")
            if configured_mode == MODE_AI_GATE and isinstance(ai_review, dict)
            else "规则直连模式，立即执行"
        )
        return {
            "action": act,
            "side": side_norm,
            "configured_mode": configured_mode,
            "effective_mode": configured_mode,
            "execute_now": True,
            "requires_approval": False,
            "blocked": False,
            "escalated": False,
            "ai_size_multiplier": round(ai_mult, 3),
            "reason": reason,
        }
