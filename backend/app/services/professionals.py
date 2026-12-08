from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    UNIQUE_VIOLATION,
    AppError,
    ConflictError,
    NotFoundError,
    PlanLimitError,
    extract_pg_sqlstate,
)
from app.models import Professional, ScheduleBlock, WorkingHour
from app.repositories.professionals import ProfessionalRepository
from app.schemas.professionals import (
    ProfessionalCreateRequest,
    ProfessionalUpdateRequest,
    ScheduleBlockCreateRequest,
    WorkingHoursPutRequest,
)
from app.services.audit import AuditService


class ProfessionalService:
    """Business logic for professionals, linked services, working hours, and blocks."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = ProfessionalRepository(session)
        self._audit = AuditService(session)

    async def _enforce_plan_limit(self, clinic_id: uuid.UUID) -> None:
        max_professionals = await self._repo.get_max_professionals_limit(clinic_id)
        if max_professionals is not None:
            active_count = await self._repo.count_active(clinic_id)
            if active_count >= max_professionals:
                raise PlanLimitError("Limite de profissionais do plano atingido.")

    async def _validate_refs(
        self,
        *,
        clinic_id: uuid.UUID,
        user_id: uuid.UUID | None,
        specialty_id: uuid.UUID | None,
    ) -> None:
        if user_id is not None:
            user = await self._repo.get_clinic_user(clinic_id, user_id)
            if user is None:
                raise NotFoundError("Usuário não encontrado na clínica.")
            if user.role != "professional":
                raise AppError(
                    "Usuário vinculado deve possuir papel 'professional'.",
                    status_code=422,
                    error_code="invalid_professional_user",
                    title="Usuário inválido para profissional",
                )
        if specialty_id is not None:
            spec = await self._repo.get_clinic_specialty(clinic_id, specialty_id)
            if spec is None:
                raise NotFoundError("Especialidade não encontrada na clínica.")

    async def list_professionals(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        specialty_id: uuid.UUID | None = None,
        active: bool | None = None,
    ) -> tuple[list[Professional], int]:
        return await self._repo.list_professionals(
            clinic_id=clinic_id,
            limit=limit,
            offset=offset,
            specialty_id=specialty_id,
            active=active,
        )

    async def get_professional(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> Professional:
        prof = await self._repo.get_by_id(clinic_id, professional_id)
        if prof is None:
            raise NotFoundError("Profissional não encontrado.")
        return prof

    async def create_professional(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: ProfessionalCreateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> Professional:
        if payload.active:
            await self._enforce_plan_limit(clinic_id)
        await self._validate_refs(
            clinic_id=clinic_id,
            user_id=payload.user_id,
            specialty_id=payload.specialty_id,
        )

        prof = Professional(
            clinic_id=clinic_id,
            user_id=payload.user_id,
            specialty_id=payload.specialty_id,
            display_name=payload.display_name.strip(),
            registration_number=(
                payload.registration_number.strip()
                if payload.registration_number is not None
                else None
            ),
            public_bookable=payload.public_bookable,
            active=payload.active,
        )
        self._repo.add(prof)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                raise ConflictError("Usuário já vinculado a outro profissional.") from exc
            raise

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="professional.created",
            entity="professional",
            entity_id=prof.id,
            after={"display_name": prof.display_name, "active": prof.active},
            ip=ip,
            request_id=request_id,
        )
        return prof

    async def update_professional(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        professional_id: uuid.UUID,
        payload: ProfessionalUpdateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> Professional:
        prof = await self.get_professional(clinic_id, professional_id)
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return prof

        if updates.get("active") is True and not prof.active:
            await self._enforce_plan_limit(clinic_id)

        await self._validate_refs(
            clinic_id=clinic_id,
            user_id=updates.get("user_id"),
            specialty_id=updates.get("specialty_id"),
        )

        before = {"display_name": prof.display_name, "active": prof.active}
        for field, value in updates.items():
            if field in {"display_name", "registration_number"} and isinstance(value, str):
                setattr(prof, field, value.strip())
            else:
                setattr(prof, field, value)

        try:
            await self._session.flush()
        except IntegrityError as exc:
            if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                raise ConflictError("Usuário já vinculado a outro profissional.") from exc
            raise

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="professional.updated",
            entity="professional",
            entity_id=prof.id,
            before=before,
            after={"display_name": prof.display_name, "active": prof.active},
            ip=ip,
            request_id=request_id,
        )
        return prof

    async def deactivate_professional(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        professional_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        prof = await self.get_professional(clinic_id, professional_id)
        if not prof.active:
            return
        prof.active = False
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="professional.deactivated",
            entity="professional",
            entity_id=prof.id,
            before={"active": True},
            after={"active": False},
            ip=ip,
            request_id=request_id,
        )

    async def set_services(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        professional_id: uuid.UUID,
        service_ids: list[uuid.UUID],
        ip: str | None,
        request_id: str | None,
    ) -> list[uuid.UUID]:
        await self.get_professional(clinic_id, professional_id)
        unique_ids = list(dict.fromkeys(service_ids))
        matched = await self._repo.count_clinic_services(clinic_id, unique_ids)
        if matched != len(unique_ids):
            raise NotFoundError("Um ou mais serviços não pertencem à clínica.")

        await self._repo.replace_professional_services(
            clinic_id=clinic_id,
            professional_id=professional_id,
            service_ids=unique_ids,
        )
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="professional.services_updated",
            entity="professional",
            entity_id=professional_id,
            after={"service_count": len(unique_ids)},
            ip=ip,
            request_id=request_id,
        )
        return unique_ids

    async def list_working_hours(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> list[WorkingHour]:
        await self.get_professional(clinic_id, professional_id)
        return await self._repo.list_working_hours(clinic_id, professional_id)

    async def replace_working_hours(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        professional_id: uuid.UUID,
        payload: WorkingHoursPutRequest,
        ip: str | None,
        request_id: str | None,
    ) -> list[WorkingHour]:
        await self.get_professional(clinic_id, professional_id)
        rows = [
            WorkingHour(
                clinic_id=clinic_id,
                professional_id=professional_id,
                weekday=item.weekday,
                start_time=item.start_time,
                end_time=item.end_time,
            )
            for item in payload.items
        ]
        saved = await self._repo.replace_working_hours(
            clinic_id=clinic_id,
            professional_id=professional_id,
            items=rows,
        )
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="working_hours.updated",
            entity="professional",
            entity_id=professional_id,
            after={"intervals_count": len(saved)},
            ip=ip,
            request_id=request_id,
        )
        return saved

    async def list_blocks(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[ScheduleBlock], int]:
        await self.get_professional(clinic_id, professional_id)
        return await self._repo.list_blocks(clinic_id, professional_id, limit, offset)

    async def create_block(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        professional_id: uuid.UUID,
        payload: ScheduleBlockCreateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> ScheduleBlock:
        await self.get_professional(clinic_id, professional_id)
        block = ScheduleBlock(
            clinic_id=clinic_id,
            professional_id=professional_id,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            reason=payload.reason.strip() if payload.reason is not None else None,
            created_by=actor_user_id,
        )
        self._repo.add(block)
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="schedule_block.created",
            entity="schedule_block",
            entity_id=block.id,
            after={
                "professional_id": str(professional_id),
                "starts_at": block.starts_at.isoformat(),
                "ends_at": block.ends_at.isoformat(),
            },
            ip=ip,
            request_id=request_id,
        )
        return block

    async def delete_block(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        professional_id: uuid.UUID,
        block_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        block = await self._repo.get_block(clinic_id, professional_id, block_id)
        if block is None:
            raise NotFoundError("Bloqueio de horário não encontrado.")
        await self._repo.delete_block(block)
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="schedule_block.deleted",
            entity="schedule_block",
            entity_id=block_id,
            before={"professional_id": str(professional_id)},
            ip=ip,
            request_id=request_id,
        )
