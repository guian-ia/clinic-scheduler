from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Annotated

import redis.asyncio as aioredis
import structlog
from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_redis_client
from app.config.settings import Settings, get_settings
from app.core.clock import Clock, get_booking_clock, get_clock
from app.core.errors import AppError, ProblemDetail, ServiceUnavailableError
from app.database.session import tenant_sessionmaker
from app.integrations.notifications import FakeNotificationAdapter, NotificationPort
from app.integrations.turnstile import (
    CloudflareTurnstileVerifier,
    FailClosedTurnstileVerifier,
    FakeTurnstileVerifier,
    TurnstileVerifier,
)
from app.integrations.whatsapp import WhatsAppOtpAdapter
from app.middlewares.rate_limit import SlidingWindowRateLimiter
from app.schemas.appointments import AvailabilityQueryParams, AvailabilityResponse
from app.schemas.public import (
    PublicAppointmentCreateRequest,
    PublicAppointmentCreateResponse,
    PublicCatalogResponse,
    PublicClinicResponse,
    PublicOtpRequest,
    PublicOtpResponse,
)
from app.services.availability import AvailabilityCache
from app.services.public_portal import PublicPortalService

router = APIRouter(prefix="/public", tags=["Portal Público"])
logger = structlog.get_logger(__name__)

_PUBLIC_READ_RATE_LIMIT_MAX = 60
_PUBLIC_READ_RATE_LIMIT_WINDOW_SECONDS = 60


async def _get_public_tenant_session() -> AsyncIterator[AsyncSession]:
    """Open a read/write transaction under app_user (RLS enforced after slug resolution)."""
    async with tenant_sessionmaker() as session, session.begin():
        yield session


async def _enforce_public_read_rate_limit(
    client_ip: Annotated[str, Depends(get_client_ip)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis_client)],
) -> None:
    limiter = SlidingWindowRateLimiter(redis_client)
    try:
        await limiter.enforce(
            key=f"rl:public:read:{client_ip}",
            max_requests=_PUBLIC_READ_RATE_LIMIT_MAX,
            window_seconds=_PUBLIC_READ_RATE_LIMIT_WINDOW_SECONDS,
        )
    except ServiceUnavailableError:
        logger.warning("public_read_rate_limit_fail_open_redis_unavailable")
        return


def _redis_from_request(request: Request) -> aioredis.Redis | None:
    client = getattr(request.app.state, "redis", None)
    return client if isinstance(client, aioredis.Redis) else None


def get_turnstile_verifier(
    settings: Annotated[Settings, Depends(get_settings)],
) -> TurnstileVerifier:
    secret = settings.TURNSTILE_SECRET.get_secret_value().strip()
    if settings.ENV in ("development", "test"):
        return (
            CloudflareTurnstileVerifier(secret=secret)
            if secret
            else FakeTurnstileVerifier()
        )
    if not secret:
        return FailClosedTurnstileVerifier()
    return CloudflareTurnstileVerifier(secret=secret)


def get_notification_port(
    settings: Annotated[Settings, Depends(get_settings)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis_client)],
) -> NotificationPort:
    if settings.ENV in ("development", "test"):
        return FakeNotificationAdapter(env=settings.ENV, redis_client=redis_client)
    return WhatsAppOtpAdapter(
        phone_number_id=settings.WHATSAPP_PHONE_NUMBER_ID,
        access_token=settings.WHATSAPP_ACCESS_TOKEN.get_secret_value(),
        template_name=settings.WHATSAPP_OTP_TEMPLATE_NAME,
        language_code=settings.WHATSAPP_OTP_LANGUAGE,
        base_url=settings.WHATSAPP_API_BASE_URL,
    )


