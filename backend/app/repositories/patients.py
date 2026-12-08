from __future__ import annotations

import uuid

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Appointment, Patient, PatientConsent


class PatientRepository:
    """Tenant-scoped data access for patients, consents, and appointment history."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_patients(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        search: str | None = None,
        scoped_professional_id: uuid.UUID | None = None,
    ) -> tuple[list[Patient], int]:
        filters: list[object] = [Patient.clinic_id == clinic_id]
        if search:
            cleaned = search.strip()
            filters.append(
                or_(
                    Patient.full_name.ilike(f"%{cleaned}%"),
                    Patient.phone_e164 == cleaned,
                )
            )
        if scoped_professional_id is not None:
            filters.append(
                exists().where(
                    Appointment.clinic_id == clinic_id,
                    Appointment.patient_id == Patient.id,
                    Appointment.professional_id == scoped_professional_id,
                )
            )

        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(Patient).where(*filters)  # type: ignore[arg-type]
                )
            ).scalar_one()
        )
        stmt = (
            select(Patient)
            .where(*filters)  # type: ignore[arg-type]
            .order_by(Patient.full_name.asc(), Patient.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def get_by_id(self, clinic_id: uuid.UUID, patient_id: uuid.UUID) -> Patient | None:
        stmt = select(Patient).where(Patient.clinic_id == clinic_id, Patient.id == patient_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def has_appointment_with_professional(
        self,
        clinic_id: uuid.UUID,
        patient_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> bool:
        stmt = select(
            exists().where(
                Appointment.clinic_id == clinic_id,
                Appointment.patient_id == patient_id,
                Appointment.professional_id == professional_id,
            )
        )
        return bool((await self._session.execute(stmt)).scalar_one())

    async def list_appointments(
        self,
        *,
        clinic_id: uuid.UUID,
        patient_id: uuid.UUID,
        limit: int,
        offset: int,
        scoped_professional_id: uuid.UUID | None = None,
    ) -> tuple[list[Appointment], int]:
        filters: list[object] = [
            Appointment.clinic_id == clinic_id,
            Appointment.patient_id == patient_id,
        ]
        if scoped_professional_id is not None:
            filters.append(Appointment.professional_id == scoped_professional_id)

        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(Appointment).where(*filters)  # type: ignore[arg-type]
                )
            ).scalar_one()
        )
        stmt = (
            select(Appointment)
            .where(*filters)  # type: ignore[arg-type]
            .order_by(Appointment.starts_at.desc(), Appointment.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_consents(
        self,
        clinic_id: uuid.UUID,
        patient_id: uuid.UUID,
    ) -> list[PatientConsent]:
        stmt = (
            select(PatientConsent)
            .where(
                PatientConsent.clinic_id == clinic_id,
                PatientConsent.patient_id == patient_id,
            )
            .order_by(PatientConsent.granted_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    def add(self, patient: Patient) -> None:
        self._session.add(patient)
