"""Offline tests: the only simulated fills are explicit test doubles."""
import asyncio
import json
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from trader import Trader
from src.api import routes_trading
from src.core.position_boundary import PositionBoundary, boundary


def pos(symbol="SOLUSDT", qty="0.4", updated=1234):
    return dict(symbol=symbol, positionAmt=qty, entryPrice="100", updateTime=updated,
                markPrice="100", unRealizedProfit="0", leverage="2")


def fill(qty="0.4"):
    return dict(orderId=123, status="FILLED", executedQty=qty, avgPrice="100")


def live_mode(t):
    t.trading_mode = "LIVE"
    t.live_trading_enabled = t.client.live_trading_enabled = True
    t.paper_trading = t.client.paper_trading = False
    t.auto_trade = True


@pytest.fixture
def trader(monkeypatch):
    monkeypatch.setenv("AETHER_AI_SYMBOLS", "solusdt,*, USDT, SOLUSDT")
    cfg = json.loads(Path("config.example.json").read_text(encoding="utf-8"))
    with patch("trader.load_config", return_value=cfg):
        t = Trader()
    t.trading_mode = "PAPER"
    t.live_trading_enabled = t.client.live_trading_enabled = False
    t.paper_trading = t.client.paper_trading = True
    c = t.client
    c._request = AsyncMock(side_effect=AssertionError("offline"))
    c.get_ticker = AsyncMock(return_value={"symbol":"ETHUSDT", "lastPrice":"100", "closeTime":int(time.time()*1000)})
    c.get_account = AsyncMock(return_value={"totalWalletBalance":"1000", "availableBalance":"1000"})
    c.get_positions = AsyncMock(return_value=[])
    c._quantity_rule = AsyncMock(return_value=tuple(map(Decimal, (".01",".01","100","5"))))
    c._price_tick = AsyncMock(return_value=Decimal(".01"))
    c.clamp_leverage = AsyncMock(return_value=(2,20))
    c.get_open_orders = AsyncMock(return_value=[])
    c.get_open_algo_orders = AsyncMock(return_value=[])
    c.cancel_all_orders = AsyncMock()
    c.cancel_algo_order = AsyncMock()
    t._prepare_new_position = AsyncMock(return_value=(2,20))
    monkeypatch.setattr("trader.journal.record_open", Mock())
    monkeypatch.setattr("trader.journal.record_close", Mock())
    monkeypatch.setattr(routes_trading, "get_trader", lambda:t)
    yield t
    c._request.assert_not_awaited()
    c.cancel_all_orders.assert_not_awaited()


@pytest.fixture
def api(trader):
    app = FastAPI()
    app.include_router(routes_trading.router)
    return TestClient(app)


def ticket(**values):
    return dict(dict(symbol="ETHUSDT", side="LONG", margin=20, leverage=2, mode="PAPER"), **values)


def test_paper_preview_confirm_is_single_use_and_has_no_account_dependency(trader, api):
    p = api.post("/api/manual/preview", json=ticket(margin=20.49)).json()
    assert p["ok"] and p["qty"] == .4 and p["margin"] == 20 and p["margin_mode"] == "CROSSED"
    assert p["sl"] is None and p["tp"] is None
    assert not trader.trades_log
    result = api.post("/api/manual/confirm", json={"ticket":p["ticket"]}).json()
    assert result["ok"] and result["paper"] and result["owner"] == "MANUAL"
    assert not result["protection_requested"] and not result["protection_confirmed"] and not trader.tp_state
    assert not api.post("/api/manual/confirm", json={"ticket":p["ticket"]}).json()["ok"]
    assert len(trader.trades_log) == 1
    trader.client.get_positions.assert_not_awaited()
    trader.client.get_account.assert_not_awaited()
    trader.client.clamp_leverage.assert_not_awaited()


def test_preview_floor_and_abort_on_invalid_or_changed_inputs(trader, api):
    assert api.post("/api/manual/preview", json=ticket(margin=1)).json()["minimum_margin"] == 2.5
    assert not api.post("/api/manual/preview", json=ticket(side="SHORT", tp=110)).json()["ok"]
    assert api.post("/api/manual/preview", json=ticket(leverage=126)).status_code == 422
    assert api.post("/api/manual/preview", json=ticket(leverage=25)).json()["ok"]
    p = api.post("/api/manual/preview", json=ticket(side="SHORT", sl=102, tp=96)).json()
    assert p["sl"] == 102 and p["tp"] == 96
    # 1.0% 偏离在 1.5% 容忍范围内且未触及 SL/TP，应允许通过；超 1.5%（如 102.5）拒绝
    trader.client.get_ticker.return_value["lastPrice"] = "102.5"
    assert not api.post("/api/manual/confirm", json={"ticket":p["ticket"]}).json()["ok"]
    trader.client.get_ticker.return_value["lastPrice"] = "100"
    p = api.post("/api/manual/preview", json=ticket()).json()
    live_mode(trader)
    assert not api.post("/api/manual/confirm", json={"ticket":p["ticket"]}).json()["ok"]
    assert not api.post("/api/manual/preview", json=ticket(mode="LIVE",symbol="SOLUSDT")).json()["ok"]
    trader.client.get_ticker.return_value["closeTime"] = 0
    assert not api.post("/api/manual/preview", json=ticket(mode="LIVE")).json()["ok"]
    assert not trader.trades_log


