from __future__ import annotations

import re
import time

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = structlog.get_logger("app.access")

_PUBLIC_APPT_TOKEN_RE = re.compile(r"^(/api/v1/public/appointments/)([^/]+)(/.*)?$")


def redact_public_path(path: str) -> str:
    """Mask sensitive public appointment tokens in HTTP access logs."""
    match = _PUBLIC_APPT_TOKEN_RE.match(path)
    if match is None:
        return path
    prefix, _token, suffix = match.groups()
    return f"{prefix}<redacted>{suffix or ''}"


class AccessLogMiddleware:
    """Structured HTTP access logger that omits query strings and PII."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            path = redact_public_path(str(scope.get("path", "")))
            method = str(scope.get("method", ""))
            client = scope.get("client")
            client_ip = client[0] if isinstance(client, tuple) and len(client) >= 1 else None

            is_live = path in ("/health/live", "/api/v1/health/live")
            log_fn = logger.debug if is_live else logger.info
            log_fn(
                "http_request",
                method=method,
                path=path,
                status_code=status_code,
                duration_ms=duration_ms,
                client_ip=client_ip,
            )
