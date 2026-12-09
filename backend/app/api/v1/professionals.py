from __future__ import annotations

import uuid
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_tenant_session, require_clinic_permission
from app.core.errors import AuthorizationError
from app.core.rbac import Action, Role, authorize, belongs_to_professional
from app.core.tenancy import AuthenticatedUser
from app.schemas.common import PaginatedResponse
from app.schemas.professionals import (
    ProfessionalCreateRequest,
    ProfessionalResponse,
    ProfessionalServicesPutRequest,
    ProfessionalServicesResponse,
    ProfessionalUpdateRequest,
    ScheduleBlockCreateRequest,
    ScheduleBlockResponse,
    WorkingHourResponse,
    WorkingHoursPutRequest,
)
from app.services.availability import AvailabilityCache
from app.services.professionals import ProfessionalService

router = APIRouter(prefix="/professionals", tags=["Profissionais"])


def _clinic_id(user: AuthenticatedUser) -> uuid.UUID:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    return user.clinic_id


def _redis_from_request(request: Request) -> aioredis.Redis | None:
    client = getattr(request.app.state, "redis", None)
    return client if isinstance(client, aioredis.Redis) else None


def _enforce_professional_own_scope(
    user: AuthenticatedUser,
    professional_id: uuid.UUID,
) -> None:
    if user.role == Role.PROFESSIONAL and not belongs_to_professional(user, professional_id):
        raise AuthorizationError("Profissional só pode acessar seus próprios recursos.")


@router.get(
    "",
    response_model=PaginatedResponse[ProfessionalResponse],
    summary="Listar profissionais da clínica",
)
async def list_professionals(
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PROFESSIONALS_READ)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    specialty_id: uuid.UUID | None = None,
    active: bool | None = None,
) -> PaginatedResponse[ProfessionalResponse]:
    items, total = await ProfessionalService(session).list_professionals(
        clinic_id=_clinic_id(user),
        limit=limit,
        offset=offset,
        specialty_id=specialty_id,
        active=active,
    )
    return PaginatedResponse(
        items=[ProfessionalResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=ProfessionalResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Criar profissional",
)
async def create_professional(
    payload: ProfessionalCreateRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PROFESSIONALS_WRITE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> ProfessionalResponse:
    request_id = getattr(request.state, "request_id", None)
    created = await ProfessionalService(session).create_professional(
        clinic_id=_clinic_id(user),
        actor_user_id=user.user_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    return ProfessionalResponse.model_validate(created)


@router.get(
    "/{professional_id}",
    response_model=ProfessionalResponse,
    summary="Detalhar profissional",
)
async def get_professional(
    professional_id: uuid.UUID,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PROFESSIONALS_READ)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
) -> ProfessionalResponse:
    prof = await ProfessionalService(session).get_professional(_clinic_id(user), professional_id)
    return ProfessionalResponse.model_validate(prof)


@router.patch(
    "/{professional_id}",
    response_model=ProfessionalResponse,
    summary="Atualizar profissional",
)
async def update_professional(
    professional_id: uuid.UUID,
    payload: ProfessionalUpdateRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PROFESSIONALS_WRITE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> ProfessionalResponse:
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    updated = await ProfessionalService(session).update_professional(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        professional_id=professional_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_professional(
        clinic_id, professional_id
    )
    return ProfessionalResponse.model_validate(updated)


@router.delete(
    "/{professional_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Desativar profissional",
)
async def deactivate_professional(
    professional_id: uuid.UUID,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PROFESSIONALS_WRITE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> None:
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    await ProfessionalService(session).deactivate_professional(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        professional_id=professional_id,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_professional(
        clinic_id, professional_id
    )


@router.put(
    "/{professional_id}/services",
    response_model=ProfessionalServicesResponse,
    summary="Vincular serviços ao profissional",
)
async def put_professional_services(
    professional_id: uuid.UUID,
    payload: ProfessionalServicesPutRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.PROFESSIONALS_WRITE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> ProfessionalServicesResponse:
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    service_ids = await ProfessionalService(session).set_services(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        professional_id=professional_id,
        service_ids=payload.service_ids,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_professional(
        clinic_id, professional_id
    )
    return ProfessionalServicesResponse(professional_id=professional_id, service_ids=service_ids)


@router.get(
    "/{professional_id}/working-hours",
    response_model=list[WorkingHourResponse],
    summary="Consultar expediente do profissional",
)
async def get_working_hours(
    professional_id: uuid.UUID,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.WORKING_HOURS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
) -> list[WorkingHourResponse]:
    _enforce_professional_own_scope(user, professional_id)
    rows = await ProfessionalService(session).list_working_hours(_clinic_id(user), professional_id)
    return [WorkingHourResponse.model_validate(item) for item in rows]


@router.put(
    "/{professional_id}/working-hours",
    response_model=list[WorkingHourResponse],
    summary="Definir expediente semanal do profissional",
)
async def put_working_hours(
    professional_id: uuid.UUID,
    payload: WorkingHoursPutRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.WORKING_HOURS_WRITE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> list[WorkingHourResponse]:
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    rows = await ProfessionalService(session).replace_working_hours(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        professional_id=professional_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_professional(
        clinic_id, professional_id
    )
    return [WorkingHourResponse.model_validate(item) for item in rows]


@router.get(
    "/{professional_id}/blocks",
    response_model=PaginatedResponse[ScheduleBlockResponse],
    summary="Listar bloqueios de agenda do profissional",
)
async def list_schedule_blocks(
    professional_id: uuid.UUID,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.WORKING_HOURS_READ_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedResponse[ScheduleBlockResponse]:
    _enforce_professional_own_scope(user, professional_id)
    items, total = await ProfessionalService(session).list_blocks(
        clinic_id=_clinic_id(user),
        professional_id=professional_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[ScheduleBlockResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{professional_id}/blocks",
    response_model=ScheduleBlockResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Criar bloqueio de agenda",
)
async def create_schedule_block(
    professional_id: uuid.UUID,
    payload: ScheduleBlockCreateRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.SCHEDULE_BLOCKS_WRITE_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> ScheduleBlockResponse:
    if not authorize(user, Action.SCHEDULE_BLOCKS_WRITE_ANY):
        _enforce_professional_own_scope(user, professional_id)
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    block = await ProfessionalService(session).create_block(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        professional_id=professional_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_professional(
        clinic_id, professional_id
    )
    return ScheduleBlockResponse.model_validate(block)


@router.delete(
    "/{professional_id}/blocks/{block_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remover bloqueio de agenda",
)
async def delete_schedule_block(
    professional_id: uuid.UUID,
    block_id: uuid.UUID,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.SCHEDULE_BLOCKS_WRITE_OWN)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> None:
    if not authorize(user, Action.SCHEDULE_BLOCKS_WRITE_ANY):
        _enforce_professional_own_scope(user, professional_id)
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    await ProfessionalService(session).delete_block(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        professional_id=professional_id,
        block_id=block_id,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_professional(
        clinic_id, professional_id
    )
