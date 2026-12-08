from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config.settings import Settings, get_settings
from app.core.clock import Clock, get_clock
from app.core.errors import AuthenticationError
from app.core.rbac import RBACUser, Role
from app.core.security import TokenClaims, decode_access_token

_BEARER_SCHEME = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class TenantContext:
    """Validated caller/tenant identity derived strictly from the JWT access token."""

    clinic_id: uuid.UUID | None
    user_id: uuid.UUID
    role: Role
    professional_id: uuid.UUID | None
    request_id: str | None


@dataclass(frozen=True)
class AuthenticatedUser(RBACUser):
    """Authenticated user hydrated from DB (tenant session for clinic users)."""

    email: str = ""
    full_name: str = ""
    clinic_status: str | None = None


def get_current_claims(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER_SCHEME)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> TokenClaims:
    """Extract and strictly validate Bearer HS256 JWT claims."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Token de autenticação ausente.")
    return decode_access_token(
        credentials.credentials,
        secret=settings.JWT_SECRET.get_secret_value(),
        now=clock.now(),
    )


def get_tenant_context(
    request: Request,
    claims: Annotated[TokenClaims, Depends(get_current_claims)],
) -> TenantContext:
    """Build TenantContext strictly from validated JWT claims."""
    try:
        role = Role(claims.role)
    except ValueError as exc:
        raise AuthenticationError("Papel de usuário inválido no token.") from exc

    if role == Role.SUPER_ADMIN and claims.clinic_id is not None:
        raise AuthenticationError("Claims inconsistentes para super_admin.")
    if role != Role.SUPER_ADMIN and claims.clinic_id is None:
        raise AuthenticationError("Token sem vínculo de clínica.")

    rid = getattr(request.state, "request_id", None)
    return TenantContext(
        clinic_id=claims.clinic_id,
        user_id=claims.sub,
        role=role,
        professional_id=claims.professional_id,
        request_id=str(rid) if rid is not None else None,
    )
