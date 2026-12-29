from unittest.mock import AsyncMock

import pytest

from binance_client import BinanceFuturesClient
from risk_manager import RiskManager


@pytest.mark.anyio
@pytest.mark.parametrize("live,paper", [(False, True), (False, False), (True, True)])
async def test_account_settings_never_mutate_exchange_in_simulation(live, paper):
    client = BinanceFuturesClient({
        "api_key": "", "api_secret": "",
        "live_trading_enabled": live, "paper_trading": paper,
    })
    client._request = AsyncMock(side_effect=AssertionError("unexpected exchange request"))

    assert (await client.set_leverage("BTCUSDT", 3))["simulated"] is True
    assert (await client.set_margin_type("BTCUSDT"))["simulated"] is True
    client._request.assert_not_awaited()


def test_risk_config_reload_preserves_runtime_guards():
    risk = RiskManager()
    risk.trigger_emergency_stop("manual")
    risk.trip_circuit_breaker("network")
    risk._daily_realized_pnl = -42.0
    risk._daily_reference_balance = 1000.0
    risk.last_reconciliation_time = 50.0
    original_day = risk._day_start

    risk.apply_config({"max_positions": 2})

    assert risk.max_positions == 2
    assert risk.emergency_stopped and risk.emergency_reason == "manual"
    assert risk.circuit_breaker_active and risk.circuit_breaker_reason == "network"
    assert risk._daily_realized_pnl == -42.0
    assert risk._daily_reference_balance == 1000.0
    assert risk._day_start == original_day
    assert risk.last_reconciliation_time == 50.0


@pytest.mark.parametrize("field,value", [
    ("price", float("nan")), ("quantity", float("inf")), ("quantity", -1),
    ("balance", float("nan")), ("requested_leverage", 0),
    ("data_last_updated_ts", None), ("data_last_updated_ts", float("nan")),
])
def test_hard_gate_rejects_bad_inputs_even_when_forced(field, value):
    import time
    args = dict(symbol="BTCUSDT", side="LONG", price=100, quantity=0.1,
                requested_leverage=3, balance=1000, open_positions=[],
                is_force=True, data_last_updated_ts=time.time())
    args[field] = value
    allowed, _, reason, _ = RiskManager().check_execution_risk_gate(**args)
    assert not allowed and reason


@pytest.mark.parametrize("value", [0, -1, None, float("nan"), float("inf")])
def test_invalid_entry_price_blocks_sizing_and_trips_stop_monitor(value):
    from position_sizer import PositionSizer

    risk = RiskManager()
    action, reason = risk.check_sl_tp(value, 100, "LONG")
    assert not action and reason and risk.circuit_breaker_active
    plan = PositionSizer().calculate_plan(balance=1000, entry_price=value, side="LONG")
    assert not plan["allowed"] and plan["qty"] == 0


def test_mode_switch_synchronizes_client_only_after_persistence(monkeypatch):
    from types import SimpleNamespace

    import config
    from trader import Trader

    client = SimpleNamespace(live_trading_enabled=True, paper_trading=False)
    state = SimpleNamespace(trading_mode="LIVE", live_trading_enabled=True,
                            paper_trading=False, auto_trade=True, client=client)
    monkeypatch.setattr(config, "load_config", lambda: {})

    def failed_save(cfg):
        raise OSError("synthetic persistence error")

    monkeypatch.setattr(config, "save_normalized_config", failed_save)
    with pytest.raises(OSError):
        Trader.set_trading_mode(state, "READONLY")
    assert state.trading_mode == "LIVE" and client.live_trading_enabled

    monkeypatch.setattr(config, "save_normalized_config", lambda cfg: None)
    assert Trader.set_trading_mode(state, "READONLY")["ok"]
    assert not state.auto_trade and not client.live_trading_enabled and client.paper_trading
    assert client.cfg["trading_mode"] == "READONLY"


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf")])
def test_strategy_rejects_nonpositive_or_nonfinite_prices(bad):
    import numpy as np
    from strategy import StrategyEngine

    closes = np.full(60, 100.0)
    closes[-1] = bad
    result = StrategyEngine({}).evaluate(closes)
    assert result["signal"] == 0 and result["indicators"] == {}


def test_ws_nested_metrics_are_strict_json():
    import json
    import numpy as np
    from src.api.ws import _sanitize_json

    payload = {"rows": [float("nan"), np.array([1.0, float("inf")])]}
    assert json.loads(json.dumps(_sanitize_json(payload), allow_nan=False)) == {"rows": [None, [1.0, None]]}


