"""Loopback Host, Origin & per-boot CSRF/session token security (SEC-002, SEC-003).

Protects FastAPI HTTP and WebSocket (/ws/live) endpoints against:
- DNS rebinding (Host header allowlist)
- Cross-origin browser attacks (CORS/Origin rejection + Sec-Fetch-Site check)
- Cross-site request forgery on mutating endpoints & WS (per-boot random token)
"""

from __future__ import annotations

import json
import secrets
from urllib.parse import parse_qs

from starlette.types import ASGIApp, Message, Receive, Scope, Send

ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        "127.0.0.1:8000",
        "localhost:8000",
        "127.0.0.1",
        "localhost",
    }
)

ALLOWED_ORIGINS: frozenset[str] = frozenset(
    {
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    }
)


def build_loopback_allowlists(port: int) -> tuple[frozenset[str], frozenset[str]]:
    """Build Host and Origin allowlists supporting configured bind_port (P2-03)."""
    hosts = ALLOWED_HOSTS | {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = ALLOWED_ORIGINS | {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    return hosts, origins

_MUTATING_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SESSION_HEADER = "x-quantpulse-token"


def generate_session_token() -> str:
    """Create a cryptographically random per-boot CSRF/session token (SEC-002)."""
    return secrets.token_urlsafe(32)


def verify_session_token(provided: str | None, expected: str) -> bool:
    """Constant-time token verification."""
    if not provided or not expected:
        return False
    return secrets.compare_digest(provided, expected)


def _extract_headers(scope: Scope) -> dict[str, str]:
    return {
        k.decode("latin-1").lower(): v.decode("latin-1")
        for k, v in scope.get("headers", [])
    }


async def _send_json_error(send: Send, status_code: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _reject_websocket(send: Send) -> None:
    await send({"type": "websocket.close", "code": 1008, "reason": "Unauthorized origin or token"})


class LoopbackSecurityMiddleware:
    """Pure ASGI middleware enforcing SEC-002 across HTTP and WebSocket scopes."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        session_token: str,
        allowed_hosts: frozenset[str] = ALLOWED_HOSTS,
        allowed_origins: frozenset[str] = ALLOWED_ORIGINS,
    ) -> None:
        self._app = app
        self._session_token = session_token
        self._allowed_hosts = allowed_hosts
        self._allowed_origins = allowed_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in ("http", "websocket"):
            await self._app(scope, receive, send)
            return

        headers = _extract_headers(scope)
        host = headers.get("host", "").strip().lower()
        origin = headers.get("origin", "").strip().lower()
        sec_fetch_site = headers.get("sec-fetch-site", "").strip().lower()

        # 1. Host header allowlist (DNS rebinding defense)
        if host not in self._allowed_hosts:
            if scope_type == "websocket":
                await _reject_websocket(send)
            else:
                await _send_json_error(send, 403, f"Forbidden Host header: {host!r}")
            return

        # 2. Cross-origin / cross-site rejection
        if origin and origin not in self._allowed_origins:
            if scope_type == "websocket":
                await _reject_websocket(send)
            else:
                await _send_json_error(send, 403, f"Forbidden Origin header: {origin!r}")
            return

        if sec_fetch_site == "cross-site":
            if scope_type == "websocket":
                await _reject_websocket(send)
            else:
                await _send_json_error(send, 403, "Cross-site requests are forbidden.")
            return

        # 3. Per-boot CSRF/session token on mutating HTTP requests
        if scope_type == "http":
            method = str(scope.get("method", "GET")).upper()
            if method in _MUTATING_METHODS:
                provided = headers.get(SESSION_HEADER)
                if not verify_session_token(provided, self._session_token):
                    await _send_json_error(
                        send, 403, "Missing or invalid X-QuantPulse-Token."
                    )
                    return

            async def _add_security_headers(message: Message) -> None:
                if message["type"] == "http.response.start":
                    hdrs = list(message.get("headers", []))
                    hdrs.extend(
                        [
                            (b"x-content-type-options", b"nosniff"),
                            (b"x-frame-options", b"DENY"),
                            (b"referrer-policy", b"no-referrer"),
                        ]
                    )
                    message["headers"] = hdrs
                await send(message)

            await self._app(scope, receive, _add_security_headers)
            return

        # 4. WebSocket token verification (?token= or header)
        query_bytes: bytes = scope.get("query_string", b"")
        parsed_qs = parse_qs(query_bytes.decode("latin-1"))
        token_list = parsed_qs.get("token")
        token_param = token_list[0] if token_list else None
        header_token = headers.get(SESSION_HEADER)
        if not verify_session_token(token_param or header_token, self._session_token):
            await _reject_websocket(send)
            return

        await self._app(scope, receive, send)
