from __future__ import annotations

import uuid
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_tenant_session, require_clinic_permission
from app.core.errors import AuthorizationError
from app.core.rbac import Action
from app.core.tenancy import AuthenticatedUser
from app.models import InsurancePlan, Room, Specialty
from app.schemas.catalog import (
    NamedCatalogCreateRequest,
    NamedCatalogResponse,
    NamedCatalogUpdateRequest,
    ServiceCreateRequest,
    ServiceResponse,
    ServiceUpdateRequest,
)
from app.schemas.common import PaginatedResponse
from app.services.availability import AvailabilityCache
from app.services.catalog import CatalogService

router = APIRouter(tags=["Catálogo"])


def _clinic_id(user: AuthenticatedUser) -> uuid.UUID:
    if user.clinic_id is None:
        raise AuthorizationError("Usuário não está vinculado a uma clínica.")
    return user.clinic_id


def _redis_from_request(request: Request) -> aioredis.Redis | None:
    client = getattr(request.app.state, "redis", None)
    return client if isinstance(client, aioredis.Redis) else None


def _register_named_routes[ModelT: (Specialty, Room, InsurancePlan)](
    prefix: str,
    model: type[ModelT],
    label: str,
) -> None:
    @router.get(
        prefix,
        response_model=PaginatedResponse[NamedCatalogResponse],
        summary=f"Listar {label}",
    )
    async def _list(
        user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.CATALOG_READ))],
        session: Annotated[AsyncSession, Depends(get_tenant_session)],
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
        active: bool | None = None,
    ) -> PaginatedResponse[NamedCatalogResponse]:
        items, total = await CatalogService(session).list_named(
            model,
            clinic_id=_clinic_id(user),
            limit=limit,
            offset=offset,
            active=active,
        )
        return PaginatedResponse(
            items=[NamedCatalogResponse.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    @router.post(
        prefix,
        response_model=NamedCatalogResponse,
        status_code=status.HTTP_201_CREATED,
        summary=f"Criar {label}",
    )
    async def _create(
        payload: NamedCatalogCreateRequest,
        request: Request,
        user: Annotated[
            AuthenticatedUser,
            Depends(require_clinic_permission(Action.CATALOG_WRITE)),
        ],
        session: Annotated[AsyncSession, Depends(get_tenant_session)],
        client_ip: Annotated[str, Depends(get_client_ip)],
    ) -> NamedCatalogResponse:
        request_id = getattr(request.state, "request_id", None)
        created = await CatalogService(session).create_named(
            model,
            clinic_id=_clinic_id(user),
            actor_user_id=user.user_id,
            payload=payload,
            ip=client_ip,
            request_id=str(request_id) if request_id is not None else None,
        )
        return NamedCatalogResponse.model_validate(created)

    @router.get(
        f"{prefix}/{{item_id}}",
        response_model=NamedCatalogResponse,
        summary=f"Detalhar {label}",
    )
    async def _get(
        item_id: uuid.UUID,
        user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.CATALOG_READ))],
        session: Annotated[AsyncSession, Depends(get_tenant_session)],
    ) -> NamedCatalogResponse:
        row = await CatalogService(session).get_named(model, _clinic_id(user), item_id)
        return NamedCatalogResponse.model_validate(row)

    @router.patch(
        f"{prefix}/{{item_id}}",
        response_model=NamedCatalogResponse,
        summary=f"Atualizar {label}",
    )
    async def _update(
        item_id: uuid.UUID,
        payload: NamedCatalogUpdateRequest,
        request: Request,
        user: Annotated[
            AuthenticatedUser,
            Depends(require_clinic_permission(Action.CATALOG_WRITE)),
        ],
        session: Annotated[AsyncSession, Depends(get_tenant_session)],
        client_ip: Annotated[str, Depends(get_client_ip)],
    ) -> NamedCatalogResponse:
        request_id = getattr(request.state, "request_id", None)
        updated = await CatalogService(session).update_named(
            model,
            clinic_id=_clinic_id(user),
            actor_user_id=user.user_id,
            item_id=item_id,
            payload=payload,
            ip=client_ip,
            request_id=str(request_id) if request_id is not None else None,
        )
        return NamedCatalogResponse.model_validate(updated)

    @router.delete(
        f"{prefix}/{{item_id}}",
        status_code=status.HTTP_204_NO_CONTENT,
        summary=f"Desativar {label}",
    )
    async def _delete(
        item_id: uuid.UUID,
        request: Request,
        user: Annotated[
            AuthenticatedUser,
            Depends(require_clinic_permission(Action.CATALOG_WRITE)),
        ],
        session: Annotated[AsyncSession, Depends(get_tenant_session)],
        client_ip: Annotated[str, Depends(get_client_ip)],
    ) -> None:
        request_id = getattr(request.state, "request_id", None)
        await CatalogService(session).deactivate_named(
            model,
            clinic_id=_clinic_id(user),
            actor_user_id=user.user_id,
            item_id=item_id,
            ip=client_ip,
            request_id=str(request_id) if request_id is not None else None,
        )


_register_named_routes("/specialties", Specialty, "especialidades")
_register_named_routes("/rooms", Room, "salas")
_register_named_routes("/insurance-plans", InsurancePlan, "convênios")


@router.get(
    "/services",
    response_model=PaginatedResponse[ServiceResponse],
    summary="Listar serviços",
)
async def list_services(
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.CATALOG_READ))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    specialty_id: uuid.UUID | None = None,
    active: bool | None = None,
) -> PaginatedResponse[ServiceResponse]:
    items, total = await CatalogService(session).list_services(
        clinic_id=_clinic_id(user),
        limit=limit,
        offset=offset,
        specialty_id=specialty_id,
        active=active,
    )
    return PaginatedResponse(
        items=[ServiceResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/services",
    response_model=ServiceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Criar serviço",
)
async def create_service(
    payload: ServiceCreateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.CATALOG_WRITE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> ServiceResponse:
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    created = await CatalogService(session).create_service(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_clinic(clinic_id)
    return ServiceResponse.model_validate(created)


@router.get("/services/{service_id}", response_model=ServiceResponse, summary="Detalhar serviço")
async def get_service(
    service_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.CATALOG_READ))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
) -> ServiceResponse:
    svc = await CatalogService(session).get_service(_clinic_id(user), service_id)
    return ServiceResponse.model_validate(svc)


@router.patch("/services/{service_id}", response_model=ServiceResponse, summary="Atualizar serviço")
async def update_service(
    service_id: uuid.UUID,
    payload: ServiceUpdateRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.CATALOG_WRITE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> ServiceResponse:
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    updated = await CatalogService(session).update_service(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        service_id=service_id,
        payload=payload,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_clinic(clinic_id)
    return ServiceResponse.model_validate(updated)


@router.delete(
    "/services/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Desativar serviço",
)
async def deactivate_service(
    service_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(require_clinic_permission(Action.CATALOG_WRITE))],
    session: Annotated[AsyncSession, Depends(get_tenant_session)],
    client_ip: Annotated[str, Depends(get_client_ip)],
) -> None:
    clinic_id = _clinic_id(user)
    request_id = getattr(request.state, "request_id", None)
    await CatalogService(session).deactivate_service(
        clinic_id=clinic_id,
        actor_user_id=user.user_id,
        service_id=service_id,
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    await session.commit()
    await AvailabilityCache(_redis_from_request(request)).bump_clinic(clinic_id)
