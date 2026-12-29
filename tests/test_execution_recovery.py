import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from binance_client import BinanceFuturesClient
from risk_manager import RiskManager
from trader import Trader, _exclusive_execution


@pytest.mark.anyio
async def test_cross_entry_and_close_reject_overlapping_symbol_intent():
    entered, release = asyncio.Event(), asyncio.Event()

    class Orders:
        @_exclusive_execution(entry=True)
        async def signal(self, symbol):
            entered.set()
            await release.wait()
            return {"ok": True}

        @_exclusive_execution(entry=True)
        async def manual(self, symbol):
            return {"ok": True}

        @_exclusive_execution(entry=False)
        async def close(self, symbol):
            return {"ok": True}

    orders = Orders()
    first = asyncio.create_task(orders.signal("BTCUSDT"))
    await entered.wait()
    try:
        assert not (await orders.manual(" btc/usdt "))["ok"]
        assert not (await orders.close("BTCUSDT"))["ok"]
        assert (await orders.close("ETHUSDT"))["ok"]
    finally:
        release.set()
        assert (await first)["ok"]
    assert (await orders.manual("BTCUSDT"))["ok"]


@pytest.mark.anyio
@pytest.mark.parametrize("lookup_succeeds", [True, False])
async def test_ambiguous_market_write_reconciles_by_id_without_post_replay(lookup_succeeds):
    client = BinanceFuturesClient({
        "api_key": "", "api_secret": "", "live_trading_enabled": True, "paper_trading": False,
    })
    client.normalize_quantity = AsyncMock(return_value=1.0)
    client._request = AsyncMock(side_effect=TimeoutError)
    client.get_order = AsyncMock(
        return_value={"orderId": 50, "status": "FILLED", "executedQty": "1"},
        side_effect=None if lookup_succeeds else LookupError("synthetic unknown order"),
    )
    if lookup_succeeds:
        assert (await client.place_order("BTCUSDT", "BUY", quantity=1))["orderId"] == 50
    else:
        with pytest.raises(LookupError):
            await client.place_order("BTCUSDT", "BUY", quantity=1)
        with pytest.raises(RuntimeError, match="requires reconciliation"):
            await client.place_order("BTCUSDT", "BUY", quantity=1)
    client._request.assert_awaited_once()
    params = client._request.await_args.args[2]
    client.get_order.assert_awaited_once_with("BTCUSDT", client_order_id=params["newClientOrderId"])


@pytest.mark.anyio
async def test_restart_restores_matching_short_term_and_grid_state(tmp_path):
    target = tmp_path / "state.json"
    risk = RiskManager()
    original = SimpleNamespace(
        _position_state_file=lambda: target, risk=risk,
        tp_state={"BTCUSDT": {"side": "LONG", "entry_price": 100, "tp1": True}},
        grid_state={"ETHUSDT": {"rungs": [{"buy_phase": "entry", "buy_id": "17",
                                         "sell_phase": "exit", "sell_id": "18"}]}},
    )
    Trader._persist_position_state(original)
    assert target.exists() and not risk.circuit_breaker_active
    recovered = SimpleNamespace(
        _position_state_file=lambda: target, risk=RiskManager(), tp_state={}, grid_state={},
        client=SimpleNamespace(get_open_orders=AsyncMock(return_value=[{"orderId": 17}, {"orderId": 18}])),
    )
    await Trader._restore_position_state(recovered, [{"symbol": "BTCUSDT", "side": "LONG", "entry_price": 100}])
    assert recovered.tp_state["BTCUSDT"]["tp1"] is True
    assert recovered.grid_state["ETHUSDT"] == original.grid_state["ETHUSDT"]
    assert recovered._position_state_ready


@pytest.mark.anyio
async def test_corrupt_position_snapshot_fails_closed_without_overwriting(tmp_path):
    target = tmp_path / "state.json"
    target.write_text('{"version":')
    recovered = SimpleNamespace(
        _position_state_file=lambda: target, risk=RiskManager(), tp_state={}, grid_state={},
    )
    await Trader._restore_position_state(recovered, [])
    assert recovered.risk.circuit_breaker_active
    assert target.read_text() == '{"version":'
    assert recovered.tp_state == recovered.grid_state == {}


