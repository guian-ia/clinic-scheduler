from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings
from app.core.clock import Clock
from app.core.errors import AuthenticationError, ClinicSuspendedError
from app.core.rbac import Role
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_refresh_token,
    verify_dummy_password,
    verify_password,
)
from app.models import RefreshToken, User
from app.repositories.auth import AuthRepository
from app.services.audit import AuditService

_GENERIC_LOGIN_ERROR = "Credenciais inválidas."


@dataclass(frozen=True)
class AuthTokens:
    """Issued access + refresh token pair."""

    access_token: str
    refresh_token: str
    expires_in: int


class AuthService:
    """Handles login, lockout, JWT issuance, refresh rotation, and reuse detection."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        clock: Clock,
    ) -> None:
        self._session = session
        self._settings = settings
        self._clock = clock
        self._repo = AuthRepository(session)
        self._audit = AuditService(session)

    async def login(
        self,
        *,
        email: str,
        password: str,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> AuthTokens:
        now = self._clock.now()
        user = await self._repo.get_user_by_email(email, for_update=True)

        if user is None:
            verify_dummy_password(password)
            await self._audit.record_login_failed(
                email=email,
                clinic_id=None,
                user_id=None,
                ip=ip,
                request_id=request_id,
            )
            await self._session.commit()
            raise AuthenticationError(_GENERIC_LOGIN_ERROR)

        if not user.active:
            verify_dummy_password(password)
            await self._audit.record_login_failed(
                email=email,
                clinic_id=user.clinic_id,
                user_id=user.id,
                ip=ip,
                request_id=request_id,
            )
            await self._session.commit()
            raise AuthenticationError(_GENERIC_LOGIN_ERROR)

        if user.locked_until is not None and user.locked_until > now:
            verify_dummy_password(password)
            await self._audit.record_login_failed(
                email=email,
                clinic_id=user.clinic_id,
                user_id=user.id,
                ip=ip,
                request_id=request_id,
            )
            await self._session.commit()
            raise AuthenticationError(_GENERIC_LOGIN_ERROR)

        if not verify_password(password, user.password_hash):
            await self._record_failed_attempt(user, now=now, ip=ip, request_id=request_id)
            await self._session.commit()
            raise AuthenticationError(_GENERIC_LOGIN_ERROR)

        if user.clinic_id is not None:
            clinic_status = await self._repo.get_clinic_status(user.clinic_id)
            if clinic_status == "suspensa":
                raise ClinicSuspendedError(
                    "Clínica suspensa. Regularize a assinatura para continuar."
                )

        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now

        professional_id = (
            await self._repo.get_professional_id_for_user(user.id)
            if user.role == Role.PROFESSIONAL.value
            else None
        )

        raw_refresh = generate_refresh_token()
        self._repo.add_refresh_token(
            RefreshToken(
                user_id=user.id,
                family_id=uuid.uuid4(),
                token_hash=hash_refresh_token(raw_refresh),
                expires_at=now + timedelta(days=self._settings.REFRESH_TOKEN_DAYS),
                user_agent=user_agent,
                ip=ip,
            )
        )

        await self._audit.record_login_success(
            user_id=user.id,
            clinic_id=user.clinic_id,
            role=user.role,
            ip=ip,
            request_id=request_id,
        )

        access_token = create_access_token(
            user_id=user.id,
            role=user.role,
            clinic_id=user.clinic_id,
            professional_id=professional_id,
            secret=self._settings.JWT_SECRET.get_secret_value(),
            expires_minutes=self._settings.ACCESS_TOKEN_MINUTES,
            now=now,
        )
        return AuthTokens(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=self._settings.ACCESS_TOKEN_MINUTES * 60,
        )

    async def _record_failed_attempt(
        self,
        user: User,
        *,
        now: datetime,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        # Reset stale counter if previous lockout already expired
        if user.locked_until is not None and user.locked_until <= now:
            user.failed_login_count = 0
            user.locked_until = None

        user.failed_login_count += 1
        if user.failed_login_count >= self._settings.LOGIN_LOCKOUT_THRESHOLD:
            user.locked_until = now + timedelta(minutes=self._settings.LOGIN_LOCKOUT_MINUTES)
            await self._audit.record_lockout(
                user_id=user.id,
                clinic_id=user.clinic_id,
                ip=ip,
                request_id=request_id,
            )
        else:
            await self._audit.record_login_failed(
                email=user.email,
                clinic_id=user.clinic_id,
                user_id=user.id,
                ip=ip,
                request_id=request_id,
            )

    async def refresh(
        self,
        *,
        raw_refresh_token: str | None,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> AuthTokens:
        if not raw_refresh_token:
            raise AuthenticationError("Refresh token ausente.")

        now = self._clock.now()
        token_hash = hash_refresh_token(raw_refresh_token)
        token_row = await self._repo.get_refresh_token_for_update(token_hash)

        if token_row is None or token_row.revoked_at is not None or token_row.expires_at <= now:
            raise AuthenticationError("Refresh token inválido ou expirado.")

        user = await self._repo.get_user_by_id(token_row.user_id)
        if user is None or not user.active:
            raise AuthenticationError("Usuário inativo ou inexistente.")

        if user.clinic_id is not None:
            clinic_status = await self._repo.get_clinic_status(user.clinic_id)
            if clinic_status == "suspensa":
                raise ClinicSuspendedError(
                    "Clínica suspensa. Regularize a assinatura para continuar."
                )

        if token_row.rotated_at is not None:
            elapsed = (now - token_row.rotated_at).total_seconds()
            if elapsed <= self._settings.REFRESH_GRACE_WINDOW_SECONDS:
                raise AuthenticationError(
                    "Rotação de token em andamento. Tente novamente.",
                    error_code="refresh_in_progress",
                )
            await self._repo.revoke_token_family(token_row.family_id, now)
            await self._audit.record_refresh_reuse_detected(
                user_id=user.id,
                clinic_id=user.clinic_id,
                family_id=token_row.family_id,
                ip=ip,
                request_id=request_id,
            )
            await self._session.commit()
            raise AuthenticationError(
                "Reuso de refresh token detectado. Sessão revogada.",
                error_code="refresh_reuse_detected",
            )

        token_row.rotated_at = now
        new_raw_refresh = generate_refresh_token()
        self._repo.add_refresh_token(
            RefreshToken(
                user_id=user.id,
                family_id=token_row.family_id,
                token_hash=hash_refresh_token(new_raw_refresh),
                expires_at=now + timedelta(days=self._settings.REFRESH_TOKEN_DAYS),
                user_agent=user_agent,
                ip=ip,
            )
        )

        professional_id = (
            await self._repo.get_professional_id_for_user(user.id)
            if user.role == Role.PROFESSIONAL.value
            else None
        )
        access_token = create_access_token(
            user_id=user.id,
            role=user.role,
            clinic_id=user.clinic_id,
            professional_id=professional_id,
            secret=self._settings.JWT_SECRET.get_secret_value(),
            expires_minutes=self._settings.ACCESS_TOKEN_MINUTES,
            now=now,
        )
        return AuthTokens(
            access_token=access_token,
            refresh_token=new_raw_refresh,
            expires_in=self._settings.ACCESS_TOKEN_MINUTES * 60,
        )

    async def logout(
        self,
        *,
        raw_refresh_token: str | None,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        if not raw_refresh_token:
            return
        now = self._clock.now()
        token_row = await self._repo.get_refresh_token_for_update(
            hash_refresh_token(raw_refresh_token)
        )
        if token_row is None:
            return
        if token_row.revoked_at is None:
            token_row.revoked_at = now
        user = await self._repo.get_user_by_id(token_row.user_id)
        if user is not None:
            await self._audit.record_logout(
                user_id=user.id,
                clinic_id=user.clinic_id,
                family_id=token_row.family_id,
                ip=ip,
                request_id=request_id,
            )
