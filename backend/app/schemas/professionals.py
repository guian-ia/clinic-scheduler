from __future__ import annotations

import uuid
from datetime import datetime, time

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProfessionalCreateRequest(BaseModel):
    """Create payload for a clinic professional."""

    display_name: str = Field(min_length=2, max_length=120)
    user_id: uuid.UUID | None = None
    specialty_id: uuid.UUID | None = None
    registration_number: str | None = Field(default=None, max_length=40)
    public_bookable: bool = True
    active: bool = True


class ProfessionalUpdateRequest(BaseModel):
    """Partial update payload for a clinic professional."""

    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    user_id: uuid.UUID | None = None
    specialty_id: uuid.UUID | None = None
    registration_number: str | None = Field(default=None, max_length=40)
    public_bookable: bool | None = None
    active: bool | None = None


class ProfessionalResponse(BaseModel):
    """Professional representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    clinic_id: uuid.UUID
    user_id: uuid.UUID | None
    specialty_id: uuid.UUID | None
    display_name: str
    registration_number: str | None
    public_bookable: bool
    active: bool


class ProfessionalServicesPutRequest(BaseModel):
    """Replace services offered by a professional."""

    service_ids: list[uuid.UUID]


class ProfessionalServicesResponse(BaseModel):
    """Services linked to a professional."""

    professional_id: uuid.UUID
    service_ids: list[uuid.UUID]


class WorkingHourItem(BaseModel):
    """Single weekday working-hour interval."""

    weekday: int = Field(ge=0, le=6)
    start_time: time
    end_time: time

    @model_validator(mode="after")
    def _validate_range(self) -> WorkingHourItem:
        if self.end_time <= self.start_time:
            raise ValueError("end_time deve ser posterior a start_time.")
        return self


class WorkingHoursPutRequest(BaseModel):
    """Replace weekly working hours for a professional."""

    items: list[WorkingHourItem]

    @model_validator(mode="after")
    def _validate_no_overlap(self) -> WorkingHoursPutRequest:
        by_day: dict[int, list[WorkingHourItem]] = {}
        for item in self.items:
            by_day.setdefault(item.weekday, []).append(item)
        for weekday, intervals in by_day.items():
            ordered = sorted(intervals, key=lambda x: x.start_time)
            for idx in range(1, len(ordered)):
                if ordered[idx].start_time < ordered[idx - 1].end_time:
                    raise ValueError(
                        f"Horários sobrepostos no dia da semana {weekday}."
                    )
        return self


class WorkingHourResponse(BaseModel):
    """Persisted working-hour entry."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    professional_id: uuid.UUID
    weekday: int
    start_time: time
    end_time: time


class ScheduleBlockCreateRequest(BaseModel):
    """Create schedule block for a professional."""

    starts_at: datetime
    ends_at: datetime
    reason: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _validate_range(self) -> ScheduleBlockCreateRequest:
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("starts_at e ends_at devem incluir fuso horário (timezone-aware).")
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at deve ser posterior a starts_at.")
        return self


class ScheduleBlockResponse(BaseModel):
    """Schedule block representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    clinic_id: uuid.UUID
    professional_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    reason: str | None
    created_by: uuid.UUID | None
