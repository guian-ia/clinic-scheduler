from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import HEX_COLOR_PATTERN, SLUG_PATTERN

_VALID_SLOT_STEPS = frozenset({5, 10, 15, 20, 30, 60})


class ClinicResponse(BaseModel):
    """Clinic settings and branding response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    logo_url: str | None
    primary_color: str
    timezone: str
    min_booking_notice_minutes: int
    min_cancel_notice_minutes: int
    booking_horizon_days: int
    slot_step_minutes: int
    pending_expiry_hours: int
    data_retention_months: int
    status: str
    trial_ends_at: datetime | None
    plan_id: uuid.UUID | None


class ClinicUpdateRequest(BaseModel):
    """Partial update payload for clinic branding and scheduling rules."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    slug: str | None = Field(default=None, min_length=3, max_length=40)
    primary_color: str | None = None
    timezone: str | None = Field(default=None, min_length=2, max_length=64)
    min_booking_notice_minutes: int | None = Field(default=None, ge=0, le=43200)
    min_cancel_notice_minutes: int | None = Field(default=None, ge=0, le=43200)
    booking_horizon_days: int | None = Field(default=None, ge=1, le=365)
    slot_step_minutes: int | None = None
    pending_expiry_hours: int | None = Field(default=None, ge=0, le=720)
    data_retention_months: int | None = Field(default=None, ge=1, le=240)

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not SLUG_PATTERN.match(cleaned):
            raise ValueError("Slug deve conter 3-40 caracteres [a-z0-9-] sem hífen nas pontas.")
        return cleaned

    @field_validator("primary_color")
    @classmethod
    def _validate_color(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not HEX_COLOR_PATTERN.match(cleaned):
            raise ValueError("Cor primária deve estar no formato hexadecimal #RRGGBB.")
        return cleaned.lower()

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if cleaned not in available_timezones():
            raise ValueError("Fuso horário IANA inválido.")
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Fuso horário IANA inválido.") from exc
        return cleaned

    @field_validator("slot_step_minutes")
    @classmethod
    def _validate_slot_step(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if value not in _VALID_SLOT_STEPS:
            raise ValueError("slot_step_minutes deve ser 5, 10, 15, 20, 30 ou 60.")
        return value
