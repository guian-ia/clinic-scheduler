from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.appointments import AppointmentStatus, PaymentType


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Data/horário deve incluir fuso horário (timezone-aware).")
    return value.astimezone(UTC)


class AvailabilitySlotResponse(BaseModel):
    """Single available booking slot in UTC."""

    starts_at: datetime
    ends_at: datetime


class AvailabilityResponse(BaseModel):
    """Availability slots response with clinic timezone metadata (§7.4)."""

    clinic_id: uuid.UUID
    professional_id: uuid.UUID
    service_id: uuid.UUID
    duration_minutes: int
    buffer_minutes: int
    timezone: str
    slots: list[AvailabilitySlotResponse]


class AvailabilityQueryParams(BaseModel):
    """Validated query parameters for availability calculation."""

    professional_id: uuid.UUID
    service_id: uuid.UUID
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def _validate_range(self) -> AvailabilityQueryParams:
        if self.date_to < self.date_from:
            raise ValueError("date_to deve ser igual ou posterior a date_from.")
        if (self.date_to - self.date_from).days > 31:
            raise ValueError("Intervalo máximo de consulta de disponibilidade é de 31 dias.")
        return self


class AppointmentCreateRequest(BaseModel):
    """Staff appointment creation payload (§4, §9.3)."""

    model_config = ConfigDict(extra="forbid")

    patient_id: uuid.UUID
    professional_id: uuid.UUID
    service_id: uuid.UUID
    room_id: uuid.UUID | None = None
    payment_type: PaymentType = PaymentType.PARTICULAR
    insurance_id: uuid.UUID | None = None
    starts_at: datetime
    is_walk_in: bool = False

    @field_validator("starts_at")
    @classmethod
    def _normalize_starts_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @model_validator(mode="after")
    def _validate_payment(self) -> AppointmentCreateRequest:
        if self.payment_type == PaymentType.CONVENIO and self.insurance_id is None:
            raise ValueError("insurance_id é obrigatório quando payment_type='convenio'.")
        if self.payment_type == PaymentType.PARTICULAR and self.insurance_id is not None:
            raise ValueError("insurance_id deve ser omitido quando payment_type='particular'.")
        return self


class AppointmentRescheduleRequest(BaseModel):
    """Transactional reschedule payload (§4.7)."""

    model_config = ConfigDict(extra="forbid")

    starts_at: datetime
    room_id: uuid.UUID | None = None
    reason: str | None = Field(default=None, max_length=300)

    @field_validator("starts_at")
    @classmethod
    def _normalize_starts_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AppointmentCancelRequest(BaseModel):
    """Staff cancellation payload requiring explicit reason (§4.6)."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _require_non_blank_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Motivo do cancelamento deve ter pelo menos 3 caracteres.")
        return cleaned


class AppointmentStatusUpdateRequest(BaseModel):
    """Explicit appointment status transition payload (§4.8)."""

    model_config = ConfigDict(extra="forbid")

    to_status: AppointmentStatus
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AppointmentStatusHistoryResponse(BaseModel):
    """Append-only appointment status transition history item."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    from_status: str | None
    to_status: str
    changed_by: uuid.UUID | None
    reason: str | None
    changed_at: datetime


class AppointmentResponse(BaseModel):
    """Clinic appointment representation (excludes internal token_hash and PII)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    clinic_id: uuid.UUID
    patient_id: uuid.UUID
    professional_id: uuid.UUID
    service_id: uuid.UUID
    room_id: uuid.UUID | None
    insurance_id: uuid.UUID | None
    payment_type: str
    starts_at: datetime
    ends_at: datetime
    occupied_until: datetime
    status: str
    source: str
    is_walk_in: bool
    cancelled_reason: str | None
    reschedule_count: int
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class AppointmentPatientSummary(BaseModel):
    """Sanitized patient summary for appointment reads (contact omitted without permission)."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    full_name: str
    phone_e164: str | None = None
    email: str | None = None


class AppointmentReadResponse(AppointmentResponse):
    """Appointment read representation with scoped patient summary."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    patient: AppointmentPatientSummary


class AppointmentDetailResponse(AppointmentReadResponse):
    """Detailed appointment representation including status history."""

    status_history: list[AppointmentStatusHistoryResponse] = Field(default_factory=list)


class AppointmentListQuery(BaseModel):
    """Validated query parameters for appointment listing."""

    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    professional_id: uuid.UUID | None = None
    patient_id: uuid.UUID | None = None
    status: AppointmentStatus | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_date_range(self) -> AppointmentListQuery:
        if self.date_from is not None and self.date_to is not None:
            if self.date_to < self.date_from:
                raise ValueError("Parâmetro 'to' deve ser igual ou posterior a 'from'.")
            if (self.date_to - self.date_from).days > 366:
                raise ValueError("Intervalo máximo de consulta é de 366 dias.")
        return self
