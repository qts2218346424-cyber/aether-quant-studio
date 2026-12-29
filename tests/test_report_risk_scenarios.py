"""Report scenario regressions not covered by the execution-specific suite."""

import asyncio
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from binance_client import BinanceAPIError, BinanceFuturesClient
from risk_manager import RiskManager
from strategy import StrategyEngine
from trader import Trader


def client_fixture(**settings):
    return BinanceFuturesClient({"api_key": "", "api_secret": "", **settings})


@pytest.mark.anyio
@pytest.mark.parametrize("error", [TimeoutError, ConnectionResetError], ids=["S01-timeout", "S02-reset"])
async def test_transport_read_retry_only(monkeypatch, error):
    client = client_fixture()
    response = MagicMock(status=200)
    response.json = AsyncMock(return_value={"ok": True})
    session = MagicMock()
    retry = MagicMock()
    retry.__aenter__.return_value = response
    session.request.side_effect = [error(), retry]
    client._get_session = AsyncMock(return_value=session)
    monkeypatch.setattr("binance_client.asyncio.sleep", AsyncMock())
    assert await client._request("GET", "/fixture") == {"ok": True}
    assert session.request.call_count == 2


@pytest.mark.anyio
async def test_s06_timestamp_retries_once_with_new_signature():
    client = client_fixture()
    first, second = MagicMock(status=400), MagicMock(status=200)
    first.json = AsyncMock(return_value={"code": -1021})
    second.json = AsyncMock(return_value={"balance": 10})
    contexts = [MagicMock(), MagicMock()]
    contexts[0].__aenter__.return_value = first
    contexts[1].__aenter__.return_value = second
    session = MagicMock()
    session.request.side_effect = contexts
    client._get_session = AsyncMock(return_value=session)
    async def sync():
        client.time_offset = 5000
    client.sync_time = AsyncMock(side_effect=sync)
    assert await client._request("GET", "/fixture", signed=True) == {"balance": 10}
    client.sync_time.assert_awaited_once()
    params1, params2 = (call.kwargs["params"] for call in session.request.call_args_list)
    assert params2["timestamp"] - params1["timestamp"] >= 5000
    assert params2["signature"] != params1["signature"]


@pytest.mark.parametrize("side,opened,high,low", [("LONG", 80, 103, 40), ("SHORT", 120, 180, 97)])
def test_s08_s20_gap_through_hard_stop_uses_open_and_adverse_impact(side, opened, high, low):
    from backtest import ExitParams, PositionSim, simulate_trade

    pos = PositionSim(side, 100, 0)
    exits, _, reason = simulate_trade(
        pos, [100, opened], [100, high], [100, low], [1, 30],
        ExitParams(), "5m", opens=[100, opened], stop_impact_pct=0.5,
    )
    assert reason == "hard_stop"
    assert exits[0][1] == pytest.approx(opened * (0.995 if side == "LONG" else 1.005))


def test_s09_zero_volume_and_gap_produces_finite_signal():
    closes = np.array([100.0] * 59 + [150.0])
    result = StrategyEngine({}).evaluate(closes, volumes=np.zeros(60))
    assert np.isfinite(result["score"])
    assert np.isfinite(result["indicators"]["vwap"])


@pytest.mark.parametrize("bars", [0, 20])
def test_s12_insufficient_history_rejects_trade(bars):
    result = StrategyEngine({}).evaluate(np.full(bars, 100.0))
    assert result["signal"] == 0 and result["indicators"] == {}


@pytest.mark.anyio
async def test_s15_precision_rejection_does_not_retry_zero_quantity():
    client = client_fixture(live_trading_enabled=True, paper_trading=False)
    client.normalize_quantity = AsyncMock(return_value=0.005)
    client._request = AsyncMock(side_effect=BinanceAPIError(400, {"code": -1111}))
    with pytest.raises(ValueError, match="rounds down to zero"):
        await client.place_order("BTCUSDT", "BUY", quantity=0.005)
    client._request.assert_awaited_once()


def test_s15_insufficient_margin_sets_symbol_scoped_cooldown():
    trader = Trader.__new__(Trader)
    trader.cfg = {"risk": {"open_fail_cooldown_sec": 15}}
    trader._mark_open_failure("BTCUSDT", "-2019")
    assert trader._open_fail_until["BTCUSDT"] > time.time()
    assert "ETHUSDT" not in trader._open_fail_until


