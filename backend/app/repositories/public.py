from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.appointments import SLOT_RELEASING_STATUSES, AppointmentStatus
from app.models import (
    Appointment,
    Clinic,
    Patient,
    PatientConsent,
    Plan,
    Professional,
    ProfessionalService,
    Service,
)


@dataclass(frozen=True)
class ResolvedPublicClinic:
    """Clinic metadata returned by SECURITY DEFINER resolve_clinic_slug(citext)."""

    id: uuid.UUID
    slug: str
    name: str
    logo_url: str | None
    primary_color: str
    timezone: str
    status: str
    booking_horizon_days: int
    min_booking_notice_minutes: int
    min_cancel_notice_minutes: int
    slot_step_minutes: int


class PublicRepository:
    """Public portal repository running under app_user + RLS."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve_clinic_by_slug(self, slug: str) -> ResolvedPublicClinic | None:
        stmt = text(
            "SELECT id, slug, name, logo_url, primary_color, timezone, status, "
            "booking_horizon_days, min_booking_notice_minutes, "
            "min_cancel_notice_minutes, slot_step_minutes "
            "FROM resolve_clinic_slug(:slug)"
        )
        row = (await self._session.execute(stmt, {"slug": slug})).mappings().first()
        if row is None:
            return None
        return ResolvedPublicClinic(
            id=row["id"],
            slug=str(row["slug"]),
            name=str(row["name"]),
            logo_url=row["logo_url"],
            primary_color=str(row["primary_color"]),
            timezone=str(row["timezone"]),
            status=str(row["status"]),
            booking_horizon_days=int(row["booking_horizon_days"]),
            min_booking_notice_minutes=int(row["min_booking_notice_minutes"]),
            min_cancel_notice_minutes=int(row["min_cancel_notice_minutes"]),
            slot_step_minutes=int(row["slot_step_minutes"]),
        )

    async def set_tenant_context(self, clinic_id: uuid.UUID) -> None:
        await self._session.execute(
            text("SELECT set_config('app.clinic_id', :cid, true)"),
            {"cid": str(clinic_id)},
        )

    async def get_public_professional(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> Professional | None:
        stmt = select(Professional).where(
            Professional.clinic_id == clinic_id,
            Professional.id == professional_id,
            Professional.active.is_(True),
            Professional.public_bookable.is_(True),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_public_professionals(self, clinic_id: uuid.UUID) -> list[Professional]:
        stmt = (
            select(Professional)
            .where(
                Professional.clinic_id == clinic_id,
                Professional.active.is_(True),
                Professional.public_bookable.is_(True),
            )
            .order_by(Professional.display_name.asc(), Professional.id.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_public_services(self, clinic_id: uuid.UUID) -> list[Service]:
        stmt = (
            select(Service)
            .where(Service.clinic_id == clinic_id, Service.active.is_(True))
            .order_by(Service.name.asc(), Service.id.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_professional_services(
        self, clinic_id: uuid.UUID
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        stmt = select(
            ProfessionalService.professional_id,
            ProfessionalService.service_id,
        ).where(ProfessionalService.clinic_id == clinic_id)
        return [(row[0], row[1]) for row in (await self._session.execute(stmt)).all()]

    async def acquire_monthly_limit_lock(self, clinic_id: uuid.UUID) -> None:
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"portal_month_limit:{clinic_id}"},
        )

    async def get_clinic_max_appointments_month(self, clinic_id: uuid.UUID) -> int | None:
        stmt = (
            select(Plan.max_appointments_month)
            .join(Clinic, Clinic.plan_id == Plan.id)
            .where(Clinic.id == clinic_id)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_clinic_appointments_in_range(
        self,
        *,
        clinic_id: uuid.UUID,
        start_utc: datetime,
        end_utc: datetime,
    ) -> int:
        inactive = tuple(s.value for s in SLOT_RELEASING_STATUSES)
        stmt = (
            select(func.count())
            .select_from(Appointment)
            .where(
                Appointment.clinic_id == clinic_id,
                Appointment.starts_at >= start_utc,
                Appointment.starts_at < end_utc,
                Appointment.status.notin_(inactive),
            )
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def get_or_create_patient_by_phone(
        self,
        *,
        clinic_id: uuid.UUID,
        full_name: str,
        phone_e164: str,
        email: str | None,
    ) -> Patient:
        stmt = select(Patient).where(
            Patient.clinic_id == clinic_id,
            Patient.phone_e164 == phone_e164,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            return existing

        patient = Patient(
            clinic_id=clinic_id,
            full_name=full_name,
            phone_e164=phone_e164,
            email=email,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(patient)
                await self._session.flush()
            return patient
        except IntegrityError:
            refetched = (await self._session.execute(stmt)).scalar_one_or_none()
            if refetched is not None:
                return refetched
            raise

    async def count_pending_appointments_for_patient(
        self,
        *,
        clinic_id: uuid.UUID,
        patient_id: uuid.UUID,
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(Appointment)
            .where(
                Appointment.clinic_id == clinic_id,
                Appointment.patient_id == patient_id,
                Appointment.status == AppointmentStatus.PENDENTE.value,
            )
        )
        return int((await self._session.execute(stmt)).scalar_one())

    def add_patient_consent(self, consent: PatientConsent) -> None:
        self._session.add(consent)
