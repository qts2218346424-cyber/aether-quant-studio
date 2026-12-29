"""轻量级本地异步 HTTP / HTTPS(CONNECT) IP 中转代理服务。

支持：
1. 作为独立中转节点监听（默认 127.0.0.1:17890），支持直连或级联上游 HTTP 代理；
2. 实时统计活跃连接、总请求数与转发字节数；
3. 可通过 FastAPI 路由热启停，也可通过 `python -m src.core.ip_relay` 独立运行。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
from datetime import datetime
from typing import Any
from urllib.parse import urlparse


def _parse_proxy_url(proxy_url: str) -> dict[str, Any] | None:
    raw = str(proxy_url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    if not parsed.hostname:
        return None
    return {
        "scheme": (parsed.scheme or "http").lower(),
        "host": parsed.hostname,
        "port": int(parsed.port or (443 if parsed.scheme == "https" else 80)),
        "username": parsed.username,
        "password": parsed.password,
        "raw": raw,
    }


def _build_proxy_auth_header(proxy_info: dict[str, Any]) -> bytes:
    user = proxy_info.get("username")
    if not user:
        return b""
    pwd = proxy_info.get("password") or ""
    token = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
    return f"Proxy-Authorization: Basic {token}\r\n".encode("ascii")


class LocalIPRelay:
    """基于标准库 asyncio 的轻量级 HTTP/HTTPS 中转代理。"""

    def __init__(self) -> None:
        self._server: asyncio.base_events.Server | None = None
        self._listen_host: str = "127.0.0.1"
        self._listen_port: int = 17890
        self._upstream_proxy: str = ""
        self._running: bool = False
        self._started_at: str = ""
        self._active_connections: int = 0
        self._total_requests: int = 0
        self._bytes_relayed: int = 0
        self._last_error: str = ""
        self._lock = asyncio.Lock()

    @property
    def listen_url(self) -> str:
        return f"http://{self._listen_host}:{self._listen_port}"

    def status(self) -> dict[str, Any]:
        return {
            "running": self._running and self._server is not None,
            "listen_host": self._listen_host,
            "listen_port": self._listen_port,
            "listen_url": self.listen_url,
            "upstream_proxy": self._upstream_proxy,
            "active_connections": self._active_connections,
            "total_requests": self._total_requests,
            "bytes_relayed": self._bytes_relayed,
            "started_at": self._started_at,
            "last_error": self._last_error,
        }

    async def start(
        self,
        listen_host: str = "127.0.0.1",
        listen_port: int = 17890,
        upstream_proxy: str = "",
    ) -> dict[str, Any]:
        async with self._lock:
            if self._running and self._server is not None:
                await self._stop_unlocked()

            self._listen_host = str(listen_host or "127.0.0.1").strip()
            self._listen_port = int(listen_port)
            self._upstream_proxy = str(upstream_proxy or "").strip()
            self._last_error = ""

            self._server = await asyncio.start_server(
                self._handle_client,
                host=self._listen_host,
                port=self._listen_port,
            )
            # 若传入 port=0（测试用），回填实际分配端口
            sockets = self._server.sockets or []
            if sockets:
                self._listen_port = int(sockets[0].getsockname()[1])

            self._running = True
            self._started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return self.status()

    async def _stop_unlocked(self) -> None:
        self._running = False
        if self._server is not None:
            srv = self._server
            self._server = None
            try:
                srv.close()
                await srv.wait_closed()
            except Exception:
                pass

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            await self._stop_unlocked()
            return self.status()

    async def _pipe(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
                self._bytes_relayed += len(data)
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _handle_connect(
        self,
        target: str,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        upstream = _parse_proxy_url(self._upstream_proxy)
        if upstream is not None:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(upstream["host"], upstream["port"]),
                timeout=15.0,
            )
            auth = _build_proxy_auth_header(upstream)
            req = (
                f"CONNECT {target} HTTP/1.1\r\n"
                f"Host: {target}\r\n"
                f"Proxy-Connection: keep-alive\r\n"
            ).encode("ascii") + auth + b"\r\n"
            up_writer.write(req)
            await up_writer.drain()
            resp_header = await asyncio.wait_for(
                up_reader.readuntil(b"\r\n\r\n"),
                timeout=15.0,
            )
            first_line = resp_header.split(b"\r\n", 1)[0]
            if b" 200 " not in first_line and not first_line.endswith(b" 200"):
                client_writer.write(resp_header)
                await client_writer.drain()
                up_writer.close()
                return
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()
        else:
            if ":" in target:
                host, port_str = target.rsplit(":", 1)
                port = int(port_str)
            else:
                host, port = target, 443
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port),
                timeout=15.0,
            )
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()

        await asyncio.gather(
            self._pipe(client_reader, up_writer),
            self._pipe(up_reader, client_writer),
            return_exceptions=True,
        )

    async def _handle_http(
        self,
        method: str,
        target: str,
        version: str,
        headers_raw: bytes,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        upstream = _parse_proxy_url(self._upstream_proxy)
        if upstream is not None:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(upstream["host"], upstream["port"]),
                timeout=15.0,
            )
            auth = _build_proxy_auth_header(upstream)
            out = f"{method} {target} {version}\r\n".encode("latin1") + auth + headers_raw
        else:
            parsed = urlparse(target)
            host = parsed.hostname or ""
            port = int(parsed.port or 80)
            path = parsed.path or "/"
            if parsed.query:
                path += f"?{parsed.query}"
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port),
                timeout=15.0,
            )
            filtered_lines = [
                line for line in headers_raw.split(b"\r\n")
                if line and not line.lower().startswith(b"proxy-")
            ]
            new_headers = b"\r\n".join(filtered_lines) + b"\r\n\r\n"
            out = f"{method} {path} {version}\r\n".encode("latin1") + new_headers

        up_writer.write(out)
        await up_writer.drain()

        await asyncio.gather(
            self._pipe(client_reader, up_writer),
            self._pipe(up_reader, client_writer),
            return_exceptions=True,
        )

    async def _handle_client(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        self._active_connections += 1
        self._total_requests += 1
        try:
            raw_head = await asyncio.wait_for(
                client_reader.readuntil(b"\r\n\r\n"),
                timeout=15.0,
            )
            lines = raw_head.split(b"\r\n", 1)
            request_line = lines[0].decode("latin1", errors="replace").strip()
            headers_rest = lines[1] if len(lines) > 1 else b"\r\n"
            parts = request_line.split(" ")
            if len(parts) < 3:
                client_writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                await client_writer.drain()
                return
            method, target, version = parts[0].upper(), parts[1], parts[2]
            if method == "CONNECT":
                await self._handle_connect(target, client_reader, client_writer)
            else:
                await self._handle_http(method, target, version, headers_rest, client_reader, client_writer)
        except Exception as exc:
            self._last_error = str(exc)[:200]
            try:
                client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                await client_writer.drain()
            except Exception:
                pass
        finally:
            self._active_connections = max(0, self._active_connections - 1)
            try:
                client_writer.close()
            except Exception:
                pass


ip_relay = LocalIPRelay()


async def _run_cli() -> None:
    parser = argparse.ArgumentParser(description="Aether Quant Studio 本地轻量 IP 中转服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=17890, help="监听端口，默认 17890")
    parser.add_argument("--upstream", default="", help="可选上游代理 URL，如 http://127.0.0.1:7890")
    args = parser.parse_args()

    st = await ip_relay.start(args.host, args.port, args.upstream)
    print(f"[IP-Relay] 已启动: {st['listen_url']} -> upstream={st['upstream_proxy'] or 'DIRECT'}")
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        await ip_relay.stop()
        print("[IP-Relay] 已停止")


if __name__ == "__main__":
    asyncio.run(_run_cli())
