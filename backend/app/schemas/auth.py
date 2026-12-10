from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.core.errors import ProblemDetail
from app.core.rbac import Role

AUTH_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {
        "model": ProblemDetail,
        "description": "Não autenticado, credenciais inválidas ou token expirado/revogado",
    },
    403: {
        "model": ProblemDetail,
        "description": "Header CSRF ausente, clínica suspensa ou acesso negado",
    },
    422: {
        "model": ProblemDetail,
        "description": "Erro de validação nos dados de entrada",
    },
    429: {
        "model": ProblemDetail,
        "description": "Limite de requisições excedido (inclui header Retry-After)",
    },
}


class LoginRequest(BaseModel):
    """Payload de login de equipe / super admin."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr = Field(examples=["admin@vidaplena.dev"])
    password: str = Field(min_length=1, max_length=128, examples=["SenhaForte#2026"])


class AccessTokenResponse(BaseModel):
    """Resposta de autenticação contendo access token JWT curto."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int = Field(description="Tempo de expiração do access token em segundos")


class MeResponse(BaseModel):
    """Perfil do usuário autenticado e estado da clínica."""

    user_id: uuid.UUID
    email: str
    full_name: str
    role: Role
    clinic_id: uuid.UUID | None
    clinic_status: str | None
    professional_id: uuid.UUID | None
    permissions: dict[str, bool]
