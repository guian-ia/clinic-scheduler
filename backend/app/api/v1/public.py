from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_redis_client
from app.core.clock import Clock, get_clock
from app.core.errors import AppError, ProblemDetail
from app.database.session import tenant_sessionmaker
from app.middlewares.rate_limit import SlidingWindowRateLimiter
from app.schemas.appointments import AvailabilityQueryParams, AvailabilityResponse
from app.schemas.public import PublicCatalogResponse, PublicClinicResponse
from app.services.public_portal import PublicPortalService

router = APIRouter(prefix="/public", tags=["Portal Público"])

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
    await limiter.enforce(
        key=f"rl:public:read:{client_ip}",
        max_requests=_PUBLIC_READ_RATE_LIMIT_MAX,
        window_seconds=_PUBLIC_READ_RATE_LIMIT_WINDOW_SECONDS,
    )


def _redis_from_request(request: Request) -> aioredis.Redis | None:
    client = getattr(request.app.state, "redis", None)
    return client if isinstance(client, aioredis.Redis) else None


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
