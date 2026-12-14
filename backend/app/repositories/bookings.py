from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    Appointment,
    AppointmentStatusHistory,
    IdempotencyKey,
    InsurancePlan,
    Patient,
    Room,
)


class BookingRepository:
    """Tenant-scoped persistence and idempotency queries for appointment bookings."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_active_patient(
        self,
        clinic_id: uuid.UUID,
        patient_id: uuid.UUID,
    ) -> Patient | None:
        stmt = select(Patient).where(
            Patient.clinic_id == clinic_id,
            Patient.id == patient_id,
            Patient.anonymized_at.is_(None),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_room(
        self,
        clinic_id: uuid.UUID,
        room_id: uuid.UUID,
    ) -> Room | None:
        stmt = select(Room).where(
            Room.clinic_id == clinic_id,
            Room.id == room_id,
            Room.active.is_(True),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_insurance(
        self,
        clinic_id: uuid.UUID,
        insurance_id: uuid.UUID,
    ) -> InsurancePlan | None:
        stmt = select(InsurancePlan).where(
            InsurancePlan.clinic_id == clinic_id,
            InsurancePlan.id == insurance_id,
            InsurancePlan.active.is_(True),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_appointment_by_id(
        self,
        clinic_id: uuid.UUID,
        appointment_id: uuid.UUID,
    ) -> Appointment | None:
        stmt = select(Appointment).where(
            Appointment.clinic_id == clinic_id,
            Appointment.id == appointment_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_appointment_for_update(
        self,
        clinic_id: uuid.UUID,
        appointment_id: uuid.UUID,
    ) -> Appointment | None:
        stmt = (
            select(Appointment)
            .where(
                Appointment.clinic_id == clinic_id,
                Appointment.id == appointment_id,
            )
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    def add_appointment(self, appointment: Appointment) -> None:
        self._session.add(appointment)

    def add_status_history(self, history: AppointmentStatusHistory) -> None:
        self._session.add(history)

    async def acquire_advisory_locks(self, lock_keys: Sequence[int]) -> None:
        """Acquire transaction-scoped advisory locks in caller-provided sorted order."""
        for key in lock_keys:
            await self._session.execute(
                text("SELECT pg_advisory_xact_lock(:lock_key)"),
                {"lock_key": key},
            )

    async def set_local_lock_timeout(self, timeout_seconds: float) -> None:
        """Bound lock-wait duration inside booking transactions (SQLSTATE 55P03)."""
        ms = max(100, round(timeout_seconds * 1000))
        await self._session.execute(text(f"SET LOCAL lock_timeout = '{ms}ms'"))

    async def delete_expired_idempotency_key(
        self,
        *,
        clinic_id: uuid.UUID,
        user_id: uuid.UUID,
        route: str,
        key_hash: str,
        now: datetime,
    ) -> None:
        stmt = delete(IdempotencyKey).where(
            IdempotencyKey.clinic_id == clinic_id,
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.route == route,
            IdempotencyKey.key_hash == key_hash,
            IdempotencyKey.expires_at <= now,
        )
        await self._session.execute(stmt)

    async def try_insert_idempotency_key(
        self,
        *,
        clinic_id: uuid.UUID,
        user_id: uuid.UUID,
        route: str,
        key_hash: str,
        request_hash: str,
        expires_at: datetime,
    ) -> uuid.UUID | None:
        stmt = (
            pg_insert(IdempotencyKey)
            .values(
                clinic_id=clinic_id,
                user_id=user_id,
                route=route,
                key_hash=key_hash,
                request_hash=request_hash,
                expires_at=expires_at,
            )
            .on_conflict_do_nothing(
                index_elements=["clinic_id", "user_id", "route", "key_hash"]
            )
            .returning(IdempotencyKey.id)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_idempotency_key(
        self,
        *,
        clinic_id: uuid.UUID,
        user_id: uuid.UUID,
        route: str,
        key_hash: str,
    ) -> IdempotencyKey | None:
        stmt = select(IdempotencyKey).where(
            IdempotencyKey.clinic_id == clinic_id,
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.route == route,
            IdempotencyKey.key_hash == key_hash,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def finalize_idempotency_key(
        self,
        *,
        idempotency_id: uuid.UUID,
        appointment_id: uuid.UUID,
        status_code: int,
    ) -> None:
        stmt = (
            update(IdempotencyKey)
            .where(IdempotencyKey.id == idempotency_id)
            .values(appointment_id=appointment_id, status_code=status_code)
        )
        await self._session.execute(stmt)

    async def list_appointments_with_patient(
        self,
        *,
        clinic_id: uuid.UUID,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        professional_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Appointment, Patient]], int]:
        conditions = [Appointment.clinic_id == clinic_id]
        if start_utc is not None:
            conditions.append(Appointment.starts_at >= start_utc)
        if end_utc is not None:
            conditions.append(Appointment.starts_at < end_utc)
        if professional_id is not None:
            conditions.append(Appointment.professional_id == professional_id)
        if patient_id is not None:
            conditions.append(Appointment.patient_id == patient_id)
        if status is not None:
            conditions.append(Appointment.status == status)

        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(Appointment).where(*conditions)
                )
            ).scalar_one()
        )

        stmt = (
            select(Appointment, Patient)
            .join(Patient, Patient.id == Appointment.patient_id)
            .where(*conditions)
            .order_by(Appointment.starts_at.asc(), Appointment.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = [(row[0], row[1]) for row in (await self._session.execute(stmt)).all()]
        return rows, total

    async def get_appointment_detail_with_patient(
        self,
        clinic_id: uuid.UUID,
        appointment_id: uuid.UUID,
    ) -> tuple[Appointment, Patient] | None:
        stmt = (
            select(Appointment, Patient)
            .join(Patient, Patient.id == Appointment.patient_id)
            .options(selectinload(Appointment.status_history))
            .where(
                Appointment.clinic_id == clinic_id,
                Appointment.id == appointment_id,
            )
        )
        row = (await self._session.execute(stmt)).one_or_none()
        if row is None:
            return None
        return row[0], row[1]
