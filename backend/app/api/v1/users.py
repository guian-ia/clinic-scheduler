from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_tenant_session, require_clinic_permission
from app.core.errors import AuthorizationError
from app.core.rbac import Action
from app.core.tenancy import AuthenticatedUser
from app.schemas.common import PaginatedResponse
from app.schemas.users import AllowedClinicRole, UserCreateRequest, UserResponse, UserUpdateRequest
from app.services.users import UserService

router = APIRouter(prefix="/users", tags=["Equipe"])


@router.get("", response_model=PaginatedResponse[UserResponse], summary="Listar equipe da clínica")
async def list_users(
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.USERS_MANAGE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    role: AllowedClinicRole | None = None,
    active: bool | None = None,
) -> PaginatedResponse[UserResponse]:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    items, total = await UserService(session).list_users(
        clinic_id=user.clinic_id,
        limit=limit,
        offset=offset,
        role=role,
        active=active,
    )
    return PaginatedResponse(
        items=[UserResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Criar usuário na equipe da clínica",
)
async def create_user(
    payload: UserCreateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.USERS_MANAGE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> UserResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    created = await UserService(session).create_user(
        clinic_id=user.clinic_id,
        actor_user_id=user.user_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    return UserResponse.model_validate(created)


@router.patch("/{user_id}", response_model=UserResponse, summary="Atualizar usuário da equipe")
async def update_user(
    user_id: uuid.UUID,
    payload: UserUpdateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.USERS_MANAGE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> UserResponse:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    updated = await UserService(session).update_user(
        clinic_id=user.clinic_id,
        actor_user_id=user.user_id,
        target_user_id=user_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    return UserResponse.model_validate(updated)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Desativar usuário da equipe",
)
async def deactivate_user(
    user_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.USERS_MANAGE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> None:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    request_id = getattr(request.state, "request_id", None)
    await UserService(session).deactivate_user(
        clinic_id=user.clinic_id,
        actor_user_id=user.user_id,
        target_user_id=user_id,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
