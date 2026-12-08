from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Clinic


class ClinicRepository:
    """Tenant-scoped data access for clinic settings."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, clinic_id: uuid.UUID) -> Clinic | None:
        stmt = select(Clinic).where(Clinic.id == clinic_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()
