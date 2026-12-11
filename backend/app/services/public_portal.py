from __future__ import annotations

import uuid
from collections import defaultdict

import redis.asyncio as aioredis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, NotFoundError
from app.repositories.public import PublicRepository, ResolvedPublicClinic
from app.schemas.appointments import AvailabilityQueryParams, AvailabilityResponse
from app.schemas.public import (
    PublicCatalogResponse,
    PublicClinicResponse,
    PublicProfessionalResponse,
    PublicServiceResponse,
)
from app.services.availability import AvailabilityService

_ALLOWED_PUBLIC_CLINIC_STATUSES = frozenset({"trial", "ativa", "inadimplente"})


class PublicPortalService:
    """Public storefront, catalog, and availability service under app_user + RLS."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        clock: Clock,
        redis: aioredis.Redis | None = None,
    ) -> None:
        self._session = session
        self._clock = clock
        self._redis = redis
        self._repo = PublicRepository(session)

    async def _resolve_allowed_clinic(self, slug: str) -> ResolvedPublicClinic:
        clinic = await self._repo.resolve_clinic_by_slug(slug)
        if clinic is None:
            raise NotFoundError(
                "Clínica não encontrada.",
                error_code="clinic_not_found",
                title="Clínica não encontrada",
            )
        if clinic.status not in _ALLOWED_PUBLIC_CLINIC_STATUSES:
            raise AppError(
                "Clínica indisponível para agendamento público no momento.",
                status_code=403,
                error_code="clinic_unavailable",
                title="Clínica indisponível",
            )
        await self._repo.set_tenant_context(clinic.id)
        return clinic

    async def get_clinic_info(self, slug: str) -> PublicClinicResponse:
        clinic = await self._resolve_allowed_clinic(slug)
        return PublicClinicResponse(
            slug=clinic.slug,
            name=clinic.name,
            logo_url=clinic.logo_url,
            primary_color=clinic.primary_color,
            timezone=clinic.timezone,
            booking_horizon_days=clinic.booking_horizon_days,
            min_booking_notice_minutes=clinic.min_booking_notice_minutes,
            min_cancel_notice_minutes=clinic.min_cancel_notice_minutes,
            slot_step_minutes=clinic.slot_step_minutes,
        )

    async def get_catalog(self, slug: str) -> PublicCatalogResponse:
        clinic = await self._resolve_allowed_clinic(slug)
        services = await self._repo.list_public_services(clinic.id)
        professionals = await self._repo.list_public_professionals(clinic.id)
        links = await self._repo.list_professional_services(clinic.id)

        active_service_ids = {s.id for s in services}
        services_by_prof: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for prof_id, svc_id in links:
            if svc_id in active_service_ids:
                services_by_prof[prof_id].append(svc_id)

        return PublicCatalogResponse(
            professionals=[
                PublicProfessionalResponse(
                    id=prof.id,
                    display_name=prof.display_name,
                    specialty_id=prof.specialty_id,
                    registration_number=prof.registration_number,
                    service_ids=services_by_prof.get(prof.id, []),
                )
                for prof in professionals
            ],
            services=[
                PublicServiceResponse(
                    id=svc.id,
                    name=svc.name,
                    specialty_id=svc.specialty_id,
                    duration_minutes=svc.duration_minutes,
                    buffer_minutes=svc.buffer_minutes,
                    price_cents=svc.price_cents,
                )
                for svc in services
            ],
        )

    async def get_availability(
        self,
        *,
        slug: str,
        query: AvailabilityQueryParams,
    ) -> AvailabilityResponse:
        clinic = await self._resolve_allowed_clinic(slug)
        return await AvailabilityService(
            session=self._session,
            clock=self._clock,
            redis=self._redis,
        ).get_availability(clinic_id=clinic.id, query=query)
