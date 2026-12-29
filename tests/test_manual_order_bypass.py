"""单元测试: 验证人工主动下单不受策略过滤/执行诊断拦截，仅保留只读与紧急急停物理锁。"""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from trader import Trader


def _make_bypass_trader() -> Trader:
    trader = Trader()
    trader.trading_mode = "PAPER"
    trader.paper_trading = True
    trader.live_trading_enabled = False
    trader.auto_trade = False

    # 制造严苛的拦截条件：白名单禁止、流动性拒绝、聪明钱拒绝、最大持仓数为0、日亏已超限、熔断激活
    trader.cfg.setdefault("symbols", ["BTCUSDT"])
    trader._trade_symbol_allowed = lambda sym: sym == "BTCUSDT"
    trader._liquidity_snapshot = AsyncMock(return_value={"allowed": False, "reason": "低流动性"})
    trader._smart_money_snapshot = AsyncMock(return_value={"score": -90, "direction": "SHORT"})
    trader._smart_money_decision = MagicMock(return_value={"pass": False, "reason": "聪明钱反对"})
    trader.risk.max_positions = 1
    trader.risk.max_daily_loss_pct = 1.0
    trader.risk.record_realized_pnl(-999.0)  # 触发日损锁
    trader.risk.trip_circuit_breaker("测试熔断器开启")  # 触发数据熔断

    trader.client = MagicMock()
    trader.client.get_account = AsyncMock(return_value={"totalWalletBalance": "100.0"})
    # 已有同币同向持仓（通常会被 Position guard 与 max_positions 拦截）
    trader.client.get_positions = AsyncMock(return_value=[
        {"symbol": "ETHUSDT", "positionAmt": "0.1", "markPrice": "2000.0", "unRealizedProfit": "-5.0"}
    ])
    trader.client.clamp_leverage = AsyncMock(return_value=(5, 50))
    trader.client.quantity_for_notional = AsyncMock(return_value=0.25)
    trader.client._position_side = AsyncMock(return_value="LONG")
    trader.client.place_limit_order = AsyncMock(return_value={"orderId": 1001, "status": "NEW"})
    trader._prepare_new_position = AsyncMock(return_value=(5, 0.25))
    trader.client.market_open_long = AsyncMock(return_value={
        "orderId": 2002,
        "status": "FILLED",
        "executedQty": "0.25",
        "avgPrice": "2000.0",
        "_local_execution": {"requested_qty": 0.25, "normalized_qty": 0.25},
    })
    trader.client.market_open_short = AsyncMock(return_value={
        "orderId": 2003,
        "status": "FILLED",
        "executedQty": "0.25",
        "avgPrice": "2000.0",
        "_local_execution": {"requested_qty": 0.25, "normalized_qty": 0.25},
    })
    trader._open_position_maker_first = AsyncMock(return_value={
        "orderId": 2004,
        "status": "FILLED",
        "executedQty": "0.25",
        "avgPrice": "2000.0",
        "_local_execution": {"requested_qty": 0.25, "normalized_qty": 0.25},
    })
    trader._place_protective_orders = AsyncMock(return_value=None)
    return trader


