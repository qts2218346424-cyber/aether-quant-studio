"""个人交易习惯画像引擎与 AI 波段止盈校准单元测试。"""

from __future__ import annotations

import json
from pathlib import Path

from ai_analyst import AIAnalyst
from src.core.habit_profiler import TradingHabitProfiler


def test_habit_profiler_learns_swing_targets_from_positions_and_trades(tmp_path: Path):
    trades_file = tmp_path / "trades_2026-12-20.json"
    trades_file.write_text(
        json.dumps(
            [
                {"type": "close", "source": "binance", "side": "SHORT", "entry_price": 100, "exit_price": 88, "qty": 0.2, "pnl": 2.4, "leverage": 10},
                {"type": "close", "source": "binance", "side": "SHORT", "entry_price": 100, "exit_price": 84, "qty": 0.2, "pnl": 3.2, "leverage": 20},
                {"type": "close", "source": "binance", "side": "LONG", "entry_price": 100, "exit_price": 108, "qty": 0.2, "pnl": 1.6, "leverage": 15},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    open_positions = [
        {"symbol": "ZECUSDT", "side": "SHORT", "leverage": 20, "qty": 0.03, "entry_price": 815.0, "mark_price": 704.0},
        {"symbol": "SKYAIUSDT", "side": "SHORT", "leverage": 6, "qty": 100, "entry_price": 0.10, "mark_price": 0.078},
        {"symbol": "GOOGLUSDT", "side": "LONG", "leverage": 20, "qty": 0.1, "entry_price": 320.0, "mark_price": 346.0},
    ]

    profiler = TradingHabitProfiler(data_dir=tmp_path)
    profile = profiler.analyze(open_positions=open_positions, force=True)

    assert profile["tp1_pct"] >= 5.0
    assert profile["tp2_pct"] >= 12.0
    assert profile["tp3_pct"] >= 22.0
    assert profile["short_bias_pct"] > 50.0
    assert profile["stop_tolerance_pct"] >= 5.0
    assert len(profile["insights"]) >= 3


def test_short_position_advice_never_places_tp_above_live_price():
    """复现用户 ZECUSDT 20x 空单浮盈 +13.6% 场景：
    1. 所有 scaled_tp 必须严格低于现价（盈利前方），绝不把跟踪止损混入止盈线；
    2. 移动保盈线 trailing_stop 必须位于开仓价下方、现价上方（锁定利润）。
    """
    analyst = AIAnalyst()
    habit = {
        "style": "大波段埋伏 · 小仓多标的",
        "tp1_pct": 7.5,
        "tp2_pct": 16.0,
        "tp3_pct": 28.0,
        "stop_tolerance_pct": 8.0,
        "trailing_giveback_ratio": 0.32,
    }
    pos = {
        "symbol": "ZECUSDT",
        "side": "SHORT",
        "entry_price": 815.0,
        "mark_price": 704.0,
        "leverage": 20,
        "liquidation_price": 980.0,
    }
    advice = analyst._position_advice(
        action="偏多",
        confidence=70,
        position=pos,
        price=704.0,
        atr=3.5,  # 5m 小周期 ATR 约 0.5%
        supports=[660.0, 610.0],
        resistances=[720.0, 750.0],
        htf_trend=-1,
        habit_profile=habit,
    )

    assert len(advice["scaled_tp"]) == 3
    for tp in advice["scaled_tp"]:
        assert tp["price"] < 704.0, f"空单止盈位 {tp['price']} 竟然高于现价 704.0!"
        assert "止损" not in tp["label"]

    # 移动保盈线在现价上方、开仓价下方，保住大部分浮盈
    assert 704.0 < advice["trailing_stop"] < 815.0


def test_habit_calibrated_entry_plan_avoids_tiny_5m_atr_targets():
    analyst = AIAnalyst()
    habit = {
        "style": "大波段埋伏 · 小仓多标的",
        "tp1_pct": 7.0,
        "tp2_pct": 15.0,
        "tp3_pct": 26.0,
        "stop_tolerance_pct": 7.5,
    }
    # 5m 极小 ATR (0.4%) 场景下，按习惯校准后的止盈目标应达到波段级别而非 1%
    plan = analyst._build_entry_plan(
        action="偏空",
        confidence=80,
        price=700.0,
        atr=2.8,
        supports=[692.0],
        resistances=[704.0],
        htf_trend=-1,
        habit_profile=habit,
    )
    assert plan["status"] == "READY"
    assert plan["habit_calibrated"] is True
    assert plan["tp1_pct"] >= 6.5
    assert plan["tp2_pct"] >= 14.0
    assert plan["tp3_pct"] >= 24.0
    assert plan["stop_loss"] > plan["entry_high"] > plan["entry_low"] > plan["tp1"] > plan["tp2"] > plan["tp3"]