def test_fake_live_manual_ticket_only_attaches_its_own_protection(trader, api):
    t, c, g = trader, trader.client, boundary(trader)
    live_mode(t)
    c.market_open_long = AsyncMock(return_value=fill())
    c.place_protective_stop = AsyncMock(side_effect=[{"algoId":i,"algoStatus":"NEW"} for i in (1,2)])
    p = api.post("/api/manual/preview", json=ticket(mode="LIVE", sl=98, tp=104)).json()
    assert p["ok"]
    c.market_open_long.assert_not_awaited()
    result = api.post("/api/manual/confirm", json={"ticket":p["ticket"]}).json()
    assert result["protection_requested"] and result["protection_confirmed"] and result["owner"] == "MANUAL"
    assert not g.owned and not g.protection and not t.tp_state
    assert g.manual_protection[("ETHUSDT","LONG")] == {"1","2"}
    assert c.place_protective_stop.await_args.kwargs["close_position"] is True
    assert c.place_protective_stop.await_args.kwargs["quantity"] is None
    c.market_open_long.assert_awaited_once()
    c.get_positions.return_value = [pos("ETHUSDT")]
    assert asyncio.run(t.run_reconciliation_now())["discrepancies"] == []
    asyncio.run(t.emergency_stop_all())
    c.cancel_algo_order.assert_not_awaited()


def test_manual_live_allows_no_sltp_add_on_existing_and_crossed_margin(trader, api):
    t, c = trader, trader.client
    live_mode(t)
    c.get_positions.return_value = [pos("ETHUSDT", qty="0.4")]
    c.market_open_long = AsyncMock(return_value=fill())
    c.place_protective_stop = AsyncMock()
    p = api.post("/api/manual/preview", json=ticket(mode="LIVE", margin_mode="CROSSED")).json()
    assert p["ok"] and p["margin_mode"] == "CROSSED" and p["sl"] is None and p["tp"] is None
    # 1% 滑点在 1.5% 容忍范围内应允许成交
    c.get_ticker.return_value["lastPrice"] = "101"
    result = api.post("/api/manual/confirm", json={"ticket": p["ticket"]}).json()
    assert result["ok"] and result["owner"] == "MANUAL" and result["margin_mode"] == "CROSSED"
    assert result["protection_requested"] is False and result["protection_confirmed"] is False
    c.market_open_long.assert_awaited_once()
    c.place_protective_stop.assert_not_awaited()
    # 验证向 _prepare_new_position 传递了全仓与已有仓位标记
    prep_kwargs = t._prepare_new_position.await_args.kwargs
    assert prep_kwargs.get("margin_mode") == "CROSSED"
    assert prep_kwargs.get("has_open_position") is True


def test_prepare_new_position_ignores_existing_position_margin_error(trader):
    t, c = trader, trader.client
    live_mode(t)
    del t._prepare_new_position  # 使用真实的 _prepare_new_position
    c.set_margin_type = AsyncMock(side_effect=RuntimeError("Binance API error: -4048 Margin type cannot be changed if there exists position"))
    c.set_leverage = AsyncMock(return_value={"leverage": 10})
    c.clamp_leverage = AsyncMock(return_value=(10, 50))
    eff, max_lev = asyncio.run(t._prepare_new_position("ETHUSDT", 10, margin_mode="CROSSED"))
    assert (eff, max_lev) == (10, 50)
    c.set_margin_type.assert_awaited_once_with("ETHUSDT", "CROSSED")
    c.set_leverage.assert_awaited_once_with("ETHUSDT", 10)


def test_default_no_real_auto_trade_and_no_takeover_after_restart(trader, api, monkeypatch):
    live_mode(trader)
    monkeypatch.delenv("AETHER_AI_SYMBOLS")
    trader.position_boundary = PositionBoundary()
    trader.auto_trade = False
    assert api.post("/api/auto_trade", json={"enabled":True}).json()["error"]
    assert not trader.auto_trade
    trader.client.get_positions.return_value = [pos()]
    trader.tp_state["SOLUSDT"] = {"side":"LONG","orig_qty":.4}
    trader.client.market_close_long = AsyncMock()
    assert not asyncio.run(trader._close_pos("SOLUSDT","LONG",.4,"take profit"))["ok"]
    trader.client.market_close_long.assert_not_awaited()