class ManualOrderBypassTests(unittest.IsolatedAsyncioTestCase):
    async def test_rank_one_click_open_bypasses_all_diagnostics_and_guards(self):
        trader = _make_bypass_trader()
        # 同时将内存态 tp_state 也标记已有同向仓位
        trader.tp_state["ETHUSDT"] = {"side": "LONG", "orig_qty": 0.1}

        with patch.object(trader, "_one_click_analysis", new=AsyncMock()) as mock_ana, \
             patch("trader.journal.record_open"):
            mock_ana.return_value = {
                "signal": 1,
                "score": 10,
                "reason": "Manual test",
                "indicators": {"price": 2000.0, "atr": 20.0},
                "factors": [],
            }
            res = await trader.rank_one_click_open(
                "ETHUSDT",
                leverage=5,
                margin=100.0,
                side="LONG",
                sl=1900.0,
                tp=2200.0,
            )

        self.assertNotIn("error", res, msg=f"Unexpected error: {res}")
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("symbol"), "ETHUSDT")
        self.assertEqual(res.get("side"), "LONG")
        self.assertEqual(res.get("sl"), 1900.0)
        self.assertEqual(res.get("tp"), 2200.0)
        # 人工主动下单直接即时市价成交，不走 300s 限价挂单等待
        trader.client.market_open_long.assert_awaited_once()
        trader._open_position_maker_first.assert_not_awaited()

    async def test_rank_one_click_open_still_respects_readonly_and_emergency_stop(self):
        trader = _make_bypass_trader()
        trader.trading_mode = "READONLY"

        with patch.object(trader, "_one_click_analysis", new=AsyncMock()) as mock_ana:
            mock_ana.return_value = {
                "signal": 1,
                "score": 80,
                "indicators": {"price": 2000.0, "atr": 20.0},
            }
            res_ro = await trader.rank_one_click_open("ETHUSDT", leverage=2, margin=20.0, side="LONG")
        self.assertIn("只读", res_ro.get("error", ""))
        trader._open_position_maker_first.assert_not_awaited()

        trader.trading_mode = "PAPER"
        trader.risk.trigger_emergency_stop("手动测试急停")
        with patch.object(trader, "_one_click_analysis", new=AsyncMock()) as mock_ana:
            mock_ana.return_value = {
                "signal": 1,
                "score": 80,
                "indicators": {"price": 2000.0, "atr": 20.0},
            }
            res_stop = await trader.rank_one_click_open("ETHUSDT", leverage=2, margin=20.0, side="LONG")
        self.assertIn("急停", res_stop.get("error", ""))
        trader._open_position_maker_first.assert_not_awaited()

    async def test_manual_limit_open_bypasses_risk_gate_when_not_emergency_stopped(self):
        trader = _make_bypass_trader()
        trader._trade_symbol_allowed = lambda sym: True
        trader.risk.check_execution_risk_gate = MagicMock(return_value=(False, 1, "应当被绕过", {}))

        res = await trader.manual_limit_open("ETHUSDT", "BUY", 0.5, 2000.0)
        self.assertTrue(res["ok"])
        trader.risk.check_execution_risk_gate.assert_not_called()
        trader.client.place_limit_order.assert_awaited_once()

        trader.risk.trigger_emergency_stop("急停测试")
        with self.assertRaisesRegex(ValueError, "急停"):
            await trader.manual_limit_open("ETHUSDT", "BUY", 0.5, 2000.0)

    async def test_paper_mode_prepare_and_analysis_fallback_do_not_block_manual_open(self):
        from binance_client import BinanceFuturesClient

        trader = Trader()
        trader.trading_mode = "PAPER"
        trader.paper_trading = True
        trader.live_trading_enabled = False
        trader.client = BinanceFuturesClient(trader.cfg)
        trader.client.live_trading_enabled = False
        trader.client.paper_trading = True
        # 如果误发起真实签名请求将直接抛异常
        trader.client._request = AsyncMock(side_effect=AssertionError("Paper mode should not call live signed API"))
        trader.client.get_account = AsyncMock(return_value={"totalWalletBalance": "200.0"})
        trader.client.get_positions = AsyncMock(return_value=[])
        trader.client.quantity_for_notional = AsyncMock(return_value=0.05)
        trader.client.get_ticker = AsyncMock(return_value={"lastPrice": "3000.0"})
        trader.client._position_side = AsyncMock(return_value=None)

        # 模拟 _one_click_analysis 因 K线不足/429 抛错，但用户已显式指定方向 side="LONG"
        with patch.object(trader, "_one_click_analysis", new=AsyncMock(side_effect=ValueError("429 Too many requests"))), \
             patch("trader.journal.record_open"):
            res = await trader.rank_one_click_open("ETHUSDT", leverage=5, margin=30.0, side="LONG")

        self.assertNotIn("error", res, msg=f"Paper manual order blocked: {res}")
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("symbol"), "ETHUSDT")
        self.assertEqual(res.get("side"), "LONG")

    def test_set_trading_mode_syncs_client_flags(self):
        trader = Trader()
        with patch("config.load_config", return_value={}), patch("config.save_config"):
            trader.set_trading_mode("LIVE")
            self.assertTrue(trader.client.live_trading_enabled)
            self.assertFalse(trader.client.paper_trading)
            trader.set_trading_mode("PAPER")
            self.assertFalse(trader.client.live_trading_enabled)
            self.assertTrue(trader.client.paper_trading)