@pytest.mark.anyio
async def test_s19_quantity_floor_and_minimum_notional():
    client = client_fixture()
    client._quantity_rule = AsyncMock(return_value=tuple(map(Decimal, ("0.01", "0.01", "1", "5"))))
    assert await client.validate_market_open_quantity("BTCUSDT", 100, 0.059) == (0.05, 5, 5)
    with pytest.raises(ValueError, match="below the market minimum"):
        await client.validate_market_open_quantity("BTCUSDT", 100, 0.049)


def test_s23_hedge_legs_are_independent_and_network_breaker_recovers_only_when_clean():
    risk = RiskManager()
    rows = [{"symbol": "BTCUSDT", "positionSide": side, "positionAmt": amt}
            for side, amt in (("LONG", "2"), ("SHORT", "-1"))]
    report = risk.reconcile_positions(rows, {"BTCUSDT": {"side": "LONG"}})
    assert report["real_count"] == 2
    assert [(row["type"], row["exchange"]["side"]) for row in report["discrepancies"]] == [
        ("GHOST_POSITION", "SHORT"),
    ]

    trader = SimpleNamespace(risk=risk, tp_state={}, grid_state={"BTCUSDT": {}})
    risk.trip_circuit_breaker("Exchange position snapshot unavailable")
    Trader._reconcile_exchange_positions(trader, rows)
    assert risk.circuit_breaker_active
    Trader._reconcile_exchange_positions(trader, rows)
    assert not risk.circuit_breaker_active
    risk.trip_circuit_breaker("operator lock")
    Trader._reconcile_exchange_positions(trader, rows)
    assert risk.circuit_breaker_active


def test_s24_journal_corruption_preserved_and_failed_atomic_replace_keeps_old_value(tmp_path, monkeypatch):
    from src.core.atomic_json import atomic_write_json
    from trade_journal import TradeJournal

    target = tmp_path / "journal.json"
    atomic_write_json(target, [{"type": "open"}])
    with monkeypatch.context() as ctx:
        ctx.setattr("src.core.atomic_json.os.replace", MagicMock(side_effect=OSError("synthetic crash")))
        with pytest.raises(OSError):
            atomic_write_json(target, [{"type": "close"}])
    assert "open" in target.read_text() and list(tmp_path.iterdir()) == [target]
    target.write_text('{"truncated":')
    journal = TradeJournal()
    monkeypatch.setattr(journal, "_file", lambda date: target)
    with pytest.raises(ValueError, match="Corrupt trade journal"):
        journal.get_day_records("2026-12-29")
    assert target.with_suffix(".corrupt.json").read_bytes() == target.read_bytes()


def test_s25_malformed_orders_and_plan_return_structured_422():
    from app import app
    from starlette.testclient import TestClient

    client = TestClient(app)
    assert client.post("/api/close", json={}).status_code == 422
    bad_plan = client.post("/api/risk/calc_plan", json={"entry_price": "NaN"})
    assert bad_plan.status_code == 422 and "entry_price" in bad_plan.json()["detail"]


def test_s26_execution_diagnostics_use_real_risk_state(monkeypatch):
    from src.api import routes_risk

    risk = RiskManager()
    risk._daily_reference_balance = 100
    risk.record_realized_pnl(-5)
    risk.trigger_emergency_stop("fixture")
    trader = SimpleNamespace(execution_events=[], risk=risk, cfg={}, client=None, symbols=[])
    monkeypatch.setattr(routes_risk, "get_trader", lambda: trader)
    status = asyncio.run(routes_risk.get_execution_events())["engine_status"]
    assert status["daily_loss_pct"] == 5 and status["risk_blocked"] is True


