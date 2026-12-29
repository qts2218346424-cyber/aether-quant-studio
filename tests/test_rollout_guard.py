"""Release preflight: never start the real trader or publish to Binance Square."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

import app
import blog_auto_publish


def test_lifespan_carries_lock_before_tasks(monkeypatch):
    stub = SimpleNamespace(auto_trade=True, risk=Mock(), start=AsyncMock(), stop=AsyncMock())
    monkeypatch.setenv("AETHER_CARRY_BREAKER", "1")
    monkeypatch.setattr(app, "trader", stub)
    monkeypatch.setattr(app, "square_auto_publisher", AsyncMock())
    monkeypatch.setattr(app, "ip_relay", AsyncMock())

    async def check():
        async with app.lifespan(app.app):
            assert not stub.auto_trade
            stub.risk.trip_circuit_breaker.assert_called_once()
            await asyncio.sleep(0)
            stub.start.assert_awaited_once()

    asyncio.run(check())


@pytest.mark.parametrize("skip,manual,posts", [("1",False,0), ("0",False,1), ("1",True,1)])
def test_rollout_skips_only_automatic_startup_post(monkeypatch, skip, manual, posts):
    monkeypatch.setenv("AETHER_SKIP_STARTUP_POST", skip)
    cfg = {"square_auto_publish": {"enabled": True, "publish_on_start": True}}
    publisher = blog_auto_publish.SquareAutoPublisher(AsyncMock())
    publisher._safe_run_once = AsyncMock()
    with patch("config.load_config", return_value=cfg), patch.object(
        blog_auto_publish.asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError())
    ), pytest.raises(asyncio.CancelledError):
        asyncio.run(publisher._loop(run_immediately=manual))
    assert publisher.next_run_at and publisher._safe_run_once.await_count == posts