@router.get(
    "/clinics/{slug}",
    response_model=PublicClinicResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Clínica indisponível"},
        404: {"model": ProblemDetail, "description": "Clínica não encontrada"},
        429: {"model": ProblemDetail, "description": "Limite de requisições excedido"},
    },
    summary="Obter dados públicos da clínica por slug",
)
async def get_public_clinic(
    slug: str,
    request: Request,
    _rl: Annotated[None, Depends(_enforce_public_read_rate_limit)],
    session: Annotated[AsyncSession, Depends(_get_public_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> PublicClinicResponse:
    return await PublicPortalService(
        session=session,
        clock=clock,
        redis=_redis_from_request(request),
    ).get_clinic_info(slug)


@router.get(
    "/clinics/{slug}/catalog",
    response_model=PublicCatalogResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Clínica indisponível"},
        404: {"model": ProblemDetail, "description": "Clínica não encontrada"},
        429: {"model": ProblemDetail, "description": "Limite de requisições excedido"},
    },
    summary="Listar serviços e profissionais públicos da clínica",
)
async def get_public_catalog(
    slug: str,
    request: Request,
    _rl: Annotated[None, Depends(_enforce_public_read_rate_limit)],
    session: Annotated[AsyncSession, Depends(_get_public_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> PublicCatalogResponse:
    return await PublicPortalService(
        session=session,
        clock=clock,
        redis=_redis_from_request(request),
    ).get_catalog(slug)


@router.get(
    "/clinics/{slug}/availability",
    response_model=AvailabilityResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Clínica indisponível"},
        404: {"model": ProblemDetail, "description": "Clínica ou recurso não encontrado"},
        422: {"model": ProblemDetail, "description": "Parâmetros de disponibilidade inválidos"},
        429: {"model": ProblemDetail, "description": "Limite de requisições excedido"},
    },
    summary="Consultar disponibilidade pública de horários",
)
async def get_public_availability(
    slug: str,
    request: Request,
    professional_id: uuid.UUID,
    service_id: uuid.UUID,
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    _rl: Annotated[None, Depends(_enforce_public_read_rate_limit)],
    session: Annotated[AsyncSession, Depends(_get_public_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> AvailabilityResponse:
    try:
        query = AvailabilityQueryParams(
            professional_id=professional_id,
            service_id=service_id,
            date_from=date_from,
            date_to=date_to,
        )
    except ValidationError as exc:
        raise AppError(
            str(exc.errors()[0].get("msg", "Parâmetros de disponibilidade inválidos.")),
            status_code=422,
            error_code="validation_error",
            title="Parâmetros inválidos",
        ) from exc

    return await PublicPortalService(
        session=session,
        clock=clock,
        redis=_redis_from_request(request),
    ).get_availability(slug=slug, query=query)


@router.post(
    "/clinics/{slug}/otp",
    response_model=PublicOtpResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        403: {"model": ProblemDetail, "description": "Clínica indisponível ou captcha inválido"},
        404: {"model": ProblemDetail, "description": "Clínica não encontrada"},
        429: {"model": ProblemDetail, "description": "Limite de requisições excedido"},
        503: {"model": ProblemDetail, "description": "Canal de envio ou Redis indisponível"},
    },
    summary="Solicitar código OTP de 6 dígitos para agendamento público",
)
async def request_public_otp(
    slug: str,
    payload: PublicOtpRequest,
    request: Request,
    client_ip: Annotated[str, Depends(get_client_ip)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis_client)],
    session: Annotated[AsyncSession, Depends(_get_public_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    settings: Annotated[Settings, Depends(get_settings)],
    turnstile: Annotated[TurnstileVerifier, Depends(get_turnstile_verifier)],
    notifications: Annotated[NotificationPort, Depends(get_notification_port)],
) -> PublicOtpResponse:
    return await PublicPortalService(
        session=session,
        clock=clock,
        redis=redis_client,
    ).request_otp(
        slug=slug,
        payload=payload,
        client_ip=client_ip,
        settings=settings,
        turnstile=turnstile,
        notifications=notifications,
    )


@router.post(
    "/clinics/{slug}/appointments",
    response_model=PublicAppointmentCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        402: {"model": ProblemDetail, "description": "Limite mensal do plano atingido"},
        403: {"model": ProblemDetail, "description": "Clínica indisponível"},
        404: {"model": ProblemDetail, "description": "Clínica ou recurso não encontrado"},
        409: {"model": ProblemDetail, "description": "Horário indisponível"},
        422: {"model": ProblemDetail, "description": "OTP inválido/expirado ou regra violada"},
        429: {"model": ProblemDetail, "description": "Limite de requisições excedido"},
        503: {"model": ProblemDetail, "description": "Redis indisponível"},
    },
    summary="Criar agendamento público com validação atômica de OTP",
)
async def create_public_appointment(
    slug: str,
    payload: PublicAppointmentCreateRequest,
    request: Request,
    client_ip: Annotated[str, Depends(get_client_ip)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis_client)],
    session: Annotated[AsyncSession, Depends(_get_public_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    booking_clock: Annotated[Clock, Depends(get_booking_clock)],
    settings: Annotated[Settings, Depends(get_settings)],
    notifications: Annotated[NotificationPort, Depends(get_notification_port)],
) -> PublicAppointmentCreateResponse:
    request_id = getattr(request.state, "request_id", None)
    resp, raw_token, clinic_id, _patient_id = await PublicPortalService(
        session=session,
        clock=clock,
        redis=redis_client,
    ).create_public_appointment(
        slug=slug,
        payload=payload,
        client_ip=client_ip,
        user_agent=request.headers.get("user-agent"),
        request_id=str(request_id) if request_id is not None else None,
        settings=settings,
        booking_clock=booking_clock,
    )
    await session.commit()
    await AvailabilityCache(redis_client).bump_professional(clinic_id, resp.professional_id)
    await notifications.notify_appointment_created(
        clinic_id=clinic_id,
        appointment_id=resp.id,
        patient_phone_e164=payload.phone_e164,
        patient_email=str(payload.email) if payload.email is not None else None,
        raw_token=raw_token,
    )
    return resp
