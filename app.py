"""Aether Quant Studio · 苍穹量枢 — FastAPI 主应用入口

采用高内聚分层模块化架构组装全部领域路由与实时流服务：
- src/core/         核心交易状态机、币安异步客户端、硬风控门禁与账本
- src/strategies/   多因子信号引擎、候选策略库、仿真回测与自进化管线
- src/ai/           TypeSafe Jev (System One) 直觉门禁与多模型投委会
- src/integrations/ Obsidian 双链知识库编译器与币安广场智能运营管线
- src/api/          模块化 FastAPI 路由层与共享快照 WebSocket 服务
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import src  # noqa: F401 - 初始化分层包搜索路径
from src.paths import REPORTS_DIR, STATIC_DIR
from src.api.access import WorkbenchAccess, _loopback
from src.api.context import square_auto_publisher, trader, ws_clients
from src.core.ip_relay import ip_relay
from src.api import (
    routes_ai,
    routes_market,
    routes_obsidian,
    routes_proxy,
    routes_risk,
    routes_square,
    routes_strategies,
    routes_system,
    routes_trading,
    ws as ws_module,
)

# 保留核心函数符号重导出，确保全量历史测试套件 100% 向后兼容
from obsidian_bridge import obsidian_bridge
from src.api.routes_market import get_systems, preview_systems
from src.api.routes_strategies import (
    apply_strategy_preset,
    get_strategy_candidates,
    run_strategy_auto_improve,
    run_strategy_backtest,
)


@asynccontextmanager
async def lifespan(application: FastAPI):
    # 升级前已熔断时由部署者显式传入。先恢复锁定，再启动后台任务。
    if os.getenv("AETHER_CARRY_BREAKER") == "1":
        trader.auto_trade = False
        trader.risk.trip_circuit_breaker("升级前已有通讯熔断，请核实交易所 API 权限和持仓同步后再人工解除")
    trader_task = asyncio.create_task(trader.start())
    pub_task = asyncio.create_task(square_auto_publisher.start())
    yield
    await ip_relay.stop()
    await square_auto_publisher.stop()
    await trader.stop()
    for task in (trader_task, pub_task):
        if not task.done():
            task.cancel()


app = FastAPI(
    title="Aether Quant Studio · 苍穹量枢",
    description="个人量化玩具与币安合约多策略智能终端",
    version="3.0.0",
    lifespan=lifespan,
)

app.add_middleware(WorkbenchAccess)


_HTML_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


@app.middleware("http")
async def _no_stale_frontend_cache(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith(".html"):
        for k, v in _HTML_NO_CACHE_HEADERS.items():
            response.headers[k] = v
    elif path.startswith("/static/") and path.endswith((".css", ".js")):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"), headers=_HTML_NO_CACHE_HEADERS)


for _router_mod in (
    routes_market,
    routes_proxy,
    routes_trading,
    routes_risk,
    routes_ai,
    routes_obsidian,
    routes_strategies,
    routes_square,
    routes_system,
    ws_module,
):
    app.include_router(_router_mod.router)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
if REPORTS_DIR.exists():
    app.mount("/reports", StaticFiles(directory=str(REPORTS_DIR)), name="reports")


__all__ = [
    "app",
    "trader",
    "square_auto_publisher",
    "ws_clients",
    "get_systems",
    "preview_systems",
    "get_strategy_candidates",
    "run_strategy_backtest",
    "run_strategy_auto_improve",
    "apply_strategy_preset",
]


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("AETHER_BIND_HOST", "127.0.0.1")
    if not _loopback(host) and not os.environ.get("AETHER_WORKBENCH_PASSWORD"):
        raise SystemExit("Remote binding requires AETHER_WORKBENCH_PASSWORD")
    uvicorn.run(app, host=host, port=int(os.environ.get("PORT", 8800)))
