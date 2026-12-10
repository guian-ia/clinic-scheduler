from __future__ import annotations

from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_tenant_session, require_clinic_permission
from app.core.clock import Clock, get_booking_clock
from app.core.errors import AuthorizationError, ProblemDetail
from app.core.rbac import Action
from app.core.tenancy import AuthenticatedUser
from app.schemas.appointments import AppointmentCreateRequest, AppointmentResponse
from app.services.availability import AvailabilityCache
from app.services.bookings import BookingService

router = APIRouter(prefix="/appointments", tags=["Agendamentos"])


def _redis_from_request(request: Request) -> aioredis.Redis | None:
    client = getattr(request.app.state, "redis", None)
    return client if isinstance(client, aioredis.Redis) else None


@router.post(
    "",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        403: {"model": ProblemDetail, "description": "Sem permissão ou clínica suspensa"},
        404: {"model": ProblemDetail, "description": "Recurso não encontrado na clínica"},
        409: {
            "model": ProblemDetail,
            "description": "Horário indisponível ou conflito de idempotência",
        },
        422: {"model": ProblemDetail, "description": "Regra de agendamento ou payload inválido"},
    },
    summary="Criar agendamento clínico",
)
async def create_appointment(
    payload: AppointmentCreateRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.APPOINTMENTS_CREATE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_booking_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", min_length=1, max_length=128),
    ] = None,
) -> AppointmentResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    result = await BookingService(session=session, clock=clock).create_appointment(
        user=user,
        payload=payload,
        idempotency_key=idempotency_key,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_clinic(user.clinic_id)
    return result
