"""持仓部分平仓与止盈止损在线调整（查询 / 设置 / 替换 / 撤销）单元测试。"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import routes_trading
from src.paths import load_frontend_bundle_text
from trader import Trader


def _pos(symbol="ZECUSDT", amt="-0.4", entry="813.44", mark="703.44", lev="20"):
    return {
        "symbol": symbol,
        "positionAmt": amt,
        "entryPrice": entry,
        "markPrice": mark,
        "unRealizedProfit": "44.0",
        "leverage": lev,
        "updateTime": 1234,
    }


@pytest.fixture
def live_trader(monkeypatch):
    monkeypatch.setenv("AETHER_AI_SYMBOLS", "SOLUSDT")
    cfg = json.loads(Path("config.example.json").read_text(encoding="utf-8"))
    with patch("trader.load_config", return_value=cfg):
        t = Trader()
    t.trading_mode = "LIVE"
    t.live_trading_enabled = t.client.live_trading_enabled = True
    t.paper_trading = t.client.paper_trading = False
    c = t.client
    c._request = AsyncMock(side_effect=AssertionError("offline"))
    c.get_positions = AsyncMock(return_value=[_pos()])
    c._quantity_rule = AsyncMock(return_value=(Decimal("0.01"), Decimal("0.01"), Decimal("100"), Decimal("5")))
    c.normalize_quantity = AsyncMock(side_effect=lambda sym, q: round(int(float(q) * 100) / 100.0, 2))
    c.market_close_short = AsyncMock(return_value={"orderId": 501, "status": "FILLED", "executedQty": "0.2", "avgPrice": "703.44"})
    c.market_close_long = AsyncMock(return_value={"orderId": 502, "status": "FILLED", "executedQty": "0.2", "avgPrice": "100.0"})
    c.get_open_algo_orders = AsyncMock(return_value=[
        {"algoId": 1001, "orderType": "STOP_MARKET", "side": "BUY", "triggerPrice": "750", "quantity": "0.4", "algoStatus": "NEW"},
        {"algoId": 1002, "orderType": "TAKE_PROFIT_MARKET", "side": "BUY", "triggerPrice": "650", "quantity": "0.4", "algoStatus": "NEW"},
    ])
    c.place_protective_stop = AsyncMock(side_effect=[
        {"algoId": 2001, "algoStatus": "NEW"},
        {"algoId": 2002, "algoStatus": "NEW"},
    ])
    c.cancel_algo_order = AsyncMock(return_value={"algoId": "1001", "code": "200"})
    monkeypatch.setattr("trader.journal.record_close", Mock())
    monkeypatch.setattr(routes_trading, "get_trader", lambda: t)
    return t


@pytest.fixture
def api(live_trader):
    app = FastAPI()
    app.include_router(routes_trading.router)
    return TestClient(app)


def test_partial_close_by_ratio_and_dust_guard(live_trader, api):
    # 50% 部分平空仓：0.4 -> 0.2
    r = api.post("/api/close", json={"symbol": "ZECUSDT", "side": "SHORT", "ratio": 50}).json()
    assert r["ok"] is True
    assert r["partial"] is True
    assert r["remaining_est_qty"] == 0.2
    live_trader.client.market_close_short.assert_awaited_once_with("ZECUSDT", 0.2)

    # 若换算数量小于最小步长，安全拒绝，绝不误触发全平
    live_trader.client.market_close_short.reset_mock()
    live_trader.client.normalize_quantity = AsyncMock(return_value=0.0)
    r_dust = api.post("/api/close", json={"symbol": "ZECUSDT", "side": "SHORT", "qty": 0.001}).json()
    assert r_dust["ok"] is False
    assert "最小下单步长" in r_dust["error"]
    live_trader.client.market_close_short.assert_not_awaited()


def test_get_and_update_position_protection_replaces_old_after_confirm(live_trader, api):
    # 1. 查询现有条件单
    g = api.get("/api/position/protection", params={"symbol": "ZECUSDT", "side": "SHORT"}).json()
    assert g["ok"] is True
    assert g["sl_orders"][0]["algo_id"] == "1001"
    assert g["tp_orders"][0]["algo_id"] == "1002"

    # 2. 更新止损（移动保盈 738 > 现价 703.44）与止盈（630 < 现价 703.44），50% 半仓保护
    u = api.post("/api/position/protection", json={
        "symbol": "ZECUSDT", "side": "SHORT", "sl": 738.0, "tp": 630.0, "ratio": 50
    }).json()
    assert u["ok"] is True
    assert u["qty"] == 0.2
    assert u["placed"]["sl"]["algo_id"] == "2001"
    assert u["placed"]["tp"]["algo_id"] == "2002"
    assert set(u["cancelled"]) == {"1001", "1002"}
    assert live_trader.client.place_protective_stop.await_count == 2
    assert live_trader.client.cancel_algo_order.await_count == 2


def test_update_protection_rejects_wrong_side_and_supports_cancel_only(live_trader, api):
    # 空单止损设在现价下方（会瞬间触发）必须拦截
    bad = api.post("/api/position/protection", json={"symbol": "ZECUSDT", "side": "SHORT", "sl": 680.0}).json()
    assert bad["ok"] is False
    assert "高于现价" in bad["error"]

    # 单独撤销现有止盈单
    c = api.post("/api/position/protection", json={"symbol": "ZECUSDT", "side": "SHORT", "cancel_tp": True}).json()
    assert c["ok"] is True
    assert c["cancelled"] == ["1002"]
    live_trader.client.cancel_algo_order.assert_awaited_once_with("ZECUSDT", "1002")


def test_batch_positions_protections_endpoint(live_trader, api):
    live_trader.client.get_open_algo_orders = AsyncMock(return_value=[
        {"symbol": "ZECUSDT", "algoId": 1001, "orderType": "STOP_MARKET", "side": "BUY", "triggerPrice": "750", "quantity": "0.4", "algoStatus": "NEW"},
        {"symbol": "ZECUSDT", "algoId": 1002, "orderType": "TAKE_PROFIT_MARKET", "side": "BUY", "triggerPrice": "630", "quantity": "0.4", "algoStatus": "NEW"},
    ])
    resp = api.get("/api/positions/protections", params={"force": "true"}).json()
    assert resp["ok"] is True
    zec = resp["protections"]["ZECUSDT:SHORT"]
    assert zec["sl"][0]["trigger_price"] == 750.0
    assert zec["tp"][0]["trigger_price"] == 630.0


def test_frontend_contains_partial_close_and_tpsl_dialogs():
    html = load_frontend_bundle_text()
    for token in (
        'id="st-partial-close-dialog"',
        'id="st-tpsl-dialog"',
        'id="simple-held-strip"',
        'id="st-panel-tabs"',
        'id="st-manage-view"',
        'id="simple-pos-toolbar"',
        'id="pro-pos-toolbar"',
        'id="st-tpsl-quick-sl"',
        'id="st-tpsl-quick-tp"',
        "function setProPosFilter",
        "function setProPosSort",
        "function tpslDlgQuickSl",
        "function tpslDlgQuickTp",
        "function openSimplePartialClose",
        "function openSimpleTpSlModal",
        "function focusManagePosition",
        "function mgrSubmitProtection",
        "function mgrQuickSl",
        "function mgrQuickTp",
        "function refreshAllPositionProtections",
        "/api/position/protection",
        "/api/positions/protections",
    ):
        assert token in html, f"Missing token: {token}"