@pytest.mark.anyio
async def test_partial_close_preserves_protective_orders(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    import trader

    client = SimpleNamespace(
        normalize_quantity=AsyncMock(return_value=1.0),
        market_close_long=AsyncMock(return_value={"orderId": 1, "status": "FILLED", "executedQty": "1", "avgPrice": "110"}),
        get_positions=AsyncMock(return_value=[{"symbol": "BTCUSDT", "positionAmt": "2"}]),
        get_open_orders=AsyncMock(),
        cancel_all_orders=AsyncMock(),
    )
    state = SimpleNamespace(
        client=client, positions_cache={}, latest_klines={}, trades_log=[], risk=RiskManager(),
        _order_execution=trader.Trader._order_execution, _record_close_cooldown=Mock(),
        _record_execution_event=Mock(),
    )
    monkeypatch.setattr(trader.journal, "record_close", Mock())
    result = await trader.Trader._close_pos(state, "BTCUSDT", "LONG", 1.0, "tp1", 100.0, 110.0)
    assert result["ok"] and result["executed_qty"] == 1
    client.get_open_orders.assert_not_awaited()
    client.cancel_all_orders.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("status", [418, 429])
async def test_rate_limit_cooldown_rejects_followup_before_network(status):
    from unittest.mock import MagicMock
    from binance_client import BinanceAPIError

    client = BinanceFuturesClient({"api_key": "", "api_secret": ""})
    response = MagicMock(status=status, headers={"Retry-After": "5"})
    response.json = AsyncMock(return_value={"code": -1003})
    session = MagicMock()
    session.request.return_value.__aenter__.return_value = response
    client._get_session = AsyncMock(return_value=session)

    with pytest.raises(BinanceAPIError) as first:
        await client._request("GET", "/fixture")
    assert first.value.status == status
    with pytest.raises(BinanceAPIError, match="cooldown"):
        await client._request("GET", "/unrelated-fixture")
    assert session.request.call_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize("method,attempts", [("GET", 3), ("POST", 1)])
@pytest.mark.parametrize("status", [502, 503])
async def test_html_gateway_status_preserved_and_only_reads_retried(monkeypatch, method, attempts, status):
    from unittest.mock import MagicMock
    from binance_client import BinanceAPIError

    client = BinanceFuturesClient({"api_key": "", "api_secret": ""})
    response = MagicMock(status=status)
    response.json = AsyncMock(side_effect=ValueError("not JSON"))
    session = MagicMock()
    session.request.return_value.__aenter__.return_value = response
    client._get_session = AsyncMock(return_value=session)
    monkeypatch.setattr("binance_client.asyncio.sleep", AsyncMock())

    with pytest.raises(BinanceAPIError) as failure:
        await client._request(method, "/fixture")
    assert failure.value.status == status
    assert session.request.call_count == attempts


@pytest.mark.anyio
async def test_maker_unknown_cancel_recovers_racing_fill():
    from decimal import Decimal
    from types import SimpleNamespace
    from trader import Trader

    fill = {"orderId": 5, "status": "FILLED", "executedQty": "1", "avgPrice": "99"}
    client = SimpleNamespace(
        _price_tick=AsyncMock(return_value=Decimal("1")),
        place_limit_order=AsyncMock(return_value={"orderId": 5, "status": "NEW"}),
        cancel_order=AsyncMock(side_effect=RuntimeError("Binance -2011")),
        get_order=AsyncMock(return_value=fill),
        market_open_long=AsyncMock(),
    )
    state = SimpleNamespace(client=client, risk=RiskManager(), _number=Trader._number)
    result = await Trader._open_position_maker_first(
        state, "BTCUSDT", "BUY", "LONG", 1, 100, {"maker_first": True, "limit_wait_sec": 0},
    )
    assert result["executedQty"] == "1" and not result.get("_abandoned")
    assert client.get_order.await_args.kwargs["order_id"] == 5
    assert not state.risk.circuit_breaker_active
    client.market_open_long.assert_not_awaited()


@pytest.mark.anyio
async def test_duplicate_and_old_kline_do_not_trigger_or_replace_closed_history():
    from types import SimpleNamespace
    from trader import Trader

    state = SimpleNamespace(_last_closed_time={}, risk=RiskManager(), latest_klines={},
                            klines_cache={}, _evaluate=AsyncMock())
    frame = dict(symbol="BTCUSDT", open_time=2, is_closed=True, close=100, high=101, low=99, volume=5)
    await Trader._on_kline(state, frame)
    await Trader._on_kline(state, {**frame, "close": 90})
    await Trader._on_kline(state, {**frame, "open_time": 1})
    await Trader._on_kline(state, {**frame, "open_time": 3, "is_closed": False, "close": 105})
    state._evaluate.assert_awaited_once_with("BTCUSDT")
    assert state.klines_cache["BTCUSDT"]["closes"] == [100]
    assert state.latest_klines["BTCUSDT"]["close"] == 105
