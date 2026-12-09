from __future__ import annotations

import uuid
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, File, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_tenant_session, require_clinic_permission
from app.core.clock import Clock, get_clock
from app.core.errors import AuthorizationError
from app.core.rbac import Action
from app.core.tenancy import AuthenticatedUser
from app.schemas.clinic import ClinicResponse, ClinicUpdateRequest
from app.services.availability import AvailabilityCache
from app.services.clinic import ClinicService

router = APIRouter(prefix="/clinic", tags=["Clínica"])

_MAX_READ_BYTES = 2 * 1024 * 1024 + 1


def _require_clinic_id(user: AuthenticatedUser) -> uuid.UUID:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    return user.clinic_id


@router.get("", response_model=ClinicResponse, summary="Obter configurações da clínica")
async def get_clinic(
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.CLINIC_SETTINGS_MANAGE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> ClinicResponse:
    clinic_id = _require_clinic_id(user)
    clinic = await ClinicService(session=session, clock=clock).get_clinic(clinic_id)
    return ClinicResponse.model_validate(clinic)


@router.patch(
    "",
    response_model=ClinicResponse,
    summary="Atualizar configurações e branding da clínica",
)
async def update_clinic(
    payload: ClinicUpdateRequest,
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.CLINIC_SETTINGS_MANAGE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> ClinicResponse:
    clinic_id = _require_clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    clinic = await ClinicService(session=session, clock=clock).update_clinic(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    redis_client = getattr(request.app.state, "redis", None)
    redis_arg = redis_client if isinstance(redis_client, aioredis.Redis) else None
    await AvailabilityCache(redis_arg).bump_clinic(clinic_id)
    return ClinicResponse.model_validate(clinic)


@router.post("/logo", response_model=ClinicResponse, summary="Enviar logotipo da clínica")
async def upload_clinic_logo(
    request: Request,
    user: Annotated[
        AuthenticatedUser,
        Depends(require_clinic_permission(Action.CLINIC_SETTINGS_MANAGE)),
    ],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    client_ip: Annotated[str, Depends(get_client_ip)],
    file: Annotated[UploadFile, File(...)],
) -> ClinicResponse:
    clinic_id = _require_clinic_id(user)
    content = await file.read(_MAX_READ_BYTES)
    request_id = getattr(request.state, "request_id", None)
    clinic = await ClinicService(session=session, clock=clock).upload_logo(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        content=content,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    return ClinicResponse.model_validate(clinic)
