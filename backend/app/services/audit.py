from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_email_for_audit
from app.models import AuditLog

_FORBIDDEN_AUDIT_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "refresh_token",
        "access_token",
        "email",
        "phone",
        "phone_e164",
        "full_name",
        "birth_date",
        "notes",
        "otp",
    }
)


def _sanitize_audit_payload(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if payload is None:
        return None
    sanitized: dict[str, Any] = {}
    for key, value in payload.items():
        if key.lower() in _FORBIDDEN_AUDIT_KEYS:
            continue
        sanitized[key] = value
    return sanitized


class AuditService:
    """Append-only audit log writer that strictly excludes PII."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        clinic_id: uuid.UUID | None,
        actor_user_id: uuid.UUID | None,
        actor_type: str,
        action: str,
        entity: str,
        entity_id: uuid.UUID | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        ip: str | None = None,
        request_id: str | None = None,
    ) -> None:
        entry = AuditLog(
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            actor_type=actor_type,
            action=action,
            entity=entity,
            entity_id=entity_id,
            before=_sanitize_audit_payload(before),
            after=_sanitize_audit_payload(after),
            ip=ip,
            request_id=request_id,
        )
        self._session.add(entry)

    async def record_login_success(
        self,
        *,
        user_id: uuid.UUID,
        clinic_id: uuid.UUID | None,
        role: str,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        await self.record(
            clinic_id=clinic_id,
            actor_user_id=user_id,
            actor_type="platform" if clinic_id is None else "user",
            action="auth.login_success",
            entity="user",
            entity_id=user_id,
            after={"role": role},
            ip=ip,
            request_id=request_id,
        )

    async def record_login_failed(
        self,
        *,
        email: str,
        clinic_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        after: dict[str, Any] = {}
        if user_id is None:
            after["email_sha256"] = hash_email_for_audit(email)
        await self.record(
            clinic_id=clinic_id,
            actor_user_id=user_id,
            actor_type="platform" if clinic_id is None and user_id is not None else "user",
            action="auth.login_failed",
            entity="user",
            entity_id=user_id,
            after=after or None,
            ip=ip,
            request_id=request_id,
        )

    async def record_lockout(
        self,
        *,
        user_id: uuid.UUID,
        clinic_id: uuid.UUID | None,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        await self.record(
            clinic_id=clinic_id,
            actor_user_id=user_id,
            actor_type="platform" if clinic_id is None else "user",
            action="auth.lockout",
            entity="user",
            entity_id=user_id,
            ip=ip,
            request_id=request_id,
        )

    async def record_refresh_reuse_detected(
        self,
        *,
        user_id: uuid.UUID,
        clinic_id: uuid.UUID | None,
        family_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        await self.record(
            clinic_id=clinic_id,
            actor_user_id=user_id,
            actor_type="platform" if clinic_id is None else "user",
            action="auth.refresh_reuse_detected",
            entity="refresh_token_family",
            entity_id=family_id,
            ip=ip,
            request_id=request_id,
        )

    async def record_logout(
        self,
        *,
        user_id: uuid.UUID,
        clinic_id: uuid.UUID | None,
        family_id: uuid.UUID,
        ip: str | None,
        request_id: str | None,
    ) -> None:
        await self.record(
            clinic_id=clinic_id,
            actor_user_id=user_id,
            actor_type="platform" if clinic_id is None else "user",
            action="auth.logout",
            entity="refresh_token_family",
            entity_id=family_id,
            ip=ip,
            request_id=request_id,
        )
