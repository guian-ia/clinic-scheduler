from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class SecurityHeadersMiddleware:
    """Attach defensive HTTP security headers on every response."""

    def __init__(self, app: ASGIApp, *, env: str) -> None:
        self.app = app
        self.enable_hsts = env in ("staging", "production")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        is_docs_route = path in ("/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json")

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}

                defaults: list[tuple[bytes, bytes]] = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                ]
                if self.enable_hsts:
                    defaults.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )
                if not is_docs_route:
                    defaults.append(
                        (
                            b"content-security-policy",
                            b"default-src 'none'; frame-ancestors 'none'",
                        )
                    )
                is_sensitive_public = path.startswith(
                    "/api/v1/public/appointments/"
                ) or (
                    path.startswith("/api/v1/public/clinics/")
                    and (path.endswith("/otp") or path.endswith("/availability"))
                )
                if (
                    path.startswith("/api/") and not path.startswith("/api/v1/public/")
                ) or is_sensitive_public:
                    defaults.append((b"cache-control", b"no-store"))

                for key, val in defaults:
                    if key not in existing:
                        headers.append((key, val))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_security_headers)
