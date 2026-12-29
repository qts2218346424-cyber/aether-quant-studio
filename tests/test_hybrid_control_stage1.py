"""第一阶段单元测试：高波动分层仓位、主力出货雷达、三模式路由与人工审批队列。"""

from __future__ import annotations

import time

from src.core import config as cfg_mod
from src.core.approval_queue import ApprovalQueue
from src.core.decision_router import (
    ACTION_OPEN,
    ACTION_RISK_GUARD,
    ACTION_SCALE_IN,
    ACTION_SCALE_OUT,
    MODE_AI_GATE,
    MODE_HUMAN_CONFIRM,
    MODE_RULE_AUTO,
    DecisionRouter,
)
from src.core.position_sizer import PositionSizer, classify_volatility_tier
from src.strategies.distribution_radar import DistributionRadar, evaluate_distribution_risk


def test_normalized_config_includes_hybrid_control():
    normalized = cfg_mod.load_normalized_config()
    hc = normalized.get("hybrid_control")
    assert isinstance(hc, dict)
    assert hc["action_modes"]["open"] == "ai_gate"
    assert hc["action_modes"]["scale_in"] == "human_confirm"
    assert hc["action_modes"]["scale_out"] == "rule_auto"
    assert hc["volatility_tiers"]["tiers"]["extreme"]["escalate_to_human"] is False


def test_volatility_tiers_scale_down_initial_size_and_leverage():
    normal = classify_volatility_tier(2.2)
    high = classify_volatility_tier(6.5)
    extreme = classify_volatility_tier(12.0)

    assert normal["tier"] == "normal" and normal["max_leverage"] == 10 and normal["escalate_to_human"] is False
    assert high["tier"] == "high" and high["max_leverage"] == 6 and high["initial_pct"] < normal["initial_pct"]
    assert extreme["tier"] == "extreme" and extreme["max_leverage"] == 4 and extreme["escalate_to_human"] is False

    sizer = PositionSizer({"risk_preset": "balanced"})
    plan_normal = sizer.plan_staged_entry(balance=10000, entry_price=100.0, side="LONG", atr_pct=2.2)
    plan_extreme = sizer.plan_staged_entry(balance=10000, entry_price=100.0, side="LONG", atr_pct=12.0)

    assert plan_normal["allowed"] is True
    assert plan_extreme["allowed"] is True
    assert plan_extreme["leverage"] <= 4
    assert plan_extreme["risk_u"] < plan_normal["risk_u"]
    assert plan_extreme["escalate_to_human"] is False


def test_staged_entry_guards_against_averaging_down_and_unsecured_adds():
    sizer = PositionSizer({"risk_preset": "balanced"})

    # 1. 浮亏严禁加仓
    loss_add = sizer.plan_staged_entry(
        balance=10000,
        entry_price=100.0,
        side="LONG",
        atr_pct=3.0,
        step_index=1,
        existing_budget_used_pct=0.30,
        is_breakeven_locked=True,
        current_upnl=-15.0,
    )
    assert loss_add["allowed"] is False
    assert "浮亏" in loss_add["reason"]

    # 2. 首仓未锁保本禁加仓
    unsecured_add = sizer.plan_staged_entry(
        balance=10000,
        entry_price=100.0,
        side="LONG",
        atr_pct=3.0,
        step_index=1,
        existing_budget_used_pct=0.30,
        is_breakeven_locked=False,
        current_upnl=30.0,
    )
    assert unsecured_add["allowed"] is False
    assert "保本" in unsecured_add["reason"]

    # 3. 满足条件时允许顺势加仓，且受 AI 系数和剩余预算约束
    valid_add = sizer.plan_staged_entry(
        balance=10000,
        entry_price=100.0,
        side="LONG",
        atr_pct=3.0,
        step_index=1,
        existing_budget_used_pct=0.30,
        is_breakeven_locked=True,
        current_upnl=80.0,
        ai_size_multiplier=0.8,
        open_positions=[
            {"symbol": "ETHUSDT", "positionAmt": 1.0, "entryPrice": 2000.0, "markPrice": 2050.0},
            {"symbol": "SOLUSDT", "positionAmt": 10.0, "entryPrice": 150.0, "markPrice": 155.0},
        ],
    )
    assert valid_add["allowed"] is True
    assert valid_add["step_budget_pct"] == 0.28  # 0.35 * 0.8
    assert valid_add["budget_used_after_pct"] == 0.58

    # 4. 超出加仓次数上限拒绝
    over_add = sizer.plan_staged_entry(
        balance=10000,
        entry_price=100.0,
        side="LONG",
        atr_pct=3.0,
        step_index=3,
        existing_budget_used_pct=0.80,
        is_breakeven_locked=True,
        current_upnl=120.0,
    )
    assert over_add["allowed"] is False
    assert "上限" in over_add["reason"]


