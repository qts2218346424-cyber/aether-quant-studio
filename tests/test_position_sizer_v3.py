"""v3.0 以损定仓 (R-Multiple) 与组合风控引擎单元测试。"""

from __future__ import annotations

import copy
import json
import time
from fastapi.testclient import TestClient

import app as main_app
from config import load_config, save_config
from src.core.position_sizer import (
    RISK_PRESETS,
    PositionSizer,
    compute_portfolio_heat,
    get_risk_preset,
)
from src.core.risk_manager import RiskManager


def test_risk_presets_definition():
    assert set(RISK_PRESETS.keys()) == {"conservative", "balanced", "active"}
    c = get_risk_preset("conservative")
    b = get_risk_preset("balanced")
    a = get_risk_preset("active")
    assert c["risk_per_trade_pct"] < b["risk_per_trade_pct"] < a["risk_per_trade_pct"]
    assert c["max_leverage"] <= b["max_leverage"] <= a["max_leverage"]


def test_r_multiple_inverse_position_sizing():
    sizer = PositionSizer({"risk_preset": "balanced"})
    # 余额 1000U，单笔 1.25% = 12.5U 恒定风险
    # 止损距离 1% 时：qty * (100 * 0.01) = 12.5 => qty = 12.5, notional = 1250
    plan_tight = sizer.calculate_plan(
        balance=1000.0,
        entry_price=100.0,
        side="LONG",
        stop_price=99.0,
        risk_pct=1.25,
        max_exchange_leverage=20,
    )
    # 止损距离翻倍至 2% 时，仓位必须减半、风险额依然恒定 ~12.5U
    plan_wide = sizer.calculate_plan(
        balance=1000.0,
        entry_price=100.0,
        side="LONG",
        stop_price=98.0,
        risk_pct=1.25,
        max_exchange_leverage=20,
    )
    assert plan_tight["allowed"] is True
    assert plan_wide["allowed"] is True
    assert abs(plan_tight["risk_u"] - 12.5) < 0.5
    assert abs(plan_wide["risk_u"] - 12.5) < 0.5
    assert round(plan_tight["qty"] / plan_wide["qty"], 1) == 2.0
    assert plan_tight["tp1"] == 101.5
    assert plan_tight["tp2"] == 102.5
    assert plan_tight["tp3"] == 104.0
    assert plan_tight["breakeven_trigger"] == 101.0


def test_liquidation_safety_buffer_clamps_leverage():
    sizer = PositionSizer({"risk_preset": "active"})  # active max_leverage = 20
    # 止损距离 8% -> 1.8 倍强平缓冲需要 >= 14.9% 强平距离，因此杠杆被安全钳位在 <= 6x
    plan = sizer.calculate_plan(
        balance=1000.0,
        entry_price=100.0,
        side="LONG",
        stop_price=92.0,
        risk_pct=2.0,
        max_exchange_leverage=50,
    )
    assert plan["leverage"] <= 6
    assert plan["liq_safety_ratio"] >= 1.8


def test_portfolio_heat_and_same_direction_blocks():
    open_positions = [
        {"symbol": "BTCUSDT", "positionAmt": "0.02", "entryPrice": "80000", "markPrice": "80000"},
        {"symbol": "ETHUSDT", "positionAmt": "0.5", "entryPrice": "3000", "markPrice": "3000"},
        {"symbol": "SOLUSDT", "positionAmt": "10", "entryPrice": "150", "markPrice": "150"},
        {"symbol": "BNBUSDT", "positionAmt": "2", "entryPrice": "600", "markPrice": "600"},
    ]
    tp_state = {
        "BTCUSDT": {"side": "LONG", "stop_price": 78400.0},  # 0.02 * 1600 = 32U
        "ETHUSDT": {"side": "LONG", "stop_price": 2940.0},   # 0.5 * 60 = 30U
        "SOLUSDT": {"side": "LONG", "stop_price": 147.0},    # 10 * 3 = 30U
        "BNBUSDT": {"side": "LONG", "stop_price": 588.0},    # 2 * 12 = 24U
    }
    heat = compute_portfolio_heat(1000.0, open_positions, tp_state=tp_state)
    assert heat["long_count"] == 4
    assert heat["total_heat_u"] == 116.0
    assert heat["total_heat_pct"] == 11.6

    sizer = PositionSizer({"risk_preset": "balanced"})  # max_same_direction=4, max_heat=8%
    plan = sizer.calculate_plan(
        balance=1000.0,
        entry_price=100.0,
        side="LONG",
        stop_price=98.0,
        open_positions=open_positions,
        tp_state=tp_state,
    )
    assert plan["allowed"] is False
    assert "同向持仓" in plan["reason"]


def test_risk_manager_gate_supports_portfolio_heat():
    rm = RiskManager({"max_positions": 6, "max_single_risk_pct": 5.0})
    rm.apply_preset("conservative")
    assert rm.max_portfolio_heat_pct == 5.0
    ok, _, reason, _ = rm.check_execution_risk_gate(
        symbol="SOLUSDT",
        side="LONG",
        price=100.0,
        quantity=1.0,
        requested_leverage=3,
        balance=1000.0,
        open_positions=[],
        sl_price=98.0,
        data_last_updated_ts=time.time(),
        portfolio_heat_pct=5.4,
        same_direction_count=0,
    )
    assert ok is False
    assert "热力" in reason


def test_risk_v3_routes_heat_calc_and_preset():
    client = TestClient(main_app.app)
    orig_cfg = copy.deepcopy(load_config())
    try:
        r_heat = client.get("/api/risk/portfolio_heat")
        assert r_heat.status_code == 200
        assert r_heat.json()["ok"] is True
        assert "presets" in r_heat.json()

        r_calc = client.post("/api/risk/calc_plan", json={
            "symbol": "SOLUSDT",
            "side": "LONG",
            "entry_price": 150.0,
            "stop_price": 147.0,
            "risk_pct": 1.0,
            "balance": 1000.0,
        })
        assert r_calc.status_code == 200
        plan = r_calc.json()
        assert plan["ok"] is True
        assert plan["allowed"] is True
        assert abs(plan["risk_u"] - 10.0) < 0.5

        r_preset = client.post("/api/risk/apply_preset", json={"preset": "conservative"})
        assert r_preset.status_code == 200
        assert r_preset.json()["ok"] is True
        assert r_preset.json()["preset"] == "conservative"
        assert load_config()["risk_preset"] == "conservative"
    finally:
        save_config(orig_cfg)
        main_app.trader.cfg = orig_cfg
        main_app.trader.position_sizer.update_config(orig_cfg)
