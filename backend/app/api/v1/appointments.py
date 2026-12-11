from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Header, Query, Request, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_tenant_session, require_clinic_permission
from app.core.appointments import AppointmentStatus
from app.core.clock import Clock, get_booking_clock
from app.core.errors import AppError, AuthorizationError, ProblemDetail
from app.core.rbac import Action
from app.core.tenancy import AuthenticatedUser
from app.schemas.appointments import (
    AppointmentCancelRequest,
    AppointmentCreateRequest,
    AppointmentDetailResponse,
    AppointmentListQuery,
    AppointmentReadResponse,
    AppointmentRescheduleRequest,
    AppointmentResponse,
    AppointmentStatusUpdateRequest,
)
from app.schemas.common import PaginatedResponse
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


@router.get(
    "",
    response_model=PaginatedResponse[AppointmentReadResponse],
    responses={
        403: {"model": ProblemDetail, "description": "Sem permissão ou clínica suspensa"},
        422: {"model": ProblemDetail, "description": "Parâmetros de filtro inválidos"},
    },
    summary="Listar agendamentos da clínica",
)
async def list_appointments(
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.APPOINTMENTS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_booking_clock)],
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    professional_id: uuid.UUID | None = None,
    patient_id: uuid.UUID | None = None,
    status_filter: Annotated[AppointmentStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedResponse[AppointmentReadResponse]:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    try:
        query = AppointmentListQuery(
            date_from=date_from,
            date_to=date_to,
            professional_id=professional_id,
            patient_id=patient_id,
            status=status_filter,
            limit=limit,
            offset=offset,
        )
    except ValidationError as exc:
        raise AppError(
            str(exc.errors()[0].get("msg", "Parâmetros de consulta inválidos.")),
            status_code=422,
            error_code="invalid_date_range",
            title="Parâmetros inválidos",
        ) from exc

    items, total = await BookingService(session=session, clock=clock).list_appointments(
        user=user,
        query=query,
    )
    return PaginatedResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/{appointment_id}",
    response_model=AppointmentDetailResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Sem permissão ou clínica suspensa"},
        404: {"model": ProblemDetail, "description": "Agendamento não encontrado"},
    },
    summary="Detalhar agendamento clínico",
)
async def get_appointment(
    appointment_id: uuid.UUID,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.APPOINTMENTS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_booking_clock)],
) -> AppointmentDetailResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    return await BookingService(session=session, clock=clock).get_appointment(
        user=user,
        appointment_id=appointment_id,
    )


@router.post(
    "/{appointment_id}/status",
    response_model=AppointmentResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Sem permissão ou clínica suspensa"},
        404: {"model": ProblemDetail, "description": "Agendamento não encontrado"},
        422: {"model": ProblemDetail, "description": "Transição ou motivo inválido"},
    },
    summary="Alterar status do agendamento",
)
async def transition_appointment_status(
    appointment_id: uuid.UUID,
    payload: AppointmentStatusUpdateRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.APPOINTMENTS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_booking_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> AppointmentResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    result, should_invalidate = await BookingService(
        session=session, clock=clock
    ).transition_status(
        user=user,
        appointment_id=appointment_id,
        to_status=payload.to_status,
        reason=payload.reason,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    if should_invalidate:
        await AvailabilityCache(_redis_from_request(request)).bump_professional(
            user.clinic_id, result.professional_id
        )
    return result


@router.post(
    "/{appointment_id}/cancel",
    response_model=AppointmentResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Sem permissão ou clínica suspensa"},
        404: {"model": ProblemDetail, "description": "Agendamento não encontrado"},
        422: {"model": ProblemDetail, "description": "Cancelamento não permitido ou sem motivo"},
    },
    summary="Cancelar agendamento clínico",
)
async def cancel_appointment(
    appointment_id: uuid.UUID,
    payload: AppointmentCancelRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.APPOINTMENTS_CANCEL)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_booking_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> AppointmentResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    result, should_invalidate = await BookingService(
        session=session, clock=clock
    ).transition_status(
        user=user,
        appointment_id=appointment_id,
        to_status=AppointmentStatus.CANCELADO,
        reason=payload.reason,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    if should_invalidate:
        await AvailabilityCache(_redis_from_request(request)).bump_professional(
            user.clinic_id, result.professional_id
        )
    return result


@router.post(
    "/{appointment_id}/reschedule",
    response_model=AppointmentResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Sem permissão ou clínica suspensa"},
        404: {"model": ProblemDetail, "description": "Agendamento ou sala não encontrada"},
        409: {"model": ProblemDetail, "description": "Conflito de horário ou bloqueio"},
        422: {"model": ProblemDetail, "description": "Regra de reagendamento violada"},
    },
    summary="Reagendar consulta",
)
async def reschedule_appointment(
    appointment_id: uuid.UUID,
    payload: AppointmentRescheduleRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.APPOINTMENTS_RESCHEDULE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_booking_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> AppointmentResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    result = await BookingService(session=session, clock=clock).reschedule_appointment(
        user=user,
        appointment_id=appointment_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_professional(
        user.clinic_id, result.professional_id
    )
    return result


@router.post(
    "/{appointment_id}/check-in",
    response_model=AppointmentResponse,
    responses={
        403: {"model": ProblemDetail, "description": "Sem permissão ou clínica suspensa"},
        404: {"model": ProblemDetail, "description": "Agendamento não encontrado"},
        422: {"model": ProblemDetail, "description": "Transição inválida para check-in"},
    },
    summary="Realizar check-in do agendamento",
)
async def check_in_appointment(
    appointment_id: uuid.UUID,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.APPOINTMENTS_CHECK_IN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_booking_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> AppointmentResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    result, should_invalidate = await BookingService(
        session=session, clock=clock
    ).transition_status(
        user=user,
        appointment_id=appointment_id,
        to_status=AppointmentStatus.AGUARDANDO_ATENDIMENTO,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    if should_invalidate:
        await AvailabilityCache(_redis_from_request(request)).bump_professional(
            user.clinic_id, result.professional_id
        )
    return result
