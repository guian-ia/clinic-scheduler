from __future__ import annotations

import uuid
from typing import Protocol, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import InsurancePlan, Room, Service, Specialty


class _NamedCatalogRow(Protocol):
    id: uuid.UUID
    clinic_id: uuid.UUID
    name: str
    active: bool


ModelT = TypeVar("ModelT", Specialty, Room, InsurancePlan)


class CatalogRepository:
    """Tenant-scoped data access for clinic catalog entities."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_named(
        self,
        model: type[ModelT],
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        active: bool | None = None,
    ) -> tuple[list[ModelT], int]:
        filters = [model.clinic_id == clinic_id]
        if active is not None:
            filters.append(model.active.is_(active))
        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(model).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(model)
            .where(*filters)
            .order_by(model.name.asc(), model.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def get_named(
        self,
        model: type[ModelT],
        clinic_id: uuid.UUID,
        item_id: uuid.UUID,
    ) -> ModelT | None:
        stmt = select(model).where(model.clinic_id == clinic_id, model.id == item_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_services(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        specialty_id: uuid.UUID | None = None,
        active: bool | None = None,
    ) -> tuple[list[Service], int]:
        filters = [Service.clinic_id == clinic_id]
        if specialty_id is not None:
            filters.append(Service.specialty_id == specialty_id)
        if active is not None:
            filters.append(Service.active.is_(active))
        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(Service).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(Service)
            .where(*filters)
            .order_by(Service.name.asc(), Service.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def get_service(self, clinic_id: uuid.UUID, service_id: uuid.UUID) -> Service | None:
        stmt = select(Service).where(Service.clinic_id == clinic_id, Service.id == service_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    def add(self, entity: object) -> None:
        self._session.add(entity)