@pytest.mark.anyio
async def test_s21_api_intent_replays_cached_result_and_rejects_conflicts(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from src.api import order_intents

    monkeypatch.setattr(order_intents, "ORDER_INTENT_DB", tmp_path / "intents.db")
    key = "fixture-order-intent-1"
    payload = {"symbol": "BTCUSDT", "quantity": 1}
    entered, release = asyncio.Event(), asyncio.Event()

    async def place():
        entered.set()
        await release.wait()
        return {"ok": True, "orderId": 45}

    execute = AsyncMock(side_effect=place)
    task = asyncio.create_task(order_intents.execute_order_intent("chart", key, payload, execute))
    await entered.wait()
    try:
        with pytest.raises(HTTPException) as pending:
            await order_intents.execute_order_intent("chart", key, payload, execute)
        assert pending.value.status_code == 409
    finally:
        release.set()
        result = await task
    assert await order_intents.execute_order_intent("chart", key, payload, execute) == result
    with pytest.raises(HTTPException) as conflict:
        await order_intents.execute_order_intent("chart", key, {**payload, "quantity": 2}, execute)
    assert conflict.value.status_code == 409
    execute.assert_awaited_once()


@pytest.mark.anyio
async def test_s24_restart_recovers_grid_fill_from_own_terminal_order(tmp_path):
    target = tmp_path / "position-state.json"
    before = SimpleNamespace(
        _position_state_file=lambda: target, risk=RiskManager(), tp_state={},
        grid_state={"BTCUSDT": {"center": 100, "spacing": 2, "atr": 1, "lev": 3,
                               "round_trips": 0, "grid_pnl": 0, "winding_down": False,
                               "rungs": [{"buy_phase": "entry", "buy_id": "17", "buy_price": 98,
                                          "long_qty": 2, "sell_phase": "done", "sell_id": None}]}},
    )
    assert Trader._persist_position_state(before)
    client = SimpleNamespace(
        get_open_orders=AsyncMock(return_value=[]),
        get_order=AsyncMock(return_value={"orderId": 17, "clientOrderId": "gridbot-recovery",
                                          "status": "FILLED", "executedQty": "1"}),
        get_positions=AsyncMock(return_value=[{"symbol": "BTCUSDT", "positionSide": "LONG", "positionAmt": "1"}]),
        get_ticker=AsyncMock(return_value={"lastPrice": "100"}),
        place_limit_order=AsyncMock(return_value={"orderId": 18, "status": "NEW"}),
    )
    recovered = Trader.__new__(Trader)
    recovered.client, recovered.risk, recovered._position_state_file = client, RiskManager(), lambda: target
    recovered.tp_state, recovered.grid_state, recovered._grid_cfg = {}, {}, lambda: {}
    await recovered._restore_position_state([{"symbol": "BTCUSDT", "side": "LONG", "entry_price": 98}])
    assert recovered._position_state_ready
    await recovered._grid_manage()
    args = client.place_limit_order.await_args.args
    assert args[:5] == ("BTCUSDT", "SELL", "LONG", 1, 100)
    assert recovered.grid_state["BTCUSDT"]["rungs"][0]["buy_id"] == "18"


@pytest.mark.anyio
async def test_order_transport_rechecks_emergency_after_settings_and_leaves_exits_allowed():
    from unittest.mock import MagicMock

    client = BinanceFuturesClient({
        "api_key": "", "api_secret": "", "live_trading_enabled": True, "paper_trading": False,
    })
    client.normalize_quantity = AsyncMock(return_value=1.0)
    client._allow_entry_now = lambda: False
    session = MagicMock()
    response = MagicMock(status=200)
    response.json = AsyncMock(return_value={"orderId": 19, "status": "FILLED"})
    session.request.return_value.__aenter__.return_value = response
    client._get_session = AsyncMock(return_value=session)
    with pytest.raises(RuntimeError, match="current risk state"):
        await client.place_order("BTCUSDT", "BUY", quantity=1)
    session.request.assert_not_called()
    assert (await client.place_order("BTCUSDT", "SELL", quantity=1, reduce_only=True))["orderId"] == 19
    session.request.assert_called_once()


def test_live_restart_recovers_uncertain_writes_without_claiming_manual_inventory(tmp_path):
    target = tmp_path / "position_management.json"
    target.write_text('{"version":1,"tp":{"BTCUSDT":{"side":"LONG"}},"grid":{}}')
    target.with_name("live_order_intents.json").write_text('{"BTCUSDT":"fixture-order"}')
    recovered = Trader.__new__(Trader)
    recovered._position_state_file = lambda: target
    recovered.client, recovered.risk = SimpleNamespace(), RiskManager()
    recovered.tp_state, recovered.grid_state = {}, {}
    recovered._restore_live_intents()
    assert recovered.tp_state == recovered.grid_state == {}
    assert recovered.client._unresolved_order_intents == {"BTCUSDT": "fixture-order"}
    assert recovered.risk.circuit_breaker_active
