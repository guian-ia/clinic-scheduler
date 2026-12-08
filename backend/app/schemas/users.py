from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.rbac import RECEPTIONIST_PERMISSION_MAP
from app.core.security import validate_password_strength

AllowedClinicRole = Literal["clinic_admin", "professional", "receptionist"]
_ALLOWED_PERMISSION_KEYS = frozenset(RECEPTIONIST_PERMISSION_MAP.values())


def _validate_permission_keys(perms: dict[str, bool] | None) -> dict[str, bool] | None:
    if perms is None:
        return None
    unknown = set(perms.keys()) - _ALLOWED_PERMISSION_KEYS
    if unknown:
        raise ValueError(f"Chaves de permissão inválidas: {', '.join(sorted(unknown))}.")
    return dict(perms)


class UserResponse(BaseModel):
    """Clinic team user representation (never includes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    clinic_id: uuid.UUID | None
    email: str
    full_name: str
    role: str
    permissions: dict[str, bool]
    active: bool
    last_login_at: datetime | None
    created_at: datetime


class UserCreateRequest(BaseModel):
    """Create team user inside the authenticated clinic."""

    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    full_name: str = Field(min_length=2, max_length=120)
    role: AllowedClinicRole
    permissions: dict[str, bool] | None = None

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def _validate_pw(cls, value: str) -> str:
        validate_password_strength(value)
        return value

    @field_validator("permissions")
    @classmethod
    def _validate_perms(cls, value: dict[str, bool] | None) -> dict[str, bool] | None:
        return _validate_permission_keys(value)


class UserUpdateRequest(BaseModel):
    """Update team user profile, status, or receptionist permissions."""

    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    active: bool | None = None
    permissions: dict[str, bool] | None = None

    @field_validator("permissions")
    @classmethod
    def _validate_perms(cls, value: dict[str, bool] | None) -> dict[str, bool] | None:
        return _validate_permission_keys(value)
