"""本地轻量 IP 中转服务与 /api/proxy/* 控制路由单元测试。"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as main_app
from src.api import routes_proxy
from src.core.ip_relay import LocalIPRelay


def test_local_ip_relay_lifecycle_and_http_forward():
    async def _run():
        # 启动本地测试目标 HTTP 服务
        async def handle_target(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            await reader.readuntil(b"\r\n\r\n")
            body = b"relay-ok"
            resp = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/plain\r\n"
                + f"Content-Length: {len(body)}\r\n".encode("ascii")
                + b"Connection: close\r\n\r\n"
                + body
            )
            writer.write(resp)
            await writer.drain()
            writer.close()

        target_srv = await asyncio.start_server(handle_target, "127.0.0.1", 0)
        target_port = target_srv.sockets[0].getsockname()[1]

        relay = LocalIPRelay()
        st = await relay.start("127.0.0.1", 0, "")
        assert st["running"] is True
        relay_port = st["listen_port"]
        assert relay_port > 0

        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", relay_port)
            req = (
                f"GET http://127.0.0.1:{target_port}/ping HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{target_port}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(req)
            await writer.drain()
            raw = await reader.read()
            writer.close()
            assert b"200 OK" in raw
            assert b"relay-ok" in raw

            st_after = relay.status()
            assert st_after["total_requests"] >= 1
            assert st_after["bytes_relayed"] > 0
        finally:
            st_stop = await relay.stop()
            assert st_stop["running"] is False
            target_srv.close()
            await target_srv.wait_closed()

    asyncio.run(_run())


def test_proxy_status_and_switch_preserve_api_key():
    client = TestClient(main_app.app)
    fake_cfg = {
        "api_key": "REAL_KEY_SHOULD_STAY",
        "api_secret": "REAL_SECRET_SHOULD_STAY",
        "proxy": "http://127.0.0.1:7890",
    }
    saved_capture: dict = {}

    def fake_save(cfg):
        saved_capture.clear()
        saved_capture.update(cfg)

    with patch.object(routes_proxy, "load_config", return_value=dict(fake_cfg)), \
         patch.object(routes_proxy, "save_config", side_effect=fake_save):
        orig_proxy = main_app.trader.client.proxy
        orig_cfg_proxy = main_app.trader.cfg.get("proxy")
        try:
            r_status = client.get("/api/proxy/status")
            assert r_status.status_code == 200
            data = r_status.json()
            assert data["ok"] is True
            assert data["current_proxy"] == "http://127.0.0.1:7890"
            assert "relay" in data

            r_sw = client.post("/api/proxy/switch", json={"proxy": "http://127.0.0.1:17890"})
            assert r_sw.status_code == 200
            assert r_sw.json()["current_proxy"] == "http://127.0.0.1:17890"
            assert saved_capture["api_key"] == "REAL_KEY_SHOULD_STAY"
            assert saved_capture["api_secret"] == "REAL_SECRET_SHOULD_STAY"
            assert saved_capture["proxy"] == "http://127.0.0.1:17890"
            assert main_app.trader.client.proxy == "http://127.0.0.1:17890"
        finally:
            main_app.trader.client.proxy = orig_proxy
            main_app.trader.client.cfg["proxy"] = orig_cfg_proxy
            main_app.trader.cfg["proxy"] = orig_cfg_proxy


def test_proxy_check_reports_200_and_451():
    client = TestClient(main_app.app)

    async def fake_ip(session, proxy):
        return {"ip": "203.0.113.10", "country": "JP", "city": "Tokyo", "org": "Test"}

    async def fake_ok(session, proxy):
        return {
            "binance_http_status": 200,
            "binance_ok": True,
            "restricted_451": False,
            "rate_limited": False,
            "latency_ms": 120.5,
            "detail": '{"serverTime": 1700000000000}',
        }

    async def fake_451(session, proxy):
        return {
            "binance_http_status": 451,
            "binance_ok": False,
            "restricted_451": True,
            "rate_limited": False,
            "latency_ms": 210.0,
            "detail": "restricted location",
        }

    with patch.object(routes_proxy, "_fetch_egress_ip", side_effect=fake_ip), \
         patch.object(routes_proxy, "_probe_binance", side_effect=fake_ok):
        r = client.post("/api/proxy/check", json={"proxy": "http://127.0.0.1:7890"})
        assert r.status_code == 200
        j = r.json()
        assert j["binance_ok"] is True
        assert j["binance_http_status"] == 200
        assert j["egress"]["country"] == "JP"

    with patch.object(routes_proxy, "_fetch_egress_ip", side_effect=fake_ip), \
         patch.object(routes_proxy, "_probe_binance", side_effect=fake_451):
        r = client.post("/api/proxy/check", json={"proxy": ""})
        assert r.status_code == 200
        j = r.json()
        assert j["binance_ok"] is False
        assert j["restricted_451"] is True


def test_proxy_relay_start_and_stop_routes():
    with TestClient(main_app.app) as client:
        r_start = client.post("/api/proxy/relay/start", json={"listen_host": "127.0.0.1", "listen_port": 0})
        assert r_start.status_code == 200
        body = r_start.json()
        assert body["ok"] is True
        assert body["relay"]["running"] is True

        r_stop = client.post("/api/proxy/relay/stop")
        assert r_stop.status_code == 200
        assert r_stop.json()["relay"]["running"] is False


def test_binance_client_weight_header_and_prices_cache():
    from src.core.binance_client import BinanceFuturesClient

    client = BinanceFuturesClient({
        "api_key": "k",
        "api_secret": "s",
        "base_url": "https://fapi.binance.com",
    })
    assert client._rest_sem._value == 3
    client._update_used_weight({"X-MBX-USED-WEIGHT-1M": "1750"})
    assert client._used_weight_1m == 1750
    assert client._used_weight_ts > 0

    calls = 0

    async def fake_req(method, path, params=None, signed=False):
        nonlocal calls
        calls += 1
        return [{"symbol": "BTCUSDT", "price": "100000"}]

    async def _run():
        with patch.object(client, "_request", side_effect=fake_req):
            r1 = await client.get_all_ticker_prices()
            r2 = await client.get_all_ticker_prices()
            assert r1 == r2
            assert calls == 1

    asyncio.run(_run())


def test_binance_client_rate_limit_recovery_probe():
    import time
    from src.core.binance_client import BinanceFuturesClient

    class FakeResp:
        def __init__(self, status, headers=None, payload=None):
            self.status = status
            self.headers = headers or {}
            self._payload = payload or {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def json(self, content_type=None):
            return self._payload

    class FakeSession:
        def __init__(self, resp):
            self._resp = resp

        def request(self, method, url, **kwargs):
            return self._resp

    client = BinanceFuturesClient({
        "api_key": "k",
        "api_secret": "s",
        "base_url": "https://fapi.binance.com",
    })
    client._rate_limit_until = time.time() + 300
    client._rate_limit_reason = "HTTP 418: banned"
    assert client.is_rate_limited() is True

    async def _run():
        fake_session = FakeSession(FakeResp(200, {"X-MBX-USED-WEIGHT-1M": "12"}))
        with patch.object(client, "_get_session", return_value=fake_session):
            recovered = await client.probe_rate_limit_recovery(force=True)
            assert recovered is True
            assert client.is_rate_limited() is False
            assert client._used_weight_1m == 12

    asyncio.run(_run())

