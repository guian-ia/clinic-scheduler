from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict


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
