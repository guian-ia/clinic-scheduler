from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


class AuditRepository:
    """Tenant-scoped read access for clinic audit logs."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_logs(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        entity: str | None = None,
        action: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
    ) -> tuple[list[AuditLog], int]:
        filters = [AuditLog.clinic_id == clinic_id]
        if entity is not None:
            filters.append(AuditLog.entity == entity)
        if action is not None:
            filters.append(AuditLog.action == action)
        if created_from is not None:
            filters.append(AuditLog.created_at >= created_from)
        if created_to is not None:
            filters.append(AuditLog.created_at <= created_to)

        total = int(
            (
                await self._session.execute(
                    select(func.count()).select_from(AuditLog).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(AuditLog)
            .where(*filters)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total
