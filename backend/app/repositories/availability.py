from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.appointments import SLOT_RELEASING_STATUSES
from app.models import (
    Appointment,
    Clinic,
    Professional,
    ProfessionalService,
    ScheduleBlock,
    Service,
    WorkingHour,
)
from app.services.scheduling_rules import MAX_APPOINTMENT_SPAN


class AvailabilityRepository:
    """Tenant-scoped read queries for clinic availability calculation (no patient PII)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_clinic(self, clinic_id: uuid.UUID) -> Clinic | None:
        stmt = select(Clinic).where(Clinic.id == clinic_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_professional(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> Professional | None:
        stmt = select(Professional).where(
            Professional.clinic_id == clinic_id,
            Professional.id == professional_id,
            Professional.active.is_(True),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_service(
        self,
        clinic_id: uuid.UUID,
        service_id: uuid.UUID,
    ) -> Service | None:
        stmt = select(Service).where(
            Service.clinic_id == clinic_id,
            Service.id == service_id,
            Service.active.is_(True),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def professional_offers_service(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        service_id: uuid.UUID,
    ) -> bool:
        stmt = select(
            exists().where(
                ProfessionalService.clinic_id == clinic_id,
                ProfessionalService.professional_id == professional_id,
                ProfessionalService.service_id == service_id,
            )
        )
        return bool((await self._session.execute(stmt)).scalar_one())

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

    async def list_schedule_blocks(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        window_start_utc: datetime,
        window_end_utc: datetime,
    ) -> list[tuple[datetime, datetime]]:
        stmt = (
            select(ScheduleBlock.starts_at, ScheduleBlock.ends_at)
            .where(
                ScheduleBlock.clinic_id == clinic_id,
                ScheduleBlock.professional_id == professional_id,
                ScheduleBlock.ends_at > window_start_utc,
                ScheduleBlock.starts_at < window_end_utc,
            )
            .order_by(ScheduleBlock.starts_at.asc())
        )
        return [(row[0], row[1]) for row in (await self._session.execute(stmt)).all()]

    async def list_active_appointment_intervals(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        window_start_utc: datetime,
        window_end_utc: datetime,
        exclude_appointment_id: uuid.UUID | None = None,
    ) -> list[tuple[datetime, datetime]]:
        inactive_statuses = tuple(s.value for s in SLOT_RELEASING_STATUSES)
        lower_bound_utc = window_start_utc - MAX_APPOINTMENT_SPAN
        stmt = (
            select(Appointment.starts_at, Appointment.occupied_until)
            .where(
                Appointment.clinic_id == clinic_id,
                Appointment.professional_id == professional_id,
                Appointment.status.notin_(inactive_statuses),
                Appointment.starts_at > lower_bound_utc,
                Appointment.occupied_until > window_start_utc,
                Appointment.starts_at < window_end_utc,
            )
            .order_by(Appointment.starts_at.asc())
        )
        if exclude_appointment_id is not None:
            stmt = stmt.where(Appointment.id != exclude_appointment_id)
        return [(row[0], row[1]) for row in (await self._session.execute(stmt)).all()]
