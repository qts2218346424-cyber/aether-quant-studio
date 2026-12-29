"""分离手动与机器人交易。tp_state 是策略进度，不是交易所持仓的归属证明。"""
from __future__ import annotations

import asyncio
import os
import re
from decimal import Decimal
from functools import wraps


def live(trader):
    return (getattr(trader, "trading_mode", "") in ("LIVE", "MICRO_LIVE")
            or getattr(trader, "live_trading_enabled", False) is True
            or getattr(getattr(trader, "client", None), "live_trading_enabled", False) is True)


def serialized(fn):
    """同一个进程内，同币的执行不可交错。允许同一任务进入嵌套的保护单操作。"""
    @wraps(fn)
    async def wrapped(self, symbol, *args, **kwargs):
        gate = boundary(self)
        key = str(symbol).replace("/", "").strip().upper()
        task = asyncio.current_task()
        if key in gate.active:
            if gate.active[key] is task:
                return await fn(self, key, *args, **kwargs)
            if fn.__name__ == "manual_limit_open":
                raise ValueError("该合约已有订单正在处理，请先核对成交状态")
            if fn.__name__ in ("_maybe_pyramid", "_exec_pullback_add", "_apply_pending_upgrade"):
                return False
            return {"ok": False, "error": "该合约已有订单正在处理，请先核对成交状态"}
        gate.active[key] = task
        try:
            return await fn(self, key, *args, **kwargs)
        finally:
            gate.active.pop(key, None)
    return wrapped


def boundary(trader):
    if not hasattr(trader, "position_boundary"):
        trader.position_boundary = PositionBoundary()
    return trader.position_boundary


class PositionBoundary:
    def __init__(self):
        # 与“关注列表”分开。空列表代表禁止实盘自动写入，网页参数不能扩大范围。
        self.allowed = frozenset(s for s in re.split(r"[,，\s]+", os.getenv("AETHER_AI_SYMBOLS", "").upper())
                                 if re.fullmatch(r"[A-Z0-9]{2,20}USDT", s))
        self.active = {}
        self.tickets = {}
        self.owned = {}
        self.protection = {}
        self.manual_protection = {}

    @staticmethod
    def fingerprint(row):
        amount = Decimal(str(row["positionAmt"]))
        entry = Decimal(str(row["entryPrice"]))
        updated = int(row["updateTime"])
        if not amount.is_finite() or not amount or not entry.is_finite() or entry <= 0 or updated <= 0:
            raise ValueError("持仓缺少可靠标识")
        return ("LONG" if amount > 0 else "SHORT", abs(amount), entry, updated)

    def matches(self, row):
        try:
            return self.owned.get(row["symbol"]) == self.fingerprint(row)
        except (ValueError, KeyError, ArithmeticError, TypeError):
            return False

    async def _positions(self, client, symbol):
        rows = await client.get_positions()
        if not isinstance(rows, list):
            raise ValueError("未取得有效持仓")
        return [r for r in rows if r["symbol"] == symbol and Decimal(str(r["positionAmt"])) != 0]

    async def require_flat(self, trader, symbol):
        if symbol not in self.allowed:
            raise ValueError("该合约未分配给 AI，禁止自动开仓")
        if await self._positions(trader.client, symbol):
            raise ValueError("已有仓位，AI 不接管或对冲")
        orders = await trader.client.get_open_orders(symbol)
        algos = await trader.client.get_open_algo_orders(symbol)
        if orders != [] or algos != []:
            raise ValueError("存在挂单、条件单或状态未知，AI 已暂停")
        if not trader.auto_trade or trader.risk.emergency_stopped:
            raise ValueError("自动交易已停止")
        self.owned.pop(symbol, None)
        self.protection.pop(symbol, None)

    async def remember(self, client, symbol, side, expected_qty):
        """仅在本进程收到成交回执后调用。重启、换账户、外界修改后均不猜测归属。"""
        self.owned.pop(symbol, None)
        if symbol not in self.allowed or expected_qty <= 0:
            return False
        try:
            rows = await self._positions(client, symbol)
            if len(rows) == 1:
                fp = self.fingerprint(rows[0])
                if fp[0] == side and fp[1] == Decimal(str(expected_qty)):
                    self.owned[symbol] = fp
                    return True
        except Exception:
            pass
        return False

    async def verify(self, trader, symbol, side, *, emergency=False):
        """每次真实加减仓、退出和保护操作前重查。异常与未识别订单一律拒绝。"""
        known = self.owned.get(symbol)
        if not known or known[0] != side or symbol not in self.allowed:
            return False
        if not emergency and (not trader.auto_trade or trader.risk.emergency_stopped):
            return False
        try:
            normal = await trader.client.get_open_orders(symbol)
            algo = await trader.client.get_open_algo_orders(symbol)
            if normal != [] or not isinstance(algo, list):
                if normal:
                    self.owned.pop(symbol, None)
                return False
            if any(str(order["algoId"]) not in self.protection.get(symbol, set()) for order in algo):
                self.owned.pop(symbol, None)
                return False
            rows = await self._positions(trader.client, symbol)
            if len(rows) == 1 and self.matches(rows[0]) and known == self.owned.get(symbol):
                return emergency or (trader.auto_trade and not trader.risk.emergency_stopped)
        except Exception:
            return False
        self.owned.pop(symbol, None)
        return False

    async def cancel_known(self, client, symbol, *, manual_side=None):
        """只按本进程收到的保护单 ID 撤单，不按币种、方向、前缀猜测。"""
        known = (self.manual_protection.get((symbol, manual_side), set())
                 if manual_side else self.protection.get(symbol, set()))
        for algo_id in tuple(known):
            await client.cancel_algo_order(symbol, algo_id)
            known.discard(algo_id)
