"""第二阶段集成测试：Trader 主循环接线、审批闭环、雷达告警与 REST API。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import routes_trading
from src.core.approval_queue import ApprovalQueue
from src.core.decision_router import DecisionRouter
from src.core.position_sizer import PositionSizer
from src.core.risk_manager import RiskManager
from src.core.trader import Trader
from src.strategies.distribution_radar import DistributionRadar


class _FakeClient:
    def __init__(self):
        self.open_long_calls = []
        self.open_short_calls = []
        self.protective_calls = []
        self.balance = 5000.0
        self.positions = []
        self.last_price = 100.0

    async def get_account(self):
        return {
            "totalWalletBalance": str(self.balance),
            "availableBalance": str(self.balance * 0.9),
            "totalUnrealizedProfit": "0.0",
            "totalMarginBalance": str(self.balance),
        }

    async def get_positions(self):
        return list(self.positions)

    async def get_ticker(self, symbol):
        return {"symbol": symbol, "lastPrice": str(self.last_price)}

    async def normalize_quantity(self, symbol, qty):
        return round(float(qty), 4)

    async def market_open_long(self, symbol, qty):
        self.open_long_calls.append((symbol, qty))
        return {"orderId": 1001, "status": "FILLED", "executedQty": str(qty), "avgPrice": str(self.last_price)}

    async def market_open_short(self, symbol, qty):
        self.open_short_calls.append((symbol, qty))
        return {"orderId": 1002, "status": "FILLED", "executedQty": str(qty), "avgPrice": str(self.last_price)}

    async def clamp_leverage(self, symbol, requested):
        return min(int(requested), 10), 20

    async def quantity_for_notional(self, symbol, price, notional):
        return round(float(notional) / float(price), 4) if price > 0 else 0.0


def _build_test_trader(tmp_path) -> Trader:
    t = Trader.__new__(Trader)
    t.cfg = {
        "leverage": 5,
        "interval": "15m",
        "risk": {"max_positions": 4, "max_total_notional_multiple": 8, "max_position_notional_multiple": 6},
        "strategy": {"blacklist": [], "avoid_hours": [], "position_management": {"swing_max_leverage": 6}},
        "hybrid_control": {
            "enabled": True,
            "action_modes": {"open": "ai_gate", "scale_in": "human_confirm", "scale_out": "rule_auto"},
            "approval_queue": {"ttl_seconds": 120, "max_price_drift_pct": 1.5, "on_timeout": "reject", "max_pending_items": 10},
            "distribution_radar": {"enabled": True, "warning_score": 40, "danger_score": 70, "block_long_on_danger": True, "escalate_add_on_warning": True},
        },
    }
    t.client = _FakeClient()
    t.strategy = SimpleNamespace(cfg=t.cfg["strategy"])
    t.risk = RiskManager(t.cfg["risk"])
    t.position_sizer = PositionSizer(t.cfg)
    t.decision_router = DecisionRouter(t.cfg)
    t.approval_queue = ApprovalQueue(storage_path=tmp_path / "pending_approvals.json", cfg=t.cfg)
    t.distribution_radar = DistributionRadar(t.cfg)
    t.latest_distribution_reports = {}
    t.onchain_alerts = {}
    t.latest_smart_money = {}
    t.latest_indicators = {}
    t.latest_klines = {}
    t.klines_cache = {}
    t.funding_rates = {}
    t.tp_state = {}
    t.execution_events = []
    t.trades_log = []
    t.signals_log = []
    t.grid_state = {}
    t.running = True
    t.auto_trade = True
    t.live_trading_enabled = False
    t.paper_trading = True
    t.trading_mode = "PAPER"
    t.entry_decision_mode = "strategy_direct"
    t.leverage = 5
    t.interval = "15m"
    t.htf_interval = "1h"
    t.swing_interval = "1h"
    t.symbols = ["SOLUSDT", "PEPEUSDT"]
    t.last_market_data_ts = __import__("time").time()
    t.typesafe_engine = SimpleNamespace(enabled=False, autonomous_enabled=False)
    t._cooldown_until = {}

    t._trade_symbol_allowed = lambda sym: True
    t._cooldown_blocked = lambda sym: False
    t._liquidity_snapshot = lambda sym: asyncio.sleep(0, result={"allowed": True})
    t._market_selection_cfg = lambda: {}
    t._auto_entry_min_base_score = lambda: 0.0
    t._smart_money_snapshot = lambda sym: asyncio.sleep(0, result={})
    t._smart_money_decision = lambda sig, smart: {"pass": True}
    t._position_management_cfg = lambda: t.cfg["strategy"]["position_management"]
    t._profit_bet_cfg = lambda: {}
    t._execution_cfg = lambda: {"min_notional_buffer_pct": 2.0, "max_notional_overshoot_pct": 15.0}
    t._bot_managed_position_count = lambda open_pos: len(open_pos)
    t._record_execution_event = lambda *args, **kwargs: t.execution_events.append((args, kwargs))
    t.record_decision_snapshot = lambda *args, **kwargs: None
    t._entry_size_pct = lambda factor, default: default
    t._planned_entry_notional = lambda bal, pct, lev: bal * pct * lev
    t._refresh_positions = lambda: asyncio.sleep(0, result=t.client.positions)
    t.watch_symbols = lambda: t.symbols
    t._liquidity_cfg = lambda: {}
    t._order_execution = lambda order: {
        "executed_qty": float(order.get("executedQty", 0)),
        "avg_price": float(order.get("avgPrice", 0)),
        "requested_qty": float(order.get("executedQty", 0)),
        "normalized_qty": float(order.get("executedQty", 0)),
        "order_id": order.get("orderId"),
        "status": order.get("status", "FILLED"),
        "completed": True,
    }
    async def _fake_protective(symbol, side, sl, tp):
        t.client.protective_calls.append((symbol, side, sl, tp))
    t._place_protective_orders = _fake_protective
    return t


def test_onchain_alert_triggers_red_radar_and_blocks_long_open(tmp_path):
    t = _build_test_trader(tmp_path)
    t.klines_cache["PEPEUSDT"] = {
        "closes": [0.0095, 0.0096, 0.0097, 0.0098, 0.0100],
        "highs": [0.0096, 0.0097, 0.0098, 0.0099, 0.0103],
        "lows": [0.0094, 0.0095, 0.0096, 0.0097, 0.0098],
        "volumes": [100] * 11 + [250],
    }
    t.funding_rates["PEPEUSDT"] = 0.0007
    t.latest_smart_money["PEPEUSDT"] = {
        "long_short": {"available": True, "ratio": 1.8},
        "top_trader": {"available": True, "ratio": 0.85, "change_24h_pct": -8.0},
        "open_interest": {"available": True, "change_1h_pct": -3.0},
    }
    res = t.inject_onchain_alert("PEPEUSDT", {
        "type": "exchange_inflow",
        "severity": "high",
        "summary": "某做市商向币安转入 800 万 PEPE",
    })
    assert res["ok"] is True
    assert res["report"]["level"] == "danger"
    assert res["report"]["traffic_light"] == "red"

    # 触发做多信号时应被混合路由器拦截，不产生真实下单
    asyncio.run(t._execute_signal(
        "PEPEUSDT", 1, 0.01,
        candidate_context={"score": 70, "indicators": {"atr_pct": 3.5}},
    ))
    assert len(t.client.open_long_calls) == 0
    assert any(ev[0][1] == "skipped" and ev[0][4] == "HybridRouter" for ev in t.execution_events)


def test_pullback_add_enqueues_approval_and_executes_on_approve(tmp_path):
    t = _build_test_trader(tmp_path)
    t.client.last_price = 108.0
    t.latest_klines["SOLUSDT"] = {"close": 108.0}
    t.client.positions = [{"symbol": "SOLUSDT", "positionAmt": "2.0", "entryPrice": "100.0", "markPrice": "108.0", "leverage": "5"}]
    t.tp_state["SOLUSDT"] = {"side": "LONG", "first_qty": 2.0, "orig_qty": 2.0, "add_count": 0}

    did_add = asyncio.run(t._exec_pullback_add(
        "SOLUSDT", "LONG", 100.0, 108.0, 2.5,
        pos=t.client.positions[0],
        ap={"add_ratio": 0.5},
    ))
    # 因 scale_in=human_confirm，必须进入待确认队列而不立即市价加仓
    assert did_add is False
    assert len(t.client.open_long_calls) == 0
    pending = t.approval_queue.list_pending()
    assert len(pending) == 1
    apr_id = pending[0]["approval_id"]
    assert pending[0]["action"] == "scale_in"

    # 价格漂移过大 -> 防追高拦截
    t.latest_klines["SOLUSDT"] = {"close": 115.0}
    stale = asyncio.run(t.approve_pending_action(apr_id, size_ratio=1.0))
    assert stale["ok"] is False
    assert stale["status"] == "stale"

    # 重新入队一次并正常批准 50%
    t.latest_klines["SOLUSDT"] = {"close": 108.2}
    did_add2 = asyncio.run(t._exec_pullback_add(
        "SOLUSDT", "LONG", 100.0, 108.0, 2.5,
        pos=t.client.positions[0],
        ap={"add_ratio": 0.5},
    ))
    assert did_add2 is False
    apr_id2 = t.approval_queue.list_pending()[0]["approval_id"]
    approved = asyncio.run(t.approve_pending_action(apr_id2, size_ratio=0.5))
    assert approved["ok"] is True
    assert len(t.client.open_long_calls) == 1
    assert len(t.client.protective_calls) == 1


def test_reject_pending_action_sets_cooldown_and_rest_routes(tmp_path, monkeypatch):
    t = _build_test_trader(tmp_path)
    app = FastAPI()
    app.include_router(routes_trading.router)
    monkeypatch.setattr(routes_trading, "get_trader", lambda: t)
    client = TestClient(app)

    # 1. 热切换三模式配置
    r_cfg = client.post("/api/hybrid_control/config", json={"action_modes": {"open": "human_confirm"}})
    assert r_cfg.status_code == 200
    assert r_cfg.json()["hybrid_control"]["action_modes"]["open"] == "human_confirm"

    # 2. 触发开仓信号入队待确认
    t.latest_klines["SOLUSDT"] = {"close": 150.0}
    asyncio.run(t._execute_signal(
        "SOLUSDT", 1, 150.0,
        candidate_context={"score": 75, "indicators": {"atr_pct": 4.0}},
    ))
    r_list = client.get("/api/approvals")
    assert r_list.status_code == 200
    pending = r_list.json()["pending"]
    assert len(pending) == 1
    apr_id = pending[0]["approval_id"]

    # 3. 人工拒绝并设置 900s 冷却
    r_rej = client.post(f"/api/approvals/{apr_id}/reject", json={"reason": "上方阻力太强", "cooldown_sec": 900})
    assert r_rej.status_code == 200
    assert r_rej.json()["ok"] is True
    assert t._cooldown_until["SOLUSDT"] > 0

    # 4. 通过 REST 接口注入链上告警并检查 get_status
    r_alert = client.post("/api/distribution_radar/onchain_alert", json={
        "symbol": "SOLUSDT",
        "type": "exchange_inflow",
        "severity": "high",
        "summary": "巨鲸转入 20 万 SOL 至币安",
    })
    assert r_alert.status_code == 200
    assert "SOLUSDT" in client.get("/api/distribution_radar").json()["reports"]

    status = asyncio.run(t.get_status())
    assert "pending_approvals" in status
    assert "hybrid_control" in status
    assert "distribution_radar" in status
