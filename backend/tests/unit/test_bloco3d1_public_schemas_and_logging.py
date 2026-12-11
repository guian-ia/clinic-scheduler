from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.middlewares.access_log import AccessLogMiddleware, redact_public_path
from app.middlewares.security_headers import SecurityHeadersMiddleware
from app.schemas.public import (
    PublicCatalogResponse,
    PublicClinicResponse,
    PublicProfessionalResponse,
    PublicServiceResponse,
)


def test_public_schemas_allow_only_positive_fields() -> None:
    clinic = PublicClinicResponse(
        slug="vida-plena",
        name="Clínica Vida Plena",
        logo_url=None,
        primary_color="#0f766e",
        timezone="America/Sao_Paulo",
        booking_horizon_days=60,
        min_booking_notice_minutes=60,
        min_cancel_notice_minutes=120,
        slot_step_minutes=15,
    )
    assert clinic.slug == "vida-plena"

    with pytest.raises(ValidationError):
        PublicClinicResponse.model_validate(
            {
                "slug": "vida-plena",
                "name": "Clínica Vida Plena",
                "primary_color": "#0f766e",
                "timezone": "America/Sao_Paulo",
                "booking_horizon_days": 60,
                "min_booking_notice_minutes": 60,
                "min_cancel_notice_minutes": 120,
                "slot_step_minutes": 15,
                "plan_id": str(uuid.uuid4()),
            }
        )

    prof = PublicProfessionalResponse(
        id=uuid.uuid4(),
        display_name="Dra. Ana",
        specialty_id=None,
        registration_number="CRM 12345",
        service_ids=[uuid.uuid4()],
    )
    svc = PublicServiceResponse(
        id=uuid.uuid4(),
        name="Consulta",
        specialty_id=None,
        duration_minutes=30,
        buffer_minutes=5,
        price_cents=20000,
    )
    catalog = PublicCatalogResponse(professionals=[prof], services=[svc])
    assert len(catalog.professionals) == 1
    assert len(catalog.services) == 1

    with pytest.raises(ValidationError):
        PublicProfessionalResponse.model_validate(
            {
                "id": str(uuid.uuid4()),
                "display_name": "Dra. Ana",
                "user_id": str(uuid.uuid4()),
            }
        )


@pytest.mark.parametrize(
    ("raw_path", "expected"),
    [
        (
            "/api/v1/public/appointments/secret-token-256bit",
            "/api/v1/public/appointments/<redacted>",
        ),
        (
            "/api/v1/public/appointments/secret-token-256bit/confirm",
            "/api/v1/public/appointments/<redacted>/confirm",
        ),
        (
            "/api/v1/public/appointments/secret-token-256bit/cancel",
            "/api/v1/public/appointments/<redacted>/cancel",
        ),
        (
            "/api/v1/public/appointments/secret-token-256bit/reschedule",
            "/api/v1/public/appointments/<redacted>/reschedule",
        ),
        (
            "/api/v1/public/appointments/secret-token-256bit/unexpected/nested/seg",
            "/api/v1/public/appointments/<redacted>/unexpected/nested/seg",
        ),
        (
            "/api/v1/public/clinics/vida-plena/catalog",
            "/api/v1/public/clinics/vida-plena/catalog",
        ),
    ],
)
def test_redact_public_path_masks_appointment_tokens(raw_path: str, expected: str) -> None:
    assert redact_public_path(raw_path) == expected


@pytest.mark.asyncio
async def test_access_log_middleware_never_logs_raw_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logged_calls: list[dict[str, object]] = []

    def _capture_info(event: str, **kwargs: object) -> None:
        logged_calls.append({"event": event, **kwargs})

    monkeypatch.setattr("app.middlewares.access_log.logger.info", _capture_info)

    mini_app = FastAPI()
    mini_app.add_middleware(AccessLogMiddleware)

    @mini_app.get("/api/v1/public/appointments/{token}/confirm")
    async def _stub(token: str) -> dict[str, str]:
        return {"ok": "1"}

    secret_token = "tok_super_secret_256_bit_value_xyz"
    async with AsyncClient(transport=ASGITransport(app=mini_app), base_url="http://test") as client:
        resp = await client.get(f"/api/v1/public/appointments/{secret_token}/confirm?foo=bar")
        assert resp.status_code == 200

    assert len(logged_calls) == 1
    assert logged_calls[0]["path"] == "/api/v1/public/appointments/<redacted>/confirm"
    assert secret_token not in str(logged_calls[0])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "expect_no_store"),
    [
        ("/api/v1/public/appointments/abc123", True),
        ("/api/v1/public/clinics/vida-plena/otp", True),
        ("/api/v1/public/clinics/vida-plena/availability", True),
        ("/api/v1/public/clinics/vida-plena", False),
        ("/api/v1/public/clinics/vida-plena/catalog", False),
    ],
)
async def test_security_headers_middleware_public_cache_control_and_referrer(
    path: str,
    expect_no_store: bool,
) -> None:
    mini_app = FastAPI()
    mini_app.add_middleware(SecurityHeadersMiddleware, env="production")

    @mini_app.get(path)
    @mini_app.post(path)
    async def _ok() -> dict[str, bool]:
        return {"ok": True}

    async with AsyncClient(transport=ASGITransport(app=mini_app), base_url="http://test") as client:
        resp = await client.get(path)
        assert resp.headers.get("referrer-policy") == "no-referrer"
        if expect_no_store:
            assert resp.headers.get("cache-control") == "no-store"
        else:
            assert resp.headers.get("cache-control") is None


@pytest.mark.asyncio
async def test_public_rate_limiter_rejects_with_429_when_exceeded() -> None:
    from app.core.errors import RateLimitError
    from app.middlewares.rate_limit import SlidingWindowRateLimiter

    fake_redis = AsyncMock()
    fake_redis.eval = AsyncMock(return_value=[0, 42])
    limiter = SlidingWindowRateLimiter(fake_redis)

    with pytest.raises(RateLimitError) as exc_info:
        await limiter.enforce(
            key="rl:public:read:127.0.0.1",
            max_requests=60,
            window_seconds=60,
        )
    assert exc_info.value.status_code == 429
    assert exc_info.value.headers.get("Retry-After") == "42"


@pytest.mark.asyncio
async def test_public_rate_limiter_fails_closed_503_when_redis_unavailable() -> None:
    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.api.v1.public import _enforce_public_read_rate_limit
    from app.core.errors import ServiceUnavailableError

    fake_redis = AsyncMock()
    fake_redis.eval = AsyncMock(side_effect=RedisConnectionError("Redis offline"))

    with pytest.raises(ServiceUnavailableError) as exc_info:
        await _enforce_public_read_rate_limit(
            client_ip="127.0.0.1",
            redis_client=fake_redis,
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.error_code == "service_unavailable"
