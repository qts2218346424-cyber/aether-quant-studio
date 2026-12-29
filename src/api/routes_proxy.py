"""IP 中转控制与出口连通性诊断 API 路由。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import aiohttp
from fastapi import APIRouter

from config import load_config, save_config
from src.api.context import get_trader
from src.core.ip_relay import ip_relay

router = APIRouter(tags=["proxy"])

_last_check_result: dict[str, Any] | None = None


async def _fetch_egress_ip(session: aiohttp.ClientSession, proxy: str | None) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"timeout": aiohttp.ClientTimeout(total=10)}
    if proxy:
        kwargs["proxy"] = proxy
    try:
        async with session.get("https://ipinfo.io/json", **kwargs) as resp:
            if resp.status == 200:
                info = await resp.json(content_type=None)
                return {
                    "ip": info.get("ip", ""),
                    "country": info.get("country", ""),
                    "city": info.get("city", ""),
                    "org": info.get("org", ""),
                }
    except Exception:
        pass
    try:
        async with session.get("https://api.ipify.org?format=json", **kwargs) as resp:
            if resp.status == 200:
                info = await resp.json(content_type=None)
                return {"ip": info.get("ip", ""), "country": "", "city": "", "org": ""}
    except Exception as exc:
        return {"ip": "", "country": "", "city": "", "org": "", "error": str(exc)[:180]}
    return {"ip": "", "country": "", "city": "", "org": ""}


async def _probe_binance(session: aiohttp.ClientSession, proxy: str | None) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"timeout": aiohttp.ClientTimeout(total=10)}
    if proxy:
        kwargs["proxy"] = proxy
    t0 = time.perf_counter()
    try:
        async with session.get("https://fapi.binance.com/fapi/v1/time", **kwargs) as resp:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            body = await resp.text()
            return {
                "binance_http_status": resp.status,
                "binance_ok": resp.status == 200,
                "restricted_451": resp.status == 451,
                "rate_limited": resp.status in (418, 429),
                "latency_ms": latency_ms,
                "detail": body[:200],
            }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {
            "binance_http_status": 0,
            "binance_ok": False,
            "restricted_451": False,
            "rate_limited": False,
            "latency_ms": latency_ms,
            "detail": str(exc)[:200],
        }


@router.get("/api/proxy/status")
async def proxy_status():
    cfg = load_config()
    t = get_trader()
    return {
        "ok": True,
        "current_proxy": str(cfg.get("proxy") or ""),
        "runtime_proxy": str(getattr(t.client, "proxy", "") or ""),
        "rate_limited": bool(getattr(t.client, "is_rate_limited", lambda: False)()),
        "rate_limit_remaining_sec": int(getattr(t.client, "rate_limit_remaining_sec", lambda: 0)()),
        "used_weight_1m": int(getattr(t.client, "_used_weight_1m", 0)),
        "relay": ip_relay.status(),
        "last_check": _last_check_result,
    }


@router.post("/api/proxy/check")
async def proxy_check(data: dict | None = None):
    global _last_check_result
    payload = data or {}
    cfg = load_config()
    if "proxy" in payload:
        target_proxy = str(payload.get("proxy") or "").strip() or None
    else:
        target_proxy = str(cfg.get("proxy") or "").strip() or None

    async with aiohttp.ClientSession() as session:
        ip_info, binance_info = await asyncio.gather(
            _fetch_egress_ip(session, target_proxy),
            _probe_binance(session, target_proxy),
        )

    result = {
        "ok": True,
        "proxy_tested": target_proxy or "DIRECT",
        "egress": ip_info,
        **binance_info,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if binance_info.get("binance_ok"):
        t = get_trader()
        runtime_proxy = str(getattr(t.client, "proxy", "") or "").strip() or None
        if "proxy" not in payload or target_proxy == runtime_proxy:
            if hasattr(t.client, "clear_rate_limit"):
                t.client.clear_rate_limit()
            else:
                t.client._rate_limit_until = 0.0
                t.client._rate_limit_reason = ""
    _last_check_result = result
    return result


@router.post("/api/proxy/switch")
async def proxy_switch(data: dict):
    new_proxy = str(data.get("proxy") or "").strip()
    cfg = load_config()
    cfg["proxy"] = new_proxy
    save_config(cfg)

    t = get_trader()
    t.cfg["proxy"] = new_proxy
    t.client.cfg["proxy"] = new_proxy
    t.client.proxy = new_proxy or None
    # 切换出口 IP 后清空旧 IP 遗留的限流冷却标记
    if hasattr(t.client, "_rate_limit_until"):
        t.client._rate_limit_until = 0.0
    if hasattr(t.client, "_rate_limit_reason"):
        t.client._rate_limit_reason = ""

    return {
        "ok": True,
        "current_proxy": new_proxy,
        "runtime_proxy": str(t.client.proxy or ""),
        "message": f"已热切换出口代理为: {new_proxy or '直连 (DIRECT)'}",
    }


@router.post("/api/proxy/relay/start")
async def proxy_relay_start(data: dict | None = None):
    payload = data or {}
    listen_host = str(payload.get("listen_host") or "127.0.0.1").strip()
    listen_port = int(payload.get("listen_port", 17890))
    upstream_proxy = str(payload.get("upstream_proxy") or "").strip()
    apply_as_active = bool(payload.get("apply_as_active", False))

    st = await ip_relay.start(
        listen_host=listen_host,
        listen_port=listen_port,
        upstream_proxy=upstream_proxy,
    )
    switched = None
    if apply_as_active:
        switched = await proxy_switch({"proxy": st["listen_url"]})

    return {
        "ok": True,
        "relay": st,
        "switched": switched,
    }


@router.post("/api/proxy/relay/stop")
async def proxy_relay_stop():
    st = await ip_relay.stop()
    return {
        "ok": True,
        "relay": st,
    }
