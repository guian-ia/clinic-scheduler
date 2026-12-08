from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import UNIQUE_VIOLATION, ConflictError, NotFoundError, extract_pg_sqlstate
from app.core.rbac import RECEPTIONIST_PERMISSION_MAP
from app.core.security import hash_email_for_audit, hash_password
from app.models import User
from app.repositories.users import UserRepository
from app.schemas.users import UserCreateRequest, UserUpdateRequest
from app.services.audit import AuditService


class UserService:
    """Business logic for clinic team management."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = UserRepository(session)
        self._audit = AuditService(session)

    async def list_users(
        self,
        *,
        clinic_id: uuid.UUID,
        limit: int,
        offset: int,
        role: str | None = None,
        active: bool | None = None,
    ) -> tuple[list[User], int]:
        return await self._repo.list_users(
            clinic_id=clinic_id,
            limit=limit,
            offset=offset,
            role=role,
            active=active,
        )

    async def create_user(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: UserCreateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> User:
        default_perms = (
            {perm_name: True for perm_name in RECEPTIONIST_PERMISSION_MAP.values()}
            if payload.role == "receptionist"
            else {}
        )
        perms = payload.permissions if payload.permissions is not None else default_perms

        user = User(
            clinic_id=clinic_id,
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name.strip(),
            role=payload.role,
            permissions=perms,
            active=True,
        )
        self._repo.add(user)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            if extract_pg_sqlstate(exc) == UNIQUE_VIOLATION:
                raise ConflictError("E-mail já cadastrado.") from exc
            raise

        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="user.created",
            entity="user",
            entity_id=user.id,
            after={
                "role": user.role,
                "email_hash": hash_email_for_audit(user.email),
                "active": user.active,
            },
            ip=ip,
            request_id=request_id,
        )
        return user

    async def update_user(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        target_user_id: uuid.UUID,
        payload: UserUpdateRequest,
        ip: str | None,
        request_id: str | None,
    ) -> User:
        user = await self._repo.get_by_id(clinic_id, target_user_id)
        if user is None:
            raise NotFoundError("Usuário não encontrado.")

        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return user

        if updates.get("active") is False and target_user_id == actor_user_id:
            raise ConflictError("Não é permitido desativar o próprio usuário.")

        before = {k: getattr(user, k) for k in updates}
        if "full_name" in updates and updates["full_name"] is not None:
            user.full_name = str(updates["full_name"]).strip()
        if "active" in updates and updates["active"] is not None:
            user.active = bool(updates["active"])
        if "permissions" in updates and updates["permissions"] is not None:
            merged = dict(user.permissions or {})
            merged.update(updates["permissions"])
            user.permissions = merged

        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="user.updated",
            entity="user",
            entity_id=user.id,
            before={"active": before.get("active"), "permissions": before.get("permissions")},
            after={"active": user.active, "permissions": user.permissions},
            ip=ip,
            request_id=request_id,
        )
        return user

    async def deactivate_user(
        self,
        *,
        clinic_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        target_user_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        if target_user_id == actor_user_id:
            raise ConflictError("Não é permitido desativar o próprio usuário.")
        user = await self._repo.get_by_id(clinic_id, target_user_id)
        if user is None:
            raise NotFoundError("Usuário não encontrado.")
        if not user.active:
            return
        user.active = False
        await self._session.flush()
        await self._audit.record(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type="user",
            action="user.deactivated",
            entity="user",
            entity_id=user.id,
            before={"active": True},
            after={"active": False},
            ip=ip,
            request_id=request_id,
        )
