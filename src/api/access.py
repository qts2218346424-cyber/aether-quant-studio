"""Default-local API access and explicit authentication for browser/remote access."""

import base64
import hmac
import ipaddress
import os
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse


def _loopback(address):
    if address == "localhost":
        return True
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _authority(url):
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            return None
        return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return None


def _authenticated(header, password):
    if not password:
        return False
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "basic":
        try:
            username, _, provided = base64.b64decode(value, validate=True).decode("utf-8").partition(":")
        except (ValueError, UnicodeError):
            return False
        return username == "aether" and hmac.compare_digest(provided.encode(), password.encode())
    return scheme.lower() == "bearer" and hmac.compare_digest(value.encode(), password.encode())


class WorkbenchAccess:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        scheme = scope.get("scheme", "http").replace("wss", "https").replace("ws", "http")
        target = _authority(f"{scheme}://{headers.get('host', '')}")
        client = scope.get("client")
        local = bool(client and _loopback(client[0]) and target and _loopback(target[1]))
        password = os.environ.get("AETHER_WORKBENCH_PASSWORD", "")
        allowed = bool(target) and (
            _authenticated(headers.get("authorization", ""), password) if password else local
        )
        origin = headers.get("origin")
        if origin is not None and (not target or _authority(origin) != target):
            return await self._reject(scope, receive, send, 403)
        if not allowed:
            return await self._reject(scope, receive, send, 401)
        return await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope, receive, send, status):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            header = {"WWW-Authenticate": 'Basic realm="Aether Workbench"'} if status == 401 else {}
            response = JSONResponse({"ok": False, "error": "Workbench access denied"}, status, header)
            await response(scope, receive, send)
