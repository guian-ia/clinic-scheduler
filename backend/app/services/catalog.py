from __future__ import annotations

import uuid
from typing import TypeVar

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import UNIQUE_VIOLATION, ConflictError, NotFoundError, extract_pg_sqlstate
from app.models import InsurancePlan, Room, Service, Specialty
from app.repositories.catalog import CatalogRepository
from app.schemas.catalog import (
    NamedCatalogCreateRequest,
    NamedCatalogUpdateRequest,
    ServiceCreateRequest,
    ServiceUpdateRequest,
)
from app.services.audit import AuditService

ModelT = TypeVar("ModelT", Specialty, Room, InsurancePlan)

_ENTITY_LABELS: dict[type[Specialty] | type[Room] | type[InsurancePlan], str] = {
    Specialty: "specialty",
    Room: "room",
    InsurancePlan: "insurance_plan",
}


class CatalogService:
    """Business logic for specialties, rooms, insurance plans, and services."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = CatalogRepository(session)
        self._audit = AuditService(session)

    async def list_named(
        self,
        model: type[ModelT],
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        active: bool | None = None,
    ) -> tuple[list[ModelT], int]:
        return await self._repo.list_named(
            model,
            clinic_id=clinic_id,
            limit=limit,
            offset=offset,
            active=active,
        )

    async def get_named(
        self,
        model: type[ModelT],
        clinic_id: uuid.UUID,
        item_id: uuid.UUID,
    ) -> ModelT:
        row = await self._repo.get_named(model, clinic_id, item_id)
        if row is None:
            raise NotFoundError("Registro não encontrado.")
        return row

    async def create_named(
        self,
        model: type[ModelT],
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: NamedCatalogCreateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> ModelT:
        entity_name = _ENTITY_LABELS[model]
        row = model(clinic_id=clinic_id, name=payload.name.strip(), active=payload.active)
        self._repo.add(row)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                raise ConflictError("Já existe um registro ativo com esse nome.") from exc
            raise

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action=f"{entity_name}.created",
            entity=entity_name,
            entity_id=row.id,
            after={"name": row.name, "active": row.active},
            ip=ip,
            request_id=request_id,
        )
        return row

    async def update_named(
        self,
        model: type[ModelT],
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        item_id: uuid.UUID,
        payload: NamedCatalogUpdateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> ModelT:
        entity_name = _ENTITY_LABELS[model]
        row = await self.get_named(model, clinic_id, item_id)
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return row

        before = {"name": row.name, "active": row.active}
        if "name" in updates and updates["name"] is not None:
            row.name = str(updates["name"]).strip()
        if "active" in updates and updates["active"] is not None:
            row.active = bool(updates["active"])

        try:
            await self._session.flush()
        except IntegrityError as exc:
            if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                raise ConflictError("Já existe um registro com esse nome.") from exc
            raise

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action=f"{entity_name}.updated",
            entity=entity_name,
            entity_id=row.id,
            before=before,
            after={"name": row.name, "active": row.active},
            ip=ip,
            request_id=request_id,
        )
        return row

    async def deactivate_named(
        self,
        model: type[ModelT],
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        item_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        entity_name = _ENTITY_LABELS[model]
        row = await self.get_named(model, clinic_id, item_id)
        if not row.active:
            return
        row.active = False
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action=f"{entity_name}.deactivated",
            entity=entity_name,
            entity_id=row.id,
            before={"active": True},
            after={"active": False},
            ip=ip,
            request_id=request_id,
        )

    async def list_services(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        specialty_id: uuid.UUID | None = None,
        active: bool | None = None,
    ) -> tuple[list[Service], int]:
        return await self._repo.list_services(
            clinic_id=clinic_id,
            limit=limit,
            offset=offset,
            specialty_id=specialty_id,
            active=active,
        )

    async def get_service(self, clinic_id: uuid.UUID, service_id: uuid.UUID) -> Service:
        svc = await self._repo.get_service(clinic_id, service_id)
        if svc is None:
            raise NotFoundError("Serviço não encontrado.")
        return svc

    async def create_service(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: ServiceCreateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> Service:
        if payload.specialty_id is not None:
            spec = await self._repo.get_named(Specialty, clinic_id, payload.specialty_id)
            if spec is None:
                raise NotFoundError("Especialidade não encontrada na clínica.")

        svc = Service(
            clinic_id=clinic_id,
            specialty_id=payload.specialty_id,
            name=payload.name.strip(),
            duration_minutes=payload.duration_minutes,
            buffer_minutes=payload.buffer_minutes,
            price_cents=payload.price_cents,
            active=payload.active,
        )
        self._repo.add(svc)
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="service.created",
            entity="service",
            entity_id=svc.id,
            after={
                "name": svc.name,
                "duration_minutes": svc.duration_minutes,
                "buffer_minutes": svc.buffer_minutes,
                "active": svc.active,
            },
            ip=ip,
            request_id=request_id,
        )
        return svc

    async def update_service(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        service_id: uuid.UUID,
        payload: ServiceUpdateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> Service:
        svc = await self.get_service(clinic_id, service_id)
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return svc

        if "specialty_id" in updates and updates["specialty_id"] is not None:
            spec = await self._repo.get_named(Specialty, clinic_id, updates["specialty_id"])
            if spec is None:
                raise NotFoundError("Especialidade não encontrada na clínica.")

        before = {k: getattr(svc, k) for k in updates}
        for field, value in updates.items():
            if field == "name" and value is not None:
                setattr(svc, field, str(value).strip())
            else:
                setattr(svc, field, value)

        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="service.updated",
            entity="service",
            entity_id=svc.id,
            before={k: str(v) if isinstance(v, uuid.UUID) else v for k, v in before.items()},
            after={
                k: str(v) if isinstance(v, uuid.UUID) else v for k, v in updates.items()
            },
            ip=ip,
            request_id=request_id,
        )
        return svc

    async def deactivate_service(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        service_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        svc = await self.get_service(clinic_id, service_id)
        if not svc.active:
            return
        svc.active = False
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="service.deactivated",
            entity="service",
            entity_id=svc.id,
            before={"active": True},
            after={"active": False},
            ip=ip,
            request_id=request_id,
        )
