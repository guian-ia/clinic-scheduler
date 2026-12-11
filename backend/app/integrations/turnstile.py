from __future__ import annotations

from typing import Protocol

import httpx
import structlog

from app.core.errors import ServiceUnavailableError

logger = structlog.get_logger(__name__)

_TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_HTTP_TIMEOUT = httpx.Timeout(connect=2.0, read=5.0, write=2.0, pool=2.0)


class TurnstileVerifier(Protocol):
    """Anti-bot verification port for public portal OTP requests."""

    async def verify(self, *, token: str, remote_ip: str) -> bool: ...


class FakeTurnstileVerifier:
    """Deterministic verifier for development and automated tests."""

    async def verify(self, *, token: str, remote_ip: str) -> bool:
        cleaned = token.strip()
        return bool(cleaned) and cleaned != "invalid-turnstile"


class FailClosedTurnstileVerifier:
    """Fail-closed verifier when TURNSTILE_SECRET is missing in staging/production."""

    async def verify(self, *, token: str, remote_ip: str) -> bool:
        logger.error("turnstile_secret_missing_fail_closed")
        raise ServiceUnavailableError(
            "Verificação antifraude indisponível no momento. Tente novamente em instantes."
        )


class CloudflareTurnstileVerifier:
    """Cloudflare Turnstile siteverify client."""

    def __init__(
        self,
        *,
        secret: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._secret = secret
        self._transport = transport

    async def verify(self, *, token: str, remote_ip: str) -> bool:
        if not token.strip():
            return False
        try:
            async with httpx.AsyncClient(
                timeout=_HTTP_TIMEOUT,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    _TURNSTILE_VERIFY_URL,
                    data={
                        "secret": self._secret,
                        "response": token,
                        "remoteip": remote_ip,
                    },
                )
        except httpx.HTTPError as exc:
            logger.warning(
                "turnstile_http_error",
                error_class=type(exc).__name__,
            )
            raise ServiceUnavailableError(
                "Verificação antifraude indisponível no momento. Tente novamente em instantes."
            ) from exc

        if response.status_code != 200:
            logger.warning("turnstile_non_200", status_code=response.status_code)
            return False

        payload = response.json()
        return bool(isinstance(payload, dict) and payload.get("success") is True)
