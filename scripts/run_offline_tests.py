"""Run pytest in a clean checkout with Python DNS and IP sockets disabled."""

from contextvars import ContextVar
from pathlib import Path
import socket
import sys


ROOT = Path(__file__).resolve().parents[1]
socketpair_active = ContextVar("internal_socketpair", default=False)
original_pair = socket.socketpair
original_connect = socket.socket.connect


def blocked(*args, **kwargs):
    raise OSError("Network disabled for the offline test suite")


def internal_pair(*args, **kwargs):
    # Windows asyncio uses a private loopback TCP pair to wake its event loop.
    token = socketpair_active.set(True)
    try:
        return original_pair(*args, **kwargs)
    finally:
        socketpair_active.reset(token)


def connect(sock, address):
    if socketpair_active.get() and address[0] in ("127.0.0.1", "::1"):
        return original_connect(sock, address)
    return blocked()


def main():
    if (ROOT / "config.json").exists() or (ROOT / ".env").exists():
        raise SystemExit("Start offline tests in a clean tracked-only checkout without local config or .env.")
    socket.socketpair = internal_pair
    socket.getaddrinfo = blocked
    socket.gethostbyname = blocked
    socket.gethostbyname_ex = blocked
    socket.socket.connect = connect
    socket.socket.connect_ex = blocked
    socket.socket.sendto = blocked
    sys.path.insert(0, str(ROOT))
    import pytest

    return pytest.main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
