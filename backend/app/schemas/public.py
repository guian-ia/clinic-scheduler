from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

_PHONE_E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
_OTP_CODE_RE = re.compile(r"^[0-9]{6}$")


def _validate_phone_e164(value: str) -> str:
    cleaned = value.strip()
    if not _PHONE_E164_RE.match(cleaned):
        raise ValueError("Telefone deve estar no formato E.164 (ex.: +5511999990000).")
    return cleaned


class PublicClinicResponse(BaseModel):
    """Public clinic storefront metadata (excludes internal/billing/status fields)."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str
    logo_url: str | None = None
    primary_color: str
    timezone: str
    booking_horizon_days: int
    min_booking_notice_minutes: int
    min_cancel_notice_minutes: int
    slot_step_minutes: int


class PublicProfessionalResponse(BaseModel):
    """Publicly bookable professional summary."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    display_name: str
    specialty_id: uuid.UUID | None = None
    registration_number: str | None = None
    service_ids: list[uuid.UUID] = []


class PublicServiceResponse(BaseModel):
    """Active public service summary."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    specialty_id: uuid.UUID | None = None
    duration_minutes: int
    buffer_minutes: int
    price_cents: int | None = None


class PublicCatalogResponse(BaseModel):
    """Active services and bookable professionals for a clinic."""

    model_config = ConfigDict(extra="forbid")

    professionals: list[PublicProfessionalResponse]
    services: list[PublicServiceResponse]


class PublicOtpRequest(BaseModel):
    """Public OTP issuance request with Turnstile anti-bot token."""

    model_config = ConfigDict(extra="forbid")

    phone_e164: str
    turnstile_token: str = Field(min_length=1, max_length=4096)

    @field_validator("phone_e164")
    @classmethod
    def _check_phone(cls, value: str) -> str:
        return _validate_phone_e164(value)


class PublicOtpResponse(BaseModel):
    """Anti-enumeration OTP issuance acknowledgment."""

    model_config = ConfigDict(extra="forbid")

    message: str
    expires_in_seconds: int


class PublicAppointmentCreateRequest(BaseModel):
    """Public portal booking payload with inline OTP and explicit LGPD consents."""

    model_config = ConfigDict(extra="forbid")

    professional_id: uuid.UUID
    service_id: uuid.UUID
    starts_at: datetime
    full_name: str = Field(min_length=2, max_length=120)
    phone_e164: str
    email: EmailStr | None = None
    otp_code: str
    consent_booking: bool
    consent_whatsapp: bool = False
    consent_email: bool = False
    policy_version: str = Field(default="2026-01", min_length=1, max_length=32)

    @field_validator("phone_e164")
    @classmethod
    def _check_phone(cls, value: str) -> str:
        return _validate_phone_e164(value)

    @field_validator("full_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Nome completo deve ter pelo menos 2 caracteres.")
        return cleaned

    @field_validator("otp_code")
    @classmethod
    def _check_otp_code(cls, value: str) -> str:
        cleaned = value.strip()
        if not _OTP_CODE_RE.match(cleaned):
            raise ValueError("Código OTP deve conter exatamente 6 dígitos.")
        return cleaned

    @field_validator("starts_at")
    @classmethod
    def _ensure_utc_starts_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Data/horário deve incluir fuso horário.")
        return value.astimezone(UTC)

    @field_validator("consent_booking")
    @classmethod
    def _require_booking_consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Consentimento para agendamento é obrigatório.")
        return value


class PublicAppointmentCreateResponse(BaseModel):
    """Public booking confirmation (excludes raw token, token_hash, and patient PII)."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    professional_id: uuid.UUID
    service_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    status: str
    message: str
