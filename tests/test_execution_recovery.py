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
