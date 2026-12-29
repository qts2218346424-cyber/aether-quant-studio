"""手动市价票：按用户预算向下取整，短时冻结预览，确认只消费一次。"""
from __future__ import annotations

import math
import secrets
import time
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from typing import Literal

from pydantic import BaseModel, Field

from src.core.position_boundary import boundary, live


class ManualTicket(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z0-9]{2,20}USDT$")
    side: Literal["LONG", "SHORT"]
    margin: float = Field(ge=1, allow_inf_nan=False)
    leverage: int = Field(ge=1, le=125)
    mode: Literal["PAPER", "MICRO_LIVE", "LIVE"]
    margin_mode: Literal["CROSSED", "ISOLATED"] = "CROSSED"
    sl: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    tp: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class Confirmation(BaseModel):
    ticket: str = Field(min_length=1, max_length=64)


def check_mode(t, req):
    if (t.trading_mode != req.mode or live(t) != (req.mode != "PAPER")
            or bool(t.client.paper_trading) != (req.mode == "PAPER")
            or bool(t.client.live_trading_enabled) != (req.mode != "PAPER")):
        raise ValueError("交易模式已变化，请重新核对")
    if t.risk.emergency_stopped:
        raise ValueError("急停生效，开仓已锁定")
    if live(t) and req.symbol in boundary(t).allowed:
        raise ValueError("该合约为 AI 专属，请改选手动合约")
    if req.mode == "MICRO_LIVE" and (req.leverage > 3 or req.margin * req.leverage > 20):
        raise ValueError("小额实盘限 3×、名义金额 20 USDT；如需更高杠杆或金额请在顶栏切换至实盘 (LIVE)")


async def current_price(t, symbol):
    ticker = await t.client.get_ticker(symbol)
    price = float(ticker["lastPrice"])
    if (not math.isfinite(price) or price <= 0 or ticker.get("symbol") != symbol
            or not -10 <= time.time() - int(ticker["closeTime"]) / 1000 <= 90):
        raise ValueError("当前价格过期或无效，请刷新后再试")
    return price


async def preview(t, req: ManualTicket):
    gate = boundary(t)
    check_mode(t, req)
    price = await current_price(t, req.symbol)
    step, minimum, maximum, floor = await t.client._quantity_rule(req.symbol)
    px = Decimal(str(price))
    budget = Decimal(str(req.margin)) * req.leverage
    qty = (budget / px / step).to_integral_value(rounding=ROUND_DOWN) * step
    if qty < minimum or qty * px < floor or qty <= 0:
        min_qty = (max(floor / px, minimum) / step).to_integral_value(rounding=ROUND_UP) * step
        needed = (min_qty * px / req.leverage).quantize(Decimal(".01"), rounding=ROUND_UP)
        return {"ok": False, "minimum_margin": float(needed),
                "error": f"按当前价格与 {req.leverage}× 杠杆，保证金至少需 {needed} USDT。"}
    if maximum and qty > maximum:
        raise ValueError("超出该合约的市价单数量上限")
    long = req.side == "LONG"
    tick = await t.client._price_tick(req.symbol)
    sl = float(t.client._round_price(req.sl, tick)) if req.sl is not None else None
    tp = float(t.client._round_price(req.tp, tick)) if req.tp is not None else None
    if sl is not None and (sl <= 0 or not (sl < price if long else sl > price)):
        raise ValueError("止损价应位于现价的防守侧，请检查方向与价格精度")
    if tp is not None and (tp <= 0 or not (tp > price if long else tp < price)):
        raise ValueError("止盈价应位于现价的盈利侧，请检查方向与价格精度")
    if live(t):
        eff, _ = await t.client.clamp_leverage(req.symbol, req.leverage)
        if eff != req.leverage:
            raise ValueError(f"杠杆超过合约限制，请使用 {eff}× 或更低档位")
        account = await t.client.get_account()
        if Decimal(str(account["availableBalance"])) < qty * px / req.leverage:
            raise ValueError("可用余额不足，请降低保证金")
    check_mode(t, req)
    if gate is not boundary(t):
        raise ValueError("交易账户已切换，请重新预览")
    ticket = secrets.token_urlsafe(20)
    now = time.monotonic()
    gate.tickets = {k: v for k, v in gate.tickets.items() if v[0] > now}
    if len(gate.tickets) >= 64:
        raise ValueError("预览过于频繁，请稍后再试")
    plan = {"symbol": req.symbol, "side": req.side, "mode": req.mode,
            "margin_mode": req.margin_mode, "price": price,
            "qty": float(qty), "leverage": req.leverage, "notional": float(qty * px),
            "margin": float(qty * px / req.leverage), "sl": sl, "tp": tp}
    gate.tickets[ticket] = (now + 30, req, plan)
    return {"ok": True, "ticket": ticket, **plan}


async def confirm(t, ticket: str):
    gate = boundary(t)
    entry = gate.tickets.pop(ticket, None)
    if not entry or entry[0] <= time.monotonic():
        raise ValueError("确认单已过期或已提交，请核对订单记录后再试")
    expires, req, plan = entry
    check_mode(t, req)
    quote_requested = time.time()
    price = await current_price(t, req.symbol)
    if gate is not boundary(t) or time.monotonic() >= expires:
        raise ValueError("账户或订单状态已变化，请重新预览")
    check_mode(t, req)
    long = req.side == "LONG"
    sl_broken = plan["sl"] is not None and not (plan["sl"] < price if long else price < plan["sl"])
    tp_broken = plan["tp"] is not None and not (price < plan["tp"] if long else plan["tp"] < price)
    if abs(price / plan["price"] - 1) > 0.015 or sl_broken or tp_broken:
        raise ValueError("价格已偏离预览（超 1.5% 或已越过止盈止损），请重新确认")
    ctx = {"confirmed_qty": plan["qty"], "custom_notional": plan["notional"],
           "custom_margin": req.margin, "custom_leverage": req.leverage,
           "custom_margin_mode": req.margin_mode,
           "custom_sl": plan["sl"], "custom_tp": plan["tp"],
           "manual_optional_protection": True, "expires": expires, "verified_quote_ts": quote_requested}
    result = await t._execute_signal(req.symbol, 1 if req.side == "LONG" else -1,
                                     price, candidate_context=ctx, force=True)
    return result or {"ok": False, "error": "尚未确认成交，请核对订单记录"}
