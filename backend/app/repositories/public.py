from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Professional, ProfessionalService, Service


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
