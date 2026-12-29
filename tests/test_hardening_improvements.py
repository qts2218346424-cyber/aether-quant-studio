"""专项深度加固回归测试：覆盖传输层全端点模拟守卫、配置热更新隔离、幂等键前置释放、路由入参门禁及急停网格收尾。"""

from __future__ import annotations

import copy
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import app as app_module
from binance_client import BinanceAPIError, BinanceFuturesClient, OrderWriteBlocked
from risk_manager import RiskManager
from src.api import order_intents
from trader import Trader


@pytest.mark.anyio
@pytest.mark.parametrize("method,path", [
    ("POST", "/fapi/v1/order"),
    ("POST", "/fapi/v1/algoOrder"),
    ("DELETE", "/fapi/v1/order"),
    ("DELETE", "/fapi/v1/allOpenOrders"),
    ("DELETE", "/fapi/v1/algoOrder"),
    ("POST", "/fapi/v1/leverage"),
    ("POST", "/fapi/v1/marginType"),
    ("POST", "/fapi/v1/batchOrders"),
])
async def test_simulated_transport_blocks_all_exchange_write_endpoints(method, path):
    client = BinanceFuturesClient({
        "api_key": "",
        "api_secret": "",
        "live_trading_enabled": False,
        "paper_trading": True,
    })
    session = MagicMock()
    client._get_session = AsyncMock(return_value=session)

    with pytest.raises(OrderWriteBlocked):
        await client._request(method, path, {"symbol": "BTCUSDT"}, signed=True)
    session.request.assert_not_called()


@pytest.mark.anyio
async def test_get_retries_on_http_500_while_post_does_not(monkeypatch):
    client = BinanceFuturesClient({"api_key": "", "api_secret": ""})
    response = MagicMock(status=500, headers={})
    response.json = AsyncMock(return_value={"code": -1001, "msg": "Internal error"})
    session = MagicMock()
    session.request.return_value.__aenter__.return_value = response
    client._get_session = AsyncMock(return_value=session)
    monkeypatch.setattr("binance_client.asyncio.sleep", AsyncMock())

    with pytest.raises(BinanceAPIError) as exc_info:
        await client._request("GET", "/fapi/v1/ticker/price", {"symbol": "BTCUSDT"})
    assert exc_info.value.status == 500
    assert session.request.call_count == 3


def test_config_route_rejects_trading_mode_flag_tampering_and_persists_cleared_proxy(monkeypatch):
    base_cfg = {
        "api_key": "dummy_key",
        "api_secret": "dummy_secret",
        "live_trading_enabled": False,
        "paper_trading": True,
        "trading_mode": "PAPER",
        "proxy": "http://127.0.0.1:7890",
        "account": {"proxy": "http://127.0.0.1:7890"},
        "risk": {"max_positions": 3},
        "symbols": ["BTCUSDT"],
    }
    saved = []

    monkeypatch.setattr("src.api.routes_system.load_config", lambda: copy.deepcopy(base_cfg))
    monkeypatch.setattr("src.api.routes_system.save_config", lambda cfg: saved.append(copy.deepcopy(cfg)))

    fake_trader = SimpleNamespace(
        cfg=copy.deepcopy(base_cfg),
        risk=RiskManager(base_cfg["risk"]),
        client=SimpleNamespace(proxy="http://127.0.0.1:7890", _session=None),
        symbols=["BTCUSDT"],
        _normalize_symbols=Trader._normalize_symbols,
        _position_management_cfg=lambda: {"swing_interval": "1h"},
        swing_interval="1h",
        swing_cache={},
        swing_ohlc_cache={},
        _recommend_cache=None,
    )
    monkeypatch.setattr(app_module, "trader", fake_trader)

    client = TestClient(app_module.app)

    # 1. 试图经由 /api/config 直接篡改实盘开关必须被 422 拦截
    r_bad = client.post("/api/config", json={"live_trading_enabled": True, "paper_trading": False})
    assert r_bad.status_code == 422
    assert saved == []

    # 2. 携带原封不动的模式字段并清空 proxy 时正常落盘且磁盘/内存一致
    r_ok = client.post("/api/config", json={
        "live_trading_enabled": False,
        "paper_trading": True,
        "trading_mode": "PAPER",
        "proxy": "",
    })
    assert r_ok.status_code == 200
    assert len(saved) == 1
    assert saved[0]["proxy"] is None
    assert saved[0]["account"]["proxy"] == ""
    assert fake_trader.client.proxy is None


