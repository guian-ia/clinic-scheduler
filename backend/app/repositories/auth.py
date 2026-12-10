from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Clinic, Professional, RefreshToken, User


class AuthRepository:
    """Data access for user authentication and refresh token rotation."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_user_by_email(self, email: str, *, for_update: bool = False) -> User | None:
        stmt = select(User).where(User.email == email.strip().lower())
        if for_update:
            stmt = stmt.with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.id == user_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_clinic_status(self, clinic_id: uuid.UUID) -> str | None:
        stmt = select(Clinic.status).where(Clinic.id == clinic_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_professional_id_for_user(self, user_id: uuid.UUID) -> uuid.UUID | None:
        stmt = select(Professional.id).where(
            Professional.user_id == user_id,
            Professional.active.is_(True),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_refresh_token_for_update(self, token_hash: str) -> RefreshToken | None:
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    def add_refresh_token(self, token: RefreshToken) -> None:
        self._session.add(token)

    async def revoke_token_family(self, family_id: uuid.UUID, revoked_at: datetime) -> None:
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        await self._session.execute(stmt)
