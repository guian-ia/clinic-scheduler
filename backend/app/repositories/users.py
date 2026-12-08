from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


class UserRepository:
    """Tenant-scoped data access for clinic team users."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_users(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        role: str | None = None,
        active: bool | None = None,
    ) -> tuple[list[User], int]:
        filters = [User.clinic_id == clinic_id]
        if role is not None:
            filters.append(User.role == role)
        if active is not None:
            filters.append(User.active.is_(active))

        total = int(
            (
                await self._session.execute(select(func.count()).select_from(User).where(*filters))
            ).scalar_one()
        )
        stmt = (
            select(User)
            .where(*filters)
            .order_by(User.created_at.desc(), User.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def get_by_id(self, clinic_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.clinic_id == clinic_id, User.id == user_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    def add(self, user: User) -> None:
        self._session.add(user)