def test_distribution_radar_healthy_warning_and_danger():
    radar = DistributionRadar()

    healthy = radar.evaluate(
        sentiment={
            "long_short": {"available": True, "ratio": 1.1},
            "top_trader": {"available": True, "ratio": 1.35, "change_24h_pct": 4.0},
            "open_interest": {"available": True, "change_1h_pct": 1.8},
            "taker_ratio": {"available": True, "buy_sell_ratio": 1.18},
        },
        price_change_1h=1.2,
        volume_surge=1.3,
        upper_wick_ratio=0.15,
        funding_rate=0.0001,
        side="LONG",
    )
    assert healthy["level"] == "healthy"
    assert healthy["traffic_light"] == "green"
    assert healthy["score"] < 40

    # 派发预警：放量滞涨 + 散户追多大户回落
    warning = evaluate_distribution_risk(
        sentiment={
            "long_short": {"available": True, "ratio": 1.65},
            "top_trader": {"available": True, "ratio": 0.92, "change_24h_pct": -6.0},
            "open_interest": {"available": True, "change_1h_pct": 0.5},
        },
        price_change_1h=0.4,
        volume_surge=2.3,
        side="LONG",
    )
    assert warning["level"] == "warning"
    assert warning["traffic_light"] == "yellow"
    assert 40 <= warning["score"] < 70

    # 高危出货：叠加长上影 + 费率发烫 + 主动卖盘 + 链上大额转入交易所
    danger = radar.evaluate(
        sentiment={
            "long_short": {"available": True, "ratio": 1.9},
            "top_trader": {"available": True, "ratio": 0.85, "change_24h_pct": -9.0},
            "open_interest": {"available": True, "change_1h_pct": -3.5},
            "taker_ratio": {"available": True, "buy_sell_ratio": 0.72},
        },
        price_change_1h=2.0,
        volume_surge=2.5,
        upper_wick_ratio=0.55,
        funding_rate=0.0008,
        onchain_alerts=[
            {"type": "exchange_inflow", "severity": "high", "summary": "某做市商向币安转入 500 万枚代币"},
        ],
        side="LONG",
    )
    assert danger["level"] == "danger"
    assert danger["traffic_light"] == "red"
    assert danger["score"] >= 70
    assert danger["recommended_action"] == "block_open_and_reduce"
    assert "币安转入" in danger["human_summary"]


