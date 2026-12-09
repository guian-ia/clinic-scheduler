from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_tenant_session, require_clinic_permission
from app.core.clock import Clock, get_clock
from app.core.errors import AppError, AuthorizationError
from app.core.rbac import Action, Role, belongs_to_professional
from app.core.tenancy import AuthenticatedUser
from app.schemas.appointments import AvailabilityQueryParams, AvailabilityResponse
from app.services.availability import AvailabilityService

router = APIRouter(prefix="/availability", tags=["Disponibilidade"])


@router.get(
    "",
    response_model=AvailabilityResponse,
    summary="Consultar horários disponíveis para agendamento",
)
async def get_availability(
    request: Request,
    professional_id: uuid.UUID,
    service_id: uuid.UUID,
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.CATALOG_READ)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> AvailabilityResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    if user.role == Role.PROFESSIONAL and not belongs_to_professional(user, professional_id):
        raise AuthorizationError("Profissional só pode consultar a própria disponibilidade.")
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

    redis_client = getattr(request.app.state, "redis", None)
    redis_arg = redis_client if isinstance(redis_client, aioredis.Redis) else None

    return await AvailabilityService(
        session=session,
        clock=clock,
        redis=redis_arg,
    ).get_availability(clinic_id=user.clinic_id, query=query)