def test_s28_mutating_route_denies_wrong_password_and_cross_site_origin():
    from app import app
    from starlette.testclient import TestClient

    client = TestClient(app)
    assert client.post("/api/close", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/close", json={}, headers={"Origin": "https://different.invalid"}).status_code == 403
    assert client.post("/api/close", json={}).status_code == 422


@pytest.mark.anyio
async def test_s07_ws_heartbeat_and_bounded_reconnect(monkeypatch):
    client = client_fixture()
    session = MagicMock()
    session.ws_connect.side_effect = ConnectionResetError
    client._get_session = AsyncMock(return_value=session)
    sleep = AsyncMock(side_effect=[None, asyncio.CancelledError])
    monkeypatch.setattr("binance_client.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await client.ws_klines(["BTCUSDT"], "5m", AsyncMock())
    assert all(call.kwargs["heartbeat"] == 20 for call in session.ws_connect.call_args_list)
    assert [call.args[0] for call in sleep.await_args_list] == [1, 2]


@pytest.mark.anyio
async def test_s14_recommendation_grid_and_chart_respect_emergency_gate():
    trader = Trader.__new__(Trader)
    trader.client = SimpleNamespace(
        get_account=AsyncMock(return_value={"totalWalletBalance": "1000", "availableBalance": "1000"}),
        get_positions=AsyncMock(return_value=[]),
        get_ticker=AsyncMock(return_value={"lastPrice": "100"}),
        clamp_leverage=AsyncMock(return_value=(3, 20)),
        validate_market_open_quantity=AsyncMock(return_value=(1, 100, 5)),
        _quantity_rule=AsyncMock(return_value=(Decimal("0.01"), Decimal("0.01"), Decimal("100"), Decimal("5"))),
        market_open_long=AsyncMock(),
        place_limit_order=AsyncMock(),
    )
    trader.risk = RiskManager()
    trader.risk.trigger_emergency_stop("fixture")
    trader.last_market_data_ts = time.time()
    trader._trade_symbol_allowed = lambda symbol: True
    trader._liquidity_snapshot = AsyncMock(return_value={"allowed": True})
    trader._record_execution_event = MagicMock()
    trader._prepare_new_position = AsyncMock()
    trader.leverage = 3
    trader.grid_state = {}
    assert "error" in await trader.recommend_buy("BTCUSDT", "LONG", 1)
    assert "error" in await trader.manual_order("BTCUSDT", "BUY", 1)
    with pytest.raises(ValueError):
        await trader.manual_limit_open("BTCUSDT", "BUY", 1, 100)
    await trader._start_grid("BTCUSDT", 100, 1, {})
    trader.client.market_open_long.assert_not_awaited()
    trader.client.place_limit_order.assert_not_awaited()
    trader._prepare_new_position.assert_not_awaited()


@pytest.mark.anyio
async def test_s22_second_close_cannot_run_while_first_is_unconfirmed():
    from trader import _exclusive_execution

    started, release = asyncio.Event(), asyncio.Event()

    class Fixture:
        @_exclusive_execution(entry=False)
        async def exit(self, symbol):
            started.set()
            await release.wait()
            return {"ok": True}

    trader = Fixture()
    task = asyncio.create_task(trader.exit("BTCUSDT"))
    await started.wait()
    try:
        assert not (await trader.exit("BTCUSDT"))["ok"]
    finally:
        release.set()
        assert (await task)["ok"]


def test_s20_funding_debits_feed_daily_loss_without_crediting_funding_windfalls(monkeypatch):
    from trader import journal

    risk = RiskManager()
    monkeypatch.setattr(journal, "get_day_records", lambda: [
        {"type": "close", "pnl": -10, "estimated_commission": 0.25},
        {"type": "funding", "source": "binance", "funding": -1.5},
        {"type": "funding", "source": "binance", "funding": 10},
    ])
    Trader._seed_daily_risk_from_journal(SimpleNamespace(risk=risk))
    assert risk.get_summary()["daily_realized_pnl"] == -11.75


def test_s27_invalid_hot_reload_is_atomic():
    risk = RiskManager({"max_positions": 3})
    risk.trigger_emergency_stop("fixture")
    with pytest.raises(ValueError, match="max_position_notional_multiple"):
        risk.apply_config({"max_positions": 6, "max_position_notional_multiple": "nan"})
    assert risk.max_positions == 3
    assert risk.emergency_stopped


def test_s11_non_finite_exchange_positions_and_optional_sizing_inputs_are_blocked():
    from position_sizer import PositionSizer

    risk = RiskManager()
    passed, _, _, _ = risk.check_execution_risk_gate(
        "BTCUSDT", "LONG", 100, 1, 3, 1000,
        [{"symbol": "ETHUSDT", "positionAmt": "NaN", "markPrice": 100}],
        data_last_updated_ts=time.time(),
    )
    assert not passed
    sizing = PositionSizer().calculate_plan(
        balance=1000, entry_price=100, side="LONG", risk_pct=float("nan"),
    )
    assert not sizing["allowed"] and sizing["qty"] == 0


def test_s25_chart_exchange_failure_is_structured_502(monkeypatch):
    from app import app
    from src.api import routes_trading
    from starlette.testclient import TestClient

    endpoint = AsyncMock(side_effect=RuntimeError("synthetic transport details"))
    monkeypatch.setattr(routes_trading, "get_trader", lambda: SimpleNamespace(manual_limit_open=endpoint))
    response = TestClient(app).post("/api/chart_limit_order", json={
        "symbol": "BTCUSDT", "side": "BUY", "quantity": 1, "price": 100,
    })
    assert response.status_code == 502
    assert response.json() == {"ok": False, "error": "Exchange order service unavailable"}