@pytest.mark.parametrize("conflict", ["position", "opposite", "limit", "algo", "offline", "missing"])
def test_ai_refuses_existing_exposure_even_from_approval(trader, conflict):
    t, c = trader, trader.client
    live_mode(t)
    assert boundary(t).allowed == {"SOLUSDT"}
    if conflict in ("position","opposite"):
        c.get_positions.return_value = [pos(qty=".4" if conflict=="position" else "-.4")]
    elif conflict == "limit":
        c.get_open_orders.return_value = [{"orderId":201}]
    elif conflict == "algo":
        c.get_open_algo_orders.return_value = [{"algoId":202}]
    elif conflict == "offline":
        c.get_open_algo_orders.side_effect = ValueError("offline")
    else:
        c.get_positions.return_value = None
    c.market_open_long = AsyncMock()
    ctx = dict(from_approval=True,custom_margin=20,custom_notional=40,custom_leverage=2)
    result = asyncio.run(t._execute_signal("SOLUSDT",1,100,force=True,candidate_context=ctx))
    assert result["error"]
    t._prepare_new_position.assert_not_awaited()
    c.market_open_long.assert_not_awaited()


def test_owned_ai_fill_then_unknown_orders_or_changed_position_stop_writes(trader):
    t, c, g = trader, trader.client, boundary(trader)
    live_mode(t)
    async def submitted(symbol, qty):
        assert symbol == "SOLUSDT" and qty == .4
        c.get_positions.return_value = [pos(), pos("BTCUSDT")]
        return fill()
    c.market_open_long = AsyncMock(side_effect=submitted)
    c.market_close_long = AsyncMock(return_value=fill())
    c.place_protective_stop = AsyncMock(side_effect=[{"algoId":i,"algoStatus":"NEW"} for i in (4,5)])
    ctx = dict(from_approval=True,custom_margin=20,custom_notional=40,custom_leverage=2)
    result = asyncio.run(t._execute_signal("SOLUSDT",1,100,force=True,candidate_context=ctx))
    assert result.get("owner") == "AI" and result["protection_confirmed"]
    assert g.matches(pos()) and not g.matches(pos("BTCUSDT"))
    c.get_open_algo_orders.return_value = [{"algoId":4},{"algoId":5},{"algoId":9}]
    assert not asyncio.run(t._close_pos("SOLUSDT","LONG",.4,"exit"))["ok"]
    assert not g.owned
    assert not asyncio.run(t._place_protective_orders("SOLUSDT","LONG",98,104))
    c.get_open_algo_orders.return_value = [{"algoId":4},{"algoId":5}]
    c.get_positions.return_value = [pos(updated=1235)]
    with pytest.raises(ValueError):
        asyncio.run(t._managed_add("SOLUSDT","LONG",.1))
    assert not g.owned
    assert not asyncio.run(t._close_pos("SOLUSDT","LONG",.4,"exit"))["ok"]
    asyncio.run(t.emergency_stop_all())
    c.market_open_long.assert_awaited_once()
    c.market_close_long.assert_not_awaited()
    c.cancel_algo_order.assert_not_awaited()
    assert c.place_protective_stop.await_count == 2


@pytest.mark.parametrize("changes", [{"updateTime":9999}, {"entryPrice":"101"}, {"positionAmt":"-.4"}])
def test_external_change_revokes_management_even_with_same_absolute_qty(trader, changes):
    t, c, g = trader, trader.client, boundary(trader)
    live_mode(t)
    c.get_positions.return_value = [pos()]
    assert asyncio.run(g.remember(c,"SOLUSDT","LONG",.4))
    c.get_positions.return_value = [{**pos(), **changes}]
    c.market_open_long = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(t._managed_add("SOLUSDT","LONG",.1))
    c.market_open_long.assert_not_awaited()
    assert not g.owned


