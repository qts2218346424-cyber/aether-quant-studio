"""Order execution, position control, trade journal, and report export routes."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import math
from datetime import datetime, timedelta
from typing import Annotated
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response

from obsidian_bridge import obsidian_bridge
from src.api.context import get_trader
from src.api.order_intents import execute_order_intent
from src.paths import DATA_DIR
from trade_journal import journal
from src.core.position_boundary import boundary, live
from src.core import manual_ticket

logger = logging.getLogger("app.trading")
router = APIRouter(tags=["trading"])
OrderIntentKey = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.post("/api/manual/preview")
async def preview_manual_ticket(request: manual_ticket.ManualTicket):
    try:
        return await manual_ticket.preview(get_trader(), request)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception:
        return {"ok": False, "error": "行情、余额或交易规则暂不可用，尚未提交订单"}


@router.post("/api/manual/confirm")
async def confirm_manual_ticket(request: manual_ticket.Confirmation):
    try:
        return await manual_ticket.confirm(get_trader(), request.ticket)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception:
        return {"ok": False, "error": "成交状态待核实，请先查看交易所订单，勿重复提交"}


@router.get("/api/rank_preview")
async def rank_preview(symbol: str, max_price: float = None, leverage: int = None, margin: float = None, side: str = None):
    """榜单一键下单预览(支持自定义杠杆、仓位保证金、方向)"""
    return await get_trader().rank_order_preview(
        symbol, max_price=max_price, leverage=leverage, margin=margin, side=side
    )


def _parse_optional_positive_float(value, field_name: str):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise HTTPException(status_code=422, detail=f"{field_name} must be a positive number")
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{field_name} must be a positive number") from None
    if not math.isfinite(parsed) or parsed <= 0:
        raise HTTPException(status_code=422, detail=f"{field_name} must be finite and positive")
    return parsed


def _parse_optional_positive_int(value, field_name: str):
    parsed = _parse_optional_positive_float(value, field_name)
    if parsed is None:
        return None
    if not float(parsed).is_integer():
        raise HTTPException(status_code=422, detail=f"{field_name} must be a positive integer")
    return int(parsed)


@router.post("/api/rank_one_click")
async def rank_one_click(data: dict = None, idempotency_key: OrderIntentKey = None):
    """榜单一键下单(支持自定义杠杆、仓位保证金、方向、止损止盈)"""
    data = data or {}
    symbol = data.get("symbol", "")
    if not isinstance(symbol, str) or not symbol.strip():
        raise HTTPException(status_code=422, detail="symbol is required")
    max_price = _parse_optional_positive_float(data.get("max_price"), "max_price")
    leverage = _parse_optional_positive_int(data.get("leverage"), "leverage")
    margin = _parse_optional_positive_float(data.get("margin"), "margin")
    sl = _parse_optional_positive_float(data.get("sl"), "sl")
    tp = _parse_optional_positive_float(data.get("tp"), "tp")
    side = data.get("side")
    if side is not None and str(side).strip():
        if str(side).strip().upper() not in ("LONG", "SHORT", "BUY", "SELL", "做多", "做空"):
            raise HTTPException(status_code=422, detail="side must be LONG or SHORT")
    else:
        side = None
    return await execute_order_intent("rank", idempotency_key, data, lambda: get_trader().rank_one_click_open(
        symbol.strip(),
        max_price=max_price,
        leverage=leverage,
        margin=margin,
        side=side,
        sl=sl,
        tp=tp,
        margin_mode=data.get("margin_mode"),
        optional_protection=data.get("optional_protection", False) is True,
    ))


@router.post("/api/chart_limit_order")
async def chart_limit_order(data: dict, idempotency_key: OrderIntentKey = None):
    """K线图票据提交GTC限价开仓；不执行平仓、自动交易或保护单。"""
    try:
        return await execute_order_intent("chart", idempotency_key, data, lambda: get_trader().manual_limit_open(
            symbol=data.get("symbol", ""),
            side=data.get("side", ""),
            quantity=data.get("quantity"),
            price=data.get("price"),
        ))
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)
    except (RuntimeError, OSError):
        return JSONResponse({"ok": False, "error": "Exchange order service unavailable"}, status_code=502)


@router.get("/api/limit/recommend")
async def limit_recommend(symbol: str, side: str = None, interval: str = None):
    """基于 2H+ 波段结构推荐限价挂单价及止盈止损。"""
    res = await get_trader().recommend_limit_entry(symbol, side=side, interval=interval)
    return JSONResponse(res, status_code=200 if res.get("ok") else 400)


@router.post("/api/limit/order")
async def limit_order_submit(data: dict = None, idempotency_key: OrderIntentKey = None):
    """一键提交带保证金/杠杆换算及成交自动挂整仓保护的 GTC 限价单。"""
    payload = data or {}
    res = await execute_order_intent("smart-limit", idempotency_key, payload, lambda: get_trader().place_smart_limit_order(
        symbol=payload.get("symbol", ""),
        side=payload.get("side", ""),
        limit_price=payload.get("limit_price") or payload.get("price") or 0,
        margin=payload.get("margin") or 0,
        leverage=payload.get("leverage") or 1,
        margin_mode=payload.get("margin_mode") or "CROSSED",
        sl=payload.get("sl"),
        tp=payload.get("tp"),
    ))
    return JSONResponse(res, status_code=200 if res.get("ok") else 400)


@router.get("/api/limit/open_orders")
async def limit_open_orders(symbol: str = None):
    """查询当前交易所未成交的限价挂单。"""
    return await get_trader().list_open_limit_orders(symbol=symbol)


@router.post("/api/limit/cancel")
async def limit_order_cancel(data: dict = None):
    """撤销指定未成交限价挂单。"""
    payload = data or {}
    res = await get_trader().cancel_limit_order(
        symbol=payload.get("symbol", ""),
        order_id=payload.get("order_id") or "",
    )
    return JSONResponse(res, status_code=200 if res.get("ok") else 400)


@router.get("/api/signals")
async def get_signals():
    return get_trader().signals_log[-50:]


@router.get("/api/trades")
async def get_trades(
    limit: int = 500,
    symbol: str = None,
    date_str: str = None,
    time_range: str = "7d",
    start_date: str = None,
    end_date: str = None,
):
    """获取成交记录: 综合持久化实盘账单(journal)与实时成交记录(trades_log)，支持多时间段与自定义日期筛选"""
    t = get_trader()
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    today_date = now.date()

    all_files = sorted(DATA_DIR.glob("trades_*.json"), reverse=True)
    all_file_dates = [f.stem.replace("trades_", "") for f in all_files]

    target_dates = None
    min_timestamp = None

    if date_str:
        target_dates = {date_str}
    elif time_range == "today":
        target_dates = {today_str}
    elif time_range == "24h":
        yesterday_str = (today_date - timedelta(days=1)).strftime("%Y-%m-%d")
        target_dates = {today_str, yesterday_str}
        min_timestamp = int((now - timedelta(hours=24)).timestamp())
    elif time_range == "3d":
        target_dates = {(today_date - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(3)}
    elif time_range == "7d":
        target_dates = {(today_date - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)}
    elif time_range == "30d":
        target_dates = {(today_date - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(30)}
    elif time_range == "custom":
        target_dates = set()
        s_date = start_date or "2020-01-01"
        e_date = end_date or today_str
        for fd in all_file_dates:
            if s_date <= fd <= e_date:
                target_dates.add(fd)
    elif time_range == "all":
        target_dates = None

    raw_records = []
    for f in all_files:
        d_str = f.stem.replace("trades_", "")
        if target_dates is None or d_str in target_dates:
            try:
                day_recs = journal.get_day_records(d_str)
                for r in day_recs:
                    r_copy = dict(r)
                    r_copy["date"] = d_str
                    r_copy["datetime"] = f"{d_str} {r.get('time', '')}".strip()
                    raw_records.append(r_copy)
            except Exception:
                pass

    if min_timestamp:
        raw_records = [r for r in raw_records if (int(r.get("timestamp") or 0) >= min_timestamp or not r.get("timestamp"))]

    existing_ids = {r.get("order_id") for r in raw_records if r.get("order_id")}
    combined = list(raw_records)
    for rec in getattr(t, "trades_log", []):
        if rec.get("order_id") and rec.get("order_id") in existing_ids:
            continue
        t_copy = dict(rec)
        t_time = rec.get("time", "")
        t_ts = int(rec.get("timestamp") or 0)
        t_date = today_str
        if t_ts:
            try:
                t_date = datetime.fromtimestamp(t_ts).strftime("%Y-%m-%d")
            except Exception:
                pass
        t_copy["date"] = t_date
        t_copy["datetime"] = f"{t_date} {t_time}".strip()

        if target_dates is not None and t_date not in target_dates:
            continue
        if min_timestamp and t_ts and t_ts < min_timestamp:
            continue
        combined.append(t_copy)

    if symbol:
        norm_sym = symbol.strip().upper().replace("/", "")
        combined = [r for r in combined if str(r.get("symbol") or "").upper().replace("/", "") == norm_sym]

    combined.sort(key=lambda r: int(r.get("timestamp") or 0), reverse=True)
    limited = combined[:limit]

    total_trades = len(limited)
    close_trades = [r for r in limited if r.get("type") in ("close", "partial_close") or r.get("pnl") is not None]
    total_pnl = sum(float(r.get("pnl") or 0) for r in close_trades)
    win_count = sum(1 for r in close_trades if float(r.get("pnl") or 0) > 0)
    loss_count = sum(1 for r in close_trades if float(r.get("pnl") or 0) < 0)
    win_rate = round((win_count / len(close_trades) * 100), 1) if close_trades else 0.0
    total_fee = sum(float(r.get("commission") or 0) for r in limited)

    summary = {
        "time_range": time_range,
        "total_trades": total_trades,
        "close_count": len(close_trades),
        "total_pnl": round(total_pnl, 4),
        "win_count": win_count,
        "loss_count": loss_count,
        "win_rate": win_rate,
        "total_commission": round(total_fee, 4),
    }

    unique_symbols = sorted(list({str(r.get("symbol") or "").upper() for r in combined if r.get("symbol")}))

    return {
        "ok": True,
        "status": "ok",
        "time_range": time_range,
        "summary": summary,
        "symbols": unique_symbols,
        "trades": limited,
    }


@router.get("/api/daily_report")
async def daily_report(date: str = None, sync: bool = True, force: bool = False):
    """每日交易报告: 统计+明细+AI总结"""
    sync_result = None
    if sync:
        sync_result = await get_trader().sync_trade_journal(date, force=force)
    rpt = journal.daily_report(date)
    rpt["ai_summary"] = journal.ai_summary(date)
    rpt["sync"] = sync_result
    return rpt


@router.post("/api/sync_trades")
async def sync_trades(data: dict = None):
    data = data or {}
    return await get_trader().sync_trade_journal(
        data.get("date"), force=bool(data.get("force", True))
    )


@router.get("/api/export_trades")
async def export_trades(date: str = None):
    """导出当日交易记录为CSV下载"""
    await get_trader().sync_trade_journal(date)
    csv_content = journal.export_csv(date)
    date_str = date or dt.date.today().strftime("%Y-%m-%d")
    return Response(
        content="\ufeff" + csv_content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=trades_{date_str}.csv"},
    )


@router.get("/api/export_trades_html")
async def export_trades_html(date: str = None):
    """导出当日交易记录为HTML图表(每笔收益 + K线买卖点)，同时自动归档至 Obsidian 知识库"""
    html = await get_trader().export_html_report(date)
    date_str = date or dt.date.today().strftime("%Y-%m-%d")
    try:
        obsidian_bridge.save_html_report(date_str, html)
    except Exception as e:
        logger.warning(f"Failed to auto save HTML report to Obsidian: {e}")
    return HTMLResponse(
        content=html,
        headers={"Content-Disposition": f"inline; filename=trades_{date_str}.html"},
    )


@router.get("/api/export_trades_md")
async def export_trades_md(date: str = None):
    """导出每日总结为Markdown(可导入知识库)，同时自动归档至 Obsidian 知识库"""
    md = await get_trader().export_md_report(date)
    date_str = date or dt.date.today().strftime("%Y-%m-%d")
    try:
        obsidian_bridge.save_md_report(date_str, md)
    except Exception as e:
        logger.warning(f"Failed to auto save MD report to Obsidian: {e}")
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=summary_{date_str}.md"},
    )


@router.post("/api/close")
async def close_position(data: dict, idempotency_key: OrderIntentKey = None):
    """平仓 {symbol}"""
    symbol = data.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise HTTPException(status_code=422, detail="symbol is required")
    symbol = symbol.strip().upper()
    options = {k: data[k] for k in ("side", "ratio", "qty") if k in data}
    return await execute_order_intent(
        "close", idempotency_key, {"symbol": symbol, **options}, lambda: get_trader().close_position(symbol, **options),
    )

@router.get("/api/positions/protections")
async def get_all_position_protections(force: bool = False):
    """一次性批量查询所有活跃持仓的当前止盈/止损挂单状态"""
    return await get_trader().get_all_position_protections(force=force)


@router.get("/api/position/protection")
async def get_position_protection(symbol: str, side: str = None):
    """查询指定持仓的当前止盈/止损委托与 AI 建议价位"""
    return await get_trader().get_position_protection(symbol, side=side)


@router.post("/api/position/protection")
async def update_position_protection(data: dict):
    """设置、调整或撤销指定持仓的交易所止盈止损条件单"""
    data = data or {}
    return await get_trader().update_position_protection(
        symbol=data.get("symbol", ""),
        side=data.get("side"),
        sl=data.get("sl"),
        tp=data.get("tp"),
        qty=data.get("qty"),
        ratio=data.get("ratio"),
        cancel_sl=bool(data.get("cancel_sl", False)),
        cancel_tp=bool(data.get("cancel_tp", False)),
    )


@router.post("/api/auto_trade")
async def toggle_auto(data: dict = None):
    """开关自动交易 {enabled: bool}"""
    data = data or {}
    t = get_trader()
    if "enabled" in data and data["enabled"] is not None:
        if not isinstance(data["enabled"], bool):
            raise HTTPException(status_code=422, detail="enabled must be a boolean")
        target = data["enabled"]
    else:
        target = not t.auto_trade
    if target and live(t) and not boundary(t).allowed:
        return {"auto_trade": False, "error": "No AI symbols configured"}
    if target:
        if getattr(t, "trading_mode", "") == "READONLY":
            raise HTTPException(status_code=409, detail="Cannot enable auto_trade in READONLY mode")
        if getattr(getattr(t, "risk", None), "emergency_stopped", False):
            raise HTTPException(status_code=409, detail="Cannot enable auto_trade while emergency stop is active")
    t.auto_trade = target
    return {"auto_trade": t.auto_trade}


@router.post("/api/mode/switch")
async def switch_trading_mode(data: dict = None):
    """切换交易分级模式: READONLY / SHADOW / PAPER / MICRO_LIVE / LIVE"""
    data = data or {}
    mode = str(data.get("mode", "")).strip().upper()
    try:
        return get_trader().set_trading_mode(mode)
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Failed to persist trading mode: {exc}") from None



@router.get("/api/approvals")
async def list_approvals(limit: int = 20):
    """获取人工待确认队列与近期审批历史"""
    q = get_trader()._get_approval_queue()
    return {
        "pending": q.list_pending(),
        "recent": q.list_recent(limit=limit),
    }


@router.post("/api/approvals/{approval_id}/approve")
async def approve_pending_action(approval_id: str, data: dict = None):
    """人工批准待确认操作（支持 0.5/0.75/1.0 比例或自定义保证金）"""
    payload = data or {}
    size_ratio = float(payload.get("size_ratio", 1.0) or 1.0)
    custom_margin = payload.get("custom_margin_u")
    result = await get_trader().approve_pending_action(
        approval_id,
        size_ratio=size_ratio,
        custom_margin_u=float(custom_margin) if custom_margin is not None else None,
    )
    status_code = 200 if result.get("ok") else 400
    return JSONResponse(result, status_code=status_code)


@router.post("/api/approvals/{approval_id}/reject")
async def reject_pending_action(approval_id: str, data: dict = None):
    """人工拒绝待确认操作，可选设置标的冷却时间"""
    payload = data or {}
    reason = str(payload.get("reason") or "人工拒绝")
    cooldown_sec = int(payload.get("cooldown_sec", 0) or 0)
    result = get_trader().reject_pending_action(
        approval_id,
        reason=reason,
        cooldown_sec=cooldown_sec,
    )
    status_code = 200 if result.get("ok") else 400
    return JSONResponse(result, status_code=status_code)


@router.get("/api/hybrid_control/config")
async def get_hybrid_control_config():
    """读取当前 AI + 规则 + 人工三模式混合控制配置"""
    return get_trader().get_hybrid_control_config()


@router.post("/api/hybrid_control/config")
async def update_hybrid_control_config(data: dict = None):
    """热更新混合控制配置（支持按场景切换规则/AI/人工模式）"""
    updated = get_trader().update_hybrid_control_config(data or {})
    return {"ok": True, "hybrid_control": updated}


@router.get("/api/distribution_radar")
async def get_distribution_radar():
    """获取主力出货雷达最新评分报告与链上异动列表"""
    t = get_trader()
    return {
        "reports": dict(getattr(t, "latest_distribution_reports", {})),
        "onchain_alerts": dict(getattr(t, "onchain_alerts", {})),
    }


@router.post("/api/distribution_radar/onchain_alert")
async def inject_onchain_alert(data: dict = None):
    """注入链上大额转入/解锁告警并立即重算主力出货风险分"""
    payload = data or {}
    symbol = str(payload.get("symbol") or "").strip().upper()
    if not symbol:
        return JSONResponse({"ok": False, "error": "缺少 symbol 参数"}, status_code=422)
    return get_trader().inject_onchain_alert(symbol, payload)


@router.get("/api/notifications/config")
async def get_notification_config():
    """读取定时巡检与邮箱通知配置（密码已脱敏）"""
    t = get_trader()
    return {
        "notifications": t.get_notification_config(masked=True),
        "last_digest": getattr(t, "_last_digest_report", None),
    }


@router.post("/api/notifications/config")
async def update_notification_config(data: dict = None):
    """热更新定时巡检与邮箱推送配置"""
    updated = get_trader().update_notification_config(data or {})
    return {"ok": True, "notifications": updated}


@router.post("/api/notifications/test_email")
async def send_test_notification_email():
    """发送一封测试邮件以验证 SMTP 配置与授权码"""
    res = await get_trader().send_test_notification_email()
    status_code = 200 if res.get("ok") else 400
    return JSONResponse(res, status_code=status_code)


@router.post("/api/anomaly_digest/run")
async def run_anomaly_digest_now(data: dict = None):
    """手动立即执行一次全自动链上+主力雷达巡检并可选发送邮箱简报"""
    payload = data or {}
    send_email = bool(payload.get("send_email", True))
    reason = str(payload.get("reason") or "手动触发全量巡检")
    return await get_trader().run_anomaly_digest_now(send_email=send_email, reason=reason)
