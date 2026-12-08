from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from typing import Annotated

import redis.asyncio as aioredis
import structlog
from fastapi import Depends, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings, get_settings
from app.core.errors import AuthenticationError, AuthorizationError, ClinicSuspendedError
from app.core.logging import bind_request_context
from app.core.rbac import Action, Role, authorize
from app.core.tenancy import AuthenticatedUser, TenantContext, get_tenant_context
from app.database.redis import create_redis_client
from app.database.session import platform_sessionmaker, tenant_sessionmaker
from app.middlewares.rate_limit import extract_client_ip
from app.models import Clinic, Professional, User

logger = structlog.get_logger(__name__)


def parse_user_permissions(
    raw_permissions: object,
    *,
    user_id: uuid.UUID | None = None,
) -> dict[str, bool]:
    """Strictly extract boolean user permissions from JSONB, rejecting non-bool values."""
    if not isinstance(raw_permissions, dict):
        return {}
    validated: dict[str, bool] = {}
    for key, value in raw_permissions.items():
        if isinstance(key, str) and isinstance(value, bool):
            validated[key] = value
        else:
            logger.warning(
                "invalid_permission_value_ignored",
                user_id=str(user_id) if user_id is not None else None,
                permission_key=str(key),
                value_type=type(value).__name__,
            )
    return validated


async def get_platform_session() -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession bound to app_platform (BYPASSRLS)."""
    async with platform_sessionmaker() as session, session.begin():
        yield session


async def get_tenant_session(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession bound to app_user with RLS active for ctx.clinic_id."""
    if ctx.clinic_id is None:
        raise AuthenticationError("Contexto de clínica obrigatório para esta operação.")
    async with tenant_sessionmaker() as session, session.begin():
        await session.execute(
            text("SELECT set_config('app.clinic_id', :cid, true)"),
            {"cid": str(ctx.clinic_id)},
        )
        yield session


def get_redis_client(request: Request) -> aioredis.Redis:
    """Return shared async Redis client stored in app.state, or construct one on demand."""
    client: aioredis.Redis | None = getattr(request.app.state, "redis", None)
    if client is None:
        settings = get_settings()
        client = create_redis_client(settings.redis_url)
        request.app.state.redis = client
    return client


async def _load_user_in_session(
    session: AsyncSession,
    ctx: TenantContext,
) -> AuthenticatedUser:
    user_row = (
        await session.execute(select(User).where(User.id == ctx.user_id))
    ).scalar_one_or_none()

    if user_row is None or not user_row.active:
        raise AuthenticationError("Usuário inativo ou não encontrado.")

    if user_row.role != ctx.role.value or user_row.clinic_id != ctx.clinic_id:
        raise AuthenticationError("Credenciais de sessão inválidas.")

    clinic_status: str | None = None
    prof_id = ctx.professional_id
    if ctx.clinic_id is not None:
        clinic_status = (
            await session.execute(select(Clinic.status).where(Clinic.id == ctx.clinic_id))
        ).scalar_one_or_none()
        if clinic_status is None:
            raise AuthenticationError("Clínica não encontrada.")
        if ctx.role == Role.PROFESSIONAL:
            prof_id = (
                await session.execute(
                    select(Professional.id).where(
                        Professional.user_id == user_row.id,
                        Professional.active.is_(True),
                    )
                )
            ).scalar_one_or_none()

    perms = parse_user_permissions(user_row.permissions, user_id=user_row.id)
    bind_request_context(
        clinic_id=str(ctx.clinic_id) if ctx.clinic_id is not None else None,
        user_id=str(user_row.id),
    )
    return AuthenticatedUser(
        user_id=user_row.id,
        clinic_id=user_row.clinic_id,
        role=Role(user_row.role),
        professional_id=prof_id,
        permissions=perms,
        email=user_row.email,
        full_name=user_row.full_name,
        clinic_status=clinic_status,
    )


async def get_current_user(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> AuthenticatedUser:
    """Hydrate authenticated user in tenant RLS session (or platform for super_admin)."""
    if ctx.role == Role.SUPER_ADMIN:
        async with platform_sessionmaker() as session, session.begin():
            return await _load_user_in_session(session, ctx)

    if ctx.clinic_id is None:
        raise AuthenticationError("Token inválido para usuário de clínica.")

    async with tenant_sessionmaker() as session, session.begin():
        await session.execute(
            text("SELECT set_config('app.clinic_id', :cid, true)"),
            {"cid": str(ctx.clinic_id)},
        )
        return await _load_user_in_session(session, ctx)


def require_active_clinic(*, allow_suspended: bool = False) -> Callable[..., AuthenticatedUser]:
    """Block suspended clinics unless explicitly permitted (e.g. billing/export routes)."""

    def _dependency(
        user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ) -> AuthenticatedUser:
        if user.clinic_status == "suspensa" and not allow_suspended:
            raise ClinicSuspendedError(
                "Clínica suspensa. Regularize a assinatura para continuar."
            )
        return user

    return _dependency


def require_roles(*roles: Role) -> Callable[..., AuthenticatedUser]:
    """Require the authenticated user's role to be in `roles`."""
    allowed = frozenset(roles)

    def _dependency(
        user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ) -> AuthenticatedUser:
        if user.role not in allowed:
            raise AuthorizationError("Permissão insuficiente para esta operação.")
        return user

    return _dependency


def require_permission(action: Action) -> Callable[..., AuthenticatedUser]:
    """Evaluate central RBAC matrix + receptionist permissions for `action`."""

    def _dependency(
        user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ) -> AuthenticatedUser:
        if not authorize(user, action):
            raise AuthorizationError("Permissão insuficiente para esta ação.")
        return user

    return _dependency


async def _require_active_clinic_user(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AuthenticatedUser:
    if user.clinic_status == "suspensa":
        raise ClinicSuspendedError(
            "Clínica suspensa. Regularize a assinatura para continuar."
        )
    return user


def require_clinic_permission(
    action: Action,
    *,
    allow_suspended: bool = False,
) -> Callable[..., AuthenticatedUser]:
    """Require active clinic (unless `allow_suspended`) and RBAC permission for `action`."""
    if allow_suspended:

        def _dep_suspended_ok(
            user: Annotated[AuthenticatedUser, Depends(get_current_user)],
        ) -> AuthenticatedUser:
            if not authorize(user, action):
                raise AuthorizationError("Permissão insuficiente para esta ação.")
            return user

        return _dep_suspended_ok

    def _dep_active(
        user: Annotated[AuthenticatedUser, Depends(_require_active_clinic_user)],
    ) -> AuthenticatedUser:
        if not authorize(user, action):
            raise AuthorizationError("Permissão insuficiente para esta ação.")
        return user

    return _dep_active


def get_client_ip(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> str:
    """Resolve validated client IP for audit logging."""
    return extract_client_ip(request, settings.TRUSTED_PROXIES)