def test_same_symbol_and_mode_switch_are_locked_during_submission(trader):
    t = trader
    t.last_market_data_ts = __import__("time").time()
    live_mode(t)
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        async def delayed(*args):
            entered.set()
            await release.wait()
            return fill()
        t.client.market_open_long = AsyncMock(side_effect=delayed)
        t.client.place_protective_stop = AsyncMock(return_value={"algoId":4,"algoStatus":"NEW"})
        ctx = dict(verified_quote_ts=__import__("time").time(), confirmed_qty=.4, custom_leverage=2, custom_margin=20, custom_notional=40,
                   custom_sl=98, custom_tp=104)
        first = asyncio.create_task(t._execute_signal("ETHUSDT", 1, 100, candidate_context=ctx, force=True))
        await asyncio.wait_for(entered.wait(),timeout=2)
        assert not t.set_trading_mode("PAPER")["ok"]
        assert not (await t._execute_signal("eth/usdt",1,100,candidate_context=ctx,force=True))["ok"]
        release.set()
        assert (await first)["ok"]
        t.client.market_open_long.assert_awaited_once()
    asyncio.run(run())


def test_manual_protection_failure_preserves_receipt_and_never_claims_position(trader,api,monkeypatch):
    t, c = trader, trader.client
    live_mode(t)
    c.market_open_long = AsyncMock(return_value=fill())
    c.place_protective_stop = AsyncMock(side_effect=[{"algoId":11,"algoStatus":"NEW"}, RuntimeError("lost")])
    monkeypatch.setattr("trader.journal.record_open", Mock(side_effect=OSError("write failed")))
    p = api.post("/api/manual/preview", json=ticket(mode="LIVE", sl=98, tp=104)).json()
    result = api.post("/api/manual/confirm", json={"ticket":p["ticket"]}).json()
    assert result["ok"] and result["protection_requested"] and not result["protection_confirmed"] and result["order_id"] == 123
    assert not boundary(t).owned and not t.tp_state
    c.market_open_long.assert_awaited_once()
    c.cancel_algo_order.assert_not_awaited()


def test_one_way_limit_and_exact_step_rounding(trader):
    t, c = trader, trader.client
    live_mode(t)
    assert c._floor_qty(.29,2) == .29
    with patch.object(c, "_request", AsyncMock(return_value={"orderId":7})) as request:
        asyncio.run(c.place_limit_order("ETHUSDT","BUY",None,.29,100))
    params = request.await_args.args[2]
    assert "positionSide" not in params and params["quantity"] == .29


def test_emergency_only_flattens_exact_verified_fill_and_own_ids(trader):
    t, c, g = trader, trader.client, boundary(trader)
    live_mode(t)
    c.get_positions.return_value = [pos(), pos("ETHUSDT")]
    assert asyncio.run(g.remember(c,"SOLUSDT","LONG",.4))
    c.market_close_long = AsyncMock(return_value=fill())
    g.protection["SOLUSDT"] = {"88"}
    g.manual_protection["ETHUSDT","LONG"] = {"89"}
    c.get_open_algo_orders.return_value = [{"algoId":88}]
    result = asyncio.run(t.emergency_stop_all())
    assert result["flatten_results"] == {"SOLUSDT":"CLOSED"}
    c.market_close_long.assert_awaited_once_with("SOLUSDT",.4)
    c.cancel_algo_order.assert_awaited_once_with("SOLUSDT","88")
    assert not g.owned and not t.auto_trade


def test_no_stale_position_reset_on_error(trader):
    trader.client.get_positions.return_value = [pos()]
    good = asyncio.run(trader._refresh_positions())
    trader.client.get_positions.side_effect = ValueError("offline")
    assert asyncio.run(trader._refresh_positions()) == good and trader.positions_stale
    assert trader.position_symbols == ["SOLUSDT"]


@pytest.mark.parametrize("hedge",[True,False])
def test_quantity_scoped_protection_no_close_all(trader,hedge):
    live_mode(trader)
    c = trader.client
    c.hedge_mode = hedge
    with patch.object(c, "_request", AsyncMock(return_value={"algoId":1})) as request:
        asyncio.run(c.place_protective_stop("SOLUSDT","LONG","STOP_MARKET",98,"SELL",quantity=.4))
    method, path, params = request.await_args.args
    assert (method,path) == ("POST","/fapi/v1/algoOrder") and "closePosition" not in params
    assert params["quantity"] == "0.4"
    if hedge:
        assert params["positionSide"] == "LONG" and "reduceOnly" not in params
    else:
        assert params["reduceOnly"] == "true" and "positionSide" not in params


def test_algo_cancel_requires_receipt_for_the_exact_id(trader):
    live_mode(trader)
    c = trader.client
    del c.cancel_algo_order  # use the real client method with a mocked HTTP transport
    with patch.object(c, "_request", AsyncMock(return_value={"algoId":88, "code":"200"})) as request:
        asyncio.run(c.cancel_algo_order("SOLUSDT","88"))
        request.assert_awaited_once_with("DELETE","/fapi/v1/algoOrder",{"algoId":"88"},signed=True)
        with pytest.raises(ValueError):
            asyncio.run(c.cancel_algo_order("SOLUSDT","89"))