@pytest.mark.anyio
async def test_order_intent_releases_claim_on_local_validation_error_and_prunes_old_completed(tmp_path, monkeypatch):
    db_path = tmp_path / "intents.sqlite3"
    monkeypatch.setattr(order_intents, "ORDER_INTENT_DB", db_path)

    # 预插入一条 10 天前已完成记录与一条 10 天前待对账记录
    old_ts = time.time() - 10 * 86400
    with sqlite3.connect(db_path) as conn:
        order_intents._ensure_schema(conn)
        conn.execute(
            "INSERT INTO intents(id, payload, result, created_at) VALUES (?, ?, ?, ?)",
            ("old-done", "p1", '{"ok":true}', old_ts),
        )
        conn.execute(
            "INSERT INTO intents(id, payload, result, created_at) VALUES (?, ?, ?, ?)",
            ("old-pending", "p2", None, old_ts),
        )

    key = "valid_intent_key_123456"
    # 本地前置校验失败（ValueError）必须释放占位，允许后续修正参数或同参数重试不卡 409
    with pytest.raises(ValueError, match="bad qty"):
        await order_intents.execute_order_intent(
            "chart", key, {"symbol": "BTCUSDT", "qty": 0},
            AsyncMock(side_effect=ValueError("bad qty")),
        )

    # 再次使用相同 key 执行成功（说明之前的本地拒绝未卡死在 pending reconciliation）
    res = await order_intents.execute_order_intent(
        "chart", key, {"symbol": "BTCUSDT", "qty": 1},
        AsyncMock(return_value={"ok": True, "orderId": 42}),
    )
    assert res == {"ok": True, "orderId": 42}

    # 验证旧已完成记录已被清理，但旧待对账记录严格保留
    with sqlite3.connect(db_path) as conn:
        ids = {row[0] for row in conn.execute("SELECT id FROM intents").fetchall()}
    assert "old-done" not in ids
    assert "old-pending" in ids


def test_trading_routes_validate_rank_one_click_and_guard_auto_trade(monkeypatch):
    fake_risk = RiskManager()
    fake_trader = SimpleNamespace(
        auto_trade=False,
        trading_mode="READONLY",
        risk=fake_risk,
        rank_one_click_open=AsyncMock(return_value={"ok": True}),
    )
    monkeypatch.setattr(app_module, "trader", fake_trader)
    client = TestClient(app_module.app)

    # 1. READONLY 模式下禁止开启 auto_trade
    r_ro = client.post("/api/auto_trade", json={"enabled": True})
    assert r_ro.status_code == 409
    assert fake_trader.auto_trade is False

    # 2. 非布尔字符串 enabled="false" 必须 422 拒绝（避免被 bool("false") 误转为 True）
    fake_trader.trading_mode = "PAPER"
    r_str = client.post("/api/auto_trade", json={"enabled": "false"})
    assert r_str.status_code == 422

    # 3. 紧急急停生效时禁止开启 auto_trade
    fake_risk.trigger_emergency_stop("kill test")
    r_emg = client.post("/api/auto_trade", json={"enabled": True})
    assert r_emg.status_code == 409
    assert fake_trader.auto_trade is False

    # 4. 解除急停后可正常切换 auto_trade
    fake_risk.reset_emergency_stop()
    r_on = client.post("/api/auto_trade", json={"enabled": True})
    assert r_on.status_code == 200 and r_on.json()["auto_trade"] is True

    # 5. rank_one_click 非法入参返回结构化 422 而非 500
    for bad_payload in (
        {"symbol": ""},
        {"symbol": "BTCUSDT", "margin": "abc"},
        {"symbol": "BTCUSDT", "leverage": 2.5},
        {"symbol": "BTCUSDT", "sl": -10},
        {"symbol": "BTCUSDT", "side": "INVALID"},
    ):
        resp = client.post("/api/rank_one_click", json=bad_payload)
        assert resp.status_code == 422, f"payload={bad_payload} got {resp.status_code}"
    fake_trader.rank_one_click_open.assert_not_called()


@pytest.mark.anyio
async def test_emergency_stop_winds_down_grids_and_cancels_all_opening_order_types():
    cancel_calls = []
    persisted = []

    async def _cancel_order(symbol, order_id=None, client_order_id=None):
        cancel_calls.append((symbol, order_id))
        return {"status": "CANCELED"}

    fake_client = SimpleNamespace(
        get_open_orders=AsyncMock(return_value=[
            # 普通限价开仓单 -> 必须撤
            {"symbol": "BTCUSDT", "orderId": 101, "type": "LIMIT", "side": "BUY", "positionSide": "LONG", "reduceOnly": False},
            # 条件开仓单（非 LIMIT） -> 也必须撤
            {"symbol": "ETHUSDT", "orderId": 102, "type": "STOP", "side": "SELL", "positionSide": "SHORT", "reduceOnly": False},
            # 现有仓位止损保护单（closePosition=True） -> 保留保护仓位
            {"symbol": "BTCUSDT", "orderId": 103, "type": "STOP_MARKET", "side": "SELL", "positionSide": "LONG", "closePosition": True},
        ]),
        cancel_order=_cancel_order,
        get_positions=AsyncMock(return_value=[]),
    )
    state = SimpleNamespace(
        auto_trade=True,
        risk=RiskManager(),
        client=fake_client,
        grid_state={"BTCUSDT": {"winding_down": False, "rungs": []}},
        _persist_position_state=lambda: persisted.append(True),
        _record_execution_event=lambda *a, **kw: None,
    )

    res = await Trader.emergency_stop_all(state, flatten_positions=False, reason="test kill")
    assert res["ok"] is True
    assert state.auto_trade is False
    assert state.risk.emergency_stopped is True
    assert state.grid_state["BTCUSDT"]["winding_down"] is True
    assert persisted == [True]
    assert cancel_calls == [("BTCUSDT", 101), ("ETHUSDT", 102)]
