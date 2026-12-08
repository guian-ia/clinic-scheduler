from __future__ import annotations

import asyncio
import tempfile
import uuid
from pathlib import Path

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import (
    UNIQUE_VIOLATION,
    AppError,
    ConflictError,
    NotFoundError,
    extract_pg_sqlstate,
)
from app.models import Clinic
from app.repositories.clinic import ClinicRepository
from app.schemas.clinic import ClinicUpdateRequest
from app.services.audit import AuditService

_MAX_LOGO_BYTES = 2 * 1024 * 1024
_LOGO_DIR = Path(tempfile.gettempdir()) / "clinic-scheduler-logos"


def _write_logo_file(logo_path: Path, content: bytes) -> None:
    logo_path.parent.mkdir(parents=True, exist_ok=True)
    logo_path.write_bytes(content)


def _detect_image_extension(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


class ClinicService:
    """Business logic for clinic configuration and branding."""

    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._repo = ClinicRepository(session)
        self._audit = AuditService(session)
        self._clock = clock

    async def get_clinic(self, clinic_id: uuid.UUID) -> Clinic:
        clinic = await self._repo.get_by_id(clinic_id)
        if clinic is None:
            raise NotFoundError("Clínica não encontrada.")
        return clinic

    async def update_clinic(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: ClinicUpdateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> Clinic:
        clinic = await self.get_clinic(clinic_id)
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return clinic

        before = {field: getattr(clinic, field) for field in updates}
        for field, value in updates.items():
            setattr(clinic, field, value)
        clinic.updated_at = self._clock.now()

        try:
            await self._session.flush()
        except IntegrityError as exc:
            if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                raise ConflictError("Slug já está em uso por outra clínica.") from exc
            raise

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="clinic.updated",
            entity="clinic",
            entity_id=clinic_id,
            before=before,
            after=updates,
            ip=ip,
            request_id=request_id,
        )
        return clinic

    async def upload_logo(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        content: bytes,
        ip: str | None,
        request_id: str | None,
    ) -> Clinic:
        if len(content) > _MAX_LOGO_BYTES:
            raise AppError(
                "Arquivo de logotipo excede o limite de 2 MB.",
                status_code=413,
                error_code="file_too_large",
                title="Arquivo muito grande",
            )
        ext = _detect_image_extension(content)
        if ext is None:
            raise AppError(
                "Formato de imagem inválido. Envie PNG, JPEG ou WebP.",
                status_code=422,
                error_code="invalid_file_type",
                title="Tipo de arquivo inválido",
            )

        clinic = await self.get_clinic(clinic_id)
        logo_path = _LOGO_DIR / f"{clinic_id}.{ext}"
        await asyncio.to_thread(_write_logo_file, logo_path, content)

        old_url = clinic.logo_url
        clinic.logo_url = f"/static/logos/{clinic_id}.{ext}"
        clinic.updated_at = self._clock.now()
        await self._session.flush()

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="clinic.logo_updated",
            entity="clinic",
            entity_id=clinic_id,
            before={"logo_url": old_url},
            after={"logo_url": clinic.logo_url},
            ip=ip,
            request_id=request_id,
        )
        return clinic
