from __future__ import annotations

import re
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import bind_request_context, clear_request_context

_VALID_REQUEST_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{8,64}$")


def _extract_header(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    for header_name, header_value in headers:
        if header_name.lower() == name:
            return header_value.decode("latin-1").strip()
    return None


class RequestIdMiddleware:
    """Propagate or generate a validated X-Request-ID and bind logging context."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers: list[tuple[bytes, bytes]] = list(scope.get("headers", []))
        inbound_id = _extract_header(headers, b"x-request-id")
        request_id = (
            inbound_id
            if inbound_id is not None and _VALID_REQUEST_ID_RE.match(inbound_id)
            else uuid.uuid4().hex
        )

        state: dict[str, Any] = scope.setdefault("state", {})
        state["request_id"] = request_id
        bind_request_context(request_id=request_id)

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                resp_headers = list(message.get("headers", []))
                resp_headers = [
                    (k, v) for k, v in resp_headers if k.lower() != b"x-request-id"
                ]
                resp_headers.append((b"x-request-id", request_id.encode("ascii")))
                message["headers"] = resp_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            clear_request_context()
