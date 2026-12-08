from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Clinic,
    Plan,
    Professional,
    ProfessionalService,
    ScheduleBlock,
    Service,
    Specialty,
    User,
    WorkingHour,
)


class ProfessionalRepository:
    """Tenant-scoped data access for professionals, working hours, and schedule blocks."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_professionals(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        specialty_id: uuid.UUID | None = None,
        active: bool | None = None,
    ) -> tuple[list[Professional], int]:
        filters = [Professional.clinic_id == clinic_id]
        if specialty_id is not None:
            filters.append(Professional.specialty_id == specialty_id)
        if active is not None:
            filters.append(Professional.active.is_(active))
        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(Professional).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(Professional)
            .where(*filters)
            .order_by(Professional.display_name.asc(), Professional.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def get_by_id(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> Professional | None:
        stmt = select(Professional).where(
            Professional.clinic_id == clinic_id,
            Professional.id == professional_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_active(self, clinic_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(Professional)
            .where(Professional.clinic_id == clinic_id, Professional.active.is_(True))
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def get_max_professionals_limit(self, clinic_id: uuid.UUID) -> int | None:
        stmt = (
            select(Plan.max_professionals)
            .select_from(Clinic)
            .join(Plan, Clinic.plan_id == Plan.id)
            .where(Clinic.id == clinic_id)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_clinic_user(self, clinic_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.clinic_id == clinic_id, User.id == user_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_clinic_specialty(
        self,
        clinic_id: uuid.UUID,
        specialty_id: uuid.UUID,
    ) -> Specialty | None:
        stmt = select(Specialty).where(
            Specialty.clinic_id == clinic_id,
            Specialty.id == specialty_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_clinic_services(
        self,
        clinic_id: uuid.UUID,
        service_ids: list[uuid.UUID],
    ) -> int:
        if not service_ids:
            return 0
        stmt = (
            select(func.count())
            .select_from(Service)
            .where(Service.clinic_id == clinic_id, Service.id.in_(service_ids))
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def replace_professional_services(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        service_ids: list[uuid.UUID],
    ) -> None:
        await self._session.execute(
            delete(ProfessionalService).where(
                ProfessionalService.clinic_id == clinic_id,
                ProfessionalService.professional_id == professional_id,
            )
        )
        for service_id in service_ids:
            self._session.add(
                ProfessionalService(
                    clinic_id=clinic_id,
                    professional_id=professional_id,
                    service_id=service_id,
                )
            )

    async def list_working_hours(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> list[WorkingHour]:
        stmt = (
            select(WorkingHour)
            .where(
                WorkingHour.clinic_id == clinic_id,
                WorkingHour.professional_id == professional_id,
            )
            .order_by(WorkingHour.weekday.asc(), WorkingHour.start_time.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def replace_working_hours(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        items: list[WorkingHour],
    ) -> list[WorkingHour]:
        await self._session.execute(
            delete(WorkingHour).where(
                WorkingHour.clinic_id == clinic_id,
                WorkingHour.professional_id == professional_id,
            )
        )
        for item in items:
            self._session.add(item)
        await self._session.flush()
        return await self.list_working_hours(clinic_id, professional_id)

    async def list_blocks(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[ScheduleBlock], int]:
        filters = [
            ScheduleBlock.clinic_id == clinic_id,
            ScheduleBlock.professional_id == professional_id,
        ]
        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(ScheduleBlock).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(ScheduleBlock)
            .where(*filters)
            .order_by(ScheduleBlock.starts_at.asc(), ScheduleBlock.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def get_block(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        block_id: uuid.UUID,
    ) -> ScheduleBlock | None:
        stmt = select(ScheduleBlock).where(
            ScheduleBlock.clinic_id == clinic_id,
            ScheduleBlock.professional_id == professional_id,
            ScheduleBlock.id == block_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def delete_block(self, block: ScheduleBlock) -> None:
        await self._session.delete(block)

    def add(self, entity: object) -> None:
        self._session.add(entity)
