from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.common import validate_e164_phone


class PatientCreateRequest(BaseModel):
    """Create patient payload with strict E.164 phone validation."""

    full_name: str = Field(min_length=2, max_length=160)
    phone_e164: str
    email: EmailStr | None = None
    birth_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("phone_e164")
    @classmethod
    def _validate_phone(cls, value: str) -> str:
        return validate_e164_phone(value)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: EmailStr | None) -> str | None:
        return str(value).strip().lower() if value is not None else None


class PatientUpdateRequest(BaseModel):
    """Partial update payload for patient record."""

    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    phone_e164: str | None = None
    email: EmailStr | None = None
    birth_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("phone_e164")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        return validate_e164_phone(value) if value is not None else None

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: EmailStr | None) -> str | None:
        return str(value).strip().lower() if value is not None else None


class PatientResponse(BaseModel):
    """Patient representation with optional contact masking for restricted receptionists."""

    id: uuid.UUID
    clinic_id: uuid.UUID
    full_name: str
    phone_e164: str | None
    email: str | None
    birth_date: date | None
    notes: str | None
    anonymized_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PatientAppointmentSummary(BaseModel):
    """Appointment summary in patient history and LGPD export."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    professional_id: uuid.UUID
    service_id: uuid.UUID
    room_id: uuid.UUID | None
    starts_at: datetime
    ends_at: datetime
    status: str
    payment_type: str
    source: str


class PatientConsentExport(BaseModel):
    """Consent record included in LGPD export."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    purpose: str
    policy_version: str
    granted_at: datetime
    revoked_at: datetime | None


class PatientExportResponse(BaseModel):
    """LGPD portability export bundle (§3, §9.3)."""

    exported_at: datetime
    patient: PatientResponse
    consents: list[PatientConsentExport]
    appointments: list[PatientAppointmentSummary]