def test_decision_router_three_modes_and_risk_guard():
    router = DecisionRouter({
        "action_modes": {
            "open": MODE_AI_GATE,
            "scale_in": MODE_HUMAN_CONFIRM,
            "scale_out": MODE_RULE_AUTO,
        }
    })

    # 1. 硬止损/风控必须强制规则立即执行
    guard_res = router.route(action=ACTION_RISK_GUARD, side="LONG", volatility_tier="extreme")
    assert guard_res["execute_now"] is True
    assert guard_res["effective_mode"] == MODE_RULE_AUTO

    # 2. AI 审核通过并带有仓位调节系数
    ai_ok = router.route(
        action=ACTION_OPEN,
        side="LONG",
        volatility_tier={"tier": "high", "escalate_to_human": False},
        ai_review={"approved": True, "size_multiplier": 0.75, "reason": "结构良好但波动略高，建议 0.75x"},
    )
    assert ai_ok["execute_now"] is True
    assert ai_ok["ai_size_multiplier"] == 0.75

    # 3. 极端妖币自动升级为人工确认
    extreme_open = router.route(
        action=ACTION_OPEN,
        side="LONG",
        volatility_tier={"tier": "extreme", "escalate_to_human": True},
        ai_review={"approved": True, "size_multiplier": 0.8},
    )
    assert extreme_open["execute_now"] is False
    assert extreme_open["requires_approval"] is True
    assert extreme_open["effective_mode"] == MODE_HUMAN_CONFIRM
    assert extreme_open["escalated"] is True

    # 4. 高危出货拦截做多开仓，同时加速规则减仓
    danger_dist = {"level": "danger", "score": 82}
    blocked_open = router.route(
        action=ACTION_OPEN,
        side="LONG",
        distribution_report=danger_dist,
        ai_review={"approved": True},
    )
    assert blocked_open["blocked"] is True
    assert blocked_open["execute_now"] is False

    fast_exit = router.route(
        action=ACTION_SCALE_OUT,
        side="LONG",
        distribution_report=danger_dist,
    )
    assert fast_exit["execute_now"] is True
    assert fast_exit["effective_mode"] == MODE_RULE_AUTO

    # 5. AI 判定边界且需要人工复核时转交人工
    borderline = router.route(
        action=ACTION_OPEN,
        side="LONG",
        ai_review={"approved": False, "needs_human_review": True, "reason": "关键阻力位附近，请人工拍板"},
    )
    assert borderline["requires_approval"] is True
    assert borderline["execute_now"] is False


def test_approval_queue_lifecycle_drift_guard_and_persistence(tmp_path):
    store_file = tmp_path / "approvals.json"
    cfg = {
        "approval_queue": {
            "ttl_seconds": 60,
            "max_price_drift_pct": 1.5,
            "on_timeout": "reject",
            "max_pending_items": 5,
        }
    }
    q = ApprovalQueue(storage_path=store_file, cfg=cfg)
    base_ts = 1_700_000_000.0

    # 入队并验证同标的同动作去重更新
    first = q.enqueue(
        symbol="PEPEUSDT",
        action="scale_in",
        side="LONG",
        signal_price=0.0100,
        suggested_margin_u=200.0,
        suggested_leverage=3,
        rule_reasons=["回踩 2.5% 且已保本"],
        now=base_ts,
    )
    second = q.enqueue(
        symbol="PEPEUSDT",
        action="scale_in",
        side="LONG",
        signal_price=0.0102,
        suggested_margin_u=180.0,
        suggested_leverage=3,
        now=base_ts + 5,
    )
    assert first["approval_id"] == second["approval_id"]
    assert len(q.list_pending(now=base_ts + 6)) == 1

    # 价格漂移超过 1.5% 触发防追高自动作废
    stale_res = q.approve(second["approval_id"], current_price=0.0105, size_ratio=1.0, now=base_ts + 10)
    assert stale_res["ok"] is False
    assert stale_res["status"] == "stale"

    # 新建另一条，验证 50% 调仓批准 + 重启后持久化加载
    item2 = q.enqueue(
        symbol="WIFUSDT",
        action="open",
        side="LONG",
        signal_price=2.00,
        suggested_margin_u=300.0,
        now=base_ts + 20,
    )
    ok_res = q.approve(item2["approval_id"], current_price=2.01, size_ratio=0.5, now=base_ts + 30)
    assert ok_res["ok"] is True
    assert ok_res["approved_margin_u"] == 150.0

    # 新建第三条并验证超时作废
    item3 = q.enqueue(
        symbol="DOGEUSDT",
        action="scale_in",
        side="LONG",
        signal_price=0.30,
        suggested_margin_u=100.0,
        now=base_ts + 40,
    )
    assert len(q.list_pending(now=base_ts + 105)) == 0
    late_res = q.approve(item3["approval_id"], current_price=0.30, now=base_ts + 105)
    assert late_res["ok"] is False
    assert late_res["status"] == "expired"

    # 重新实例化，验证落盘历史保留
    q_reloaded = ApprovalQueue(storage_path=store_file, cfg=cfg)
    recent = q_reloaded.list_recent(limit=10, now=base_ts + 110)
    statuses = {r["symbol"]: r["status"] for r in recent}
    assert statuses["WIFUSDT"] == "approved"
    assert statuses["DOGEUSDT"] == "expired"
    assert statuses["PEPEUSDT"] == "stale"
