"""断线自动重连 SSH 反向隧道脚本。

用途：将远程服务器（如香港 VPS 38.76.205.210）的 `127.0.0.1:17890`
反向转发回本机的非受限代理（默认 `127.0.0.1:7890` 或本地中转 `127.0.0.1:17890`），
从而让部署在受限地区的 VPS 也能稳定访问币安合约接口（规避 HTTP 451）。

安全说明：严禁在代码中硬编码密码，请通过 `--password` 或环境变量 `VPS_SSH_PASSWORD` 传入。
"""

from __future__ import annotations

import argparse
import os
import select
import socket
import sys
import threading
import time

import paramiko


def _bridge_channel(chan: paramiko.Channel, local_host: str, local_port: int) -> None:
    sock = socket.socket()
    try:
        sock.settimeout(15.0)
        sock.connect((local_host, local_port))
        sock.settimeout(None)
    except Exception as exc:
        print(f"[Tunnel] 连接本地目标 {local_host}:{local_port} 失败: {exc}", flush=True)
        try:
            chan.close()
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass
        return

    try:
        while True:
            readable, _, _ = select.select([sock, chan], [], [], 30.0)
            if not readable:
                if chan.closed:
                    break
                continue
            if sock in readable:
                data = sock.recv(65536)
                if not data:
                    break
                chan.sendall(data)
            if chan in readable:
                data = chan.recv(65536)
                if not data:
                    break
                sock.sendall(data)
    except Exception:
        pass
    finally:
        for obj in (chan, sock):
            try:
                obj.close()
            except Exception:
                pass


def run_reverse_tunnel(
    host: str,
    port: int,
    user: str,
    password: str,
    remote_port: int,
    local_host: str,
    local_port: int,
) -> None:
    while True:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            print(
                f"[Tunnel] 正在连接 {user}@{host}:{port}，"
                f"建立反向隧道 remote 127.0.0.1:{remote_port} -> local {local_host}:{local_port} ...",
                flush=True,
            )
            client.connect(
                hostname=host,
                port=port,
                username=user,
                password=password,
                timeout=15.0,
                banner_timeout=20.0,
                auth_timeout=20.0,
            )
            transport = client.get_transport()
            if transport is None:
                raise RuntimeError("SSH transport unavailable")
            transport.set_keepalive(20)
            transport.request_port_forward("127.0.0.1", remote_port)
            print(
                f"[Tunnel] 反向隧道已建立！VPS 127.0.0.1:{remote_port} -> {local_host}:{local_port}",
                flush=True,
            )

            while transport.is_active():
                chan = transport.accept(timeout=2.0)
                if chan is None:
                    continue
                t = threading.Thread(
                    target=_bridge_channel,
                    args=(chan, local_host, local_port),
                    daemon=True,
                )
                t.start()
        except KeyboardInterrupt:
            print("[Tunnel] 收到中断信号，退出。", flush=True)
            break
        except Exception as exc:
            print(f"[Tunnel] 连接中断或异常: {exc}，5 秒后自动重连...", flush=True)
        finally:
            try:
                client.close()
            except Exception:
                pass
        time.sleep(5.0)


def main() -> None:
    parser = argparse.ArgumentParser(description="断线重连 SSH 反向隧道（VPS -> 本地代理）")
    parser.add_argument("--host", required=True, help="VPS 公网 IP 或域名")
    parser.add_argument("--port", type=int, default=22, help="SSH 端口，默认 22")
    parser.add_argument("--user", default="root", help="SSH 用户名，默认 root")
    parser.add_argument("--password", default="", help="SSH 密码（留空则读取环境变量 VPS_SSH_PASSWORD）")
    parser.add_argument("--remote-port", type=int, default=17890, help="VPS 本地监听端口，默认 17890")
    parser.add_argument("--local-host", default="127.0.0.1", help="本机目标主机，默认 127.0.0.1")
    parser.add_argument("--local-port", type=int, default=7890, help="本机代理/中转端口，默认 7890")
    args = parser.parse_args()

    password = args.password or os.environ.get("VPS_SSH_PASSWORD", "")
    if not password:
        print("[Tunnel] 错误：请通过 --password 或环境变量 VPS_SSH_PASSWORD 提供密码", file=sys.stderr)
        sys.exit(2)

    run_reverse_tunnel(
        host=args.host,
        port=args.port,
        user=args.user,
        password=password,
        remote_port=args.remote_port,
        local_host=args.local_host,
        local_port=args.local_port,
    )


if __name__ == "__main__":
    main()
